"""Opt-in MemoCha synchronization (v0.7.7).

Background thread performs HTTPS I/O; all remote edits are applied by Tk main
thread only, after comparing local state with the last acknowledged version.
"""
from __future__ import annotations

import hashlib
import json
import queue
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, urlencode
from urllib.request import Request, urlopen

from memocha_bridge import write_json_atomic
from memocha_cloud import protect_token, unprotect_token, CloudConfigError

SETTINGS_FILE = 'sync_link.json'
TOKEN_FILE = 'sync_token.dpapi'
STATE_FILE = 'sync_state.json'
MAX_REMOTE_NOTES = 10000
MAX_REMOTE_RESPONSE = 2_000_000
MAX_NEW_IMPORTS_PER_CYCLE = 20
COLORS = {
    'クリーム':'#FFF6D8', 'ピンク':'#FFF0F2', 'ブルー':'#ECF5FF',
    'ミント':'#ECFAEF', 'ラベンダー':'#F4F0FF', '若草':'#E7F1CD',
    '抹茶':'#A9B875', 'セージ':'#C9DAC6', '青緑':'#B5DFD8',
    '深緑':'#254D37', 'チャコール':'#303238', '紺':'#273A59',
    'ボルドー':'#5C2B3C', '濃紫':'#473657', 'こげ茶':'#4D382E',
}


def validate_url(value: str) -> str:
    u = urlparse(value.strip())
    if (u.scheme != 'https' or not u.hostname or u.username or u.password or
        u.query or u.fragment or u.path not in ('', '/')):
        raise CloudConfigError('同期先はhttps://で始まるWorkerのURLを入力してください')
    return value.strip().rstrip('/')


def validate_token(value: str) -> str:
    if not 32 <= len(value) <= 512 or re.search(r'\s', value):
        raise CloudConfigError('同期キーは空白のない32～512文字にしてください')
    return value


def load_settings(directory: Path) -> dict:
    path = directory / SETTINGS_FILE
    if not path.exists():
        return {'enabled': False, 'receive_enabled': False, 'server_url': '', 'token': ''}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise CloudConfigError('同期設定が不正です')
    token_path = directory / TOKEN_FILE
    token = unprotect_token(token_path.read_bytes()) if token_path.exists() else ''
    return {'enabled': data.get('enabled') is True, 'receive_enabled': data.get('receive_enabled') is True, 'server_url': str(data.get('server_url', '')), 'token': token}


def save_settings(directory: Path, *, enabled: bool, server_url: str, token: str, receive_enabled: bool = False) -> None:
    server_url = validate_url(server_url) if server_url.strip() else ''
    if receive_enabled and not enabled:
        raise CloudConfigError('受信同期を使うにはクラウド同期をONにしてください')
    if enabled and not server_url:
        raise CloudConfigError('同期先URLを入力してください')
    if enabled or token:
        validate_token(token)
    if token:
        # Save secret first, before enabling sync. DPAPI is Windows user-bound.
        encrypted = protect_token(token)
        directory.mkdir(parents=True, exist_ok=True)
        from tempfile import mkstemp
        fd, temp = mkstemp(dir=directory, prefix='.sync-token-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, directory / TOKEN_FILE)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    write_json_atomic(directory / SETTINGS_FILE, {'enabled': bool(enabled), 'receive_enabled': bool(receive_enabled), 'server_url': server_url})


def sync_payload(memo: dict) -> dict:
    color = memo.get('color', 'クリーム')
    color = COLORS.get(color, color)
    if not isinstance(color, str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}', color):
        color = COLORS['クリーム']
    return {'title': memo['title'], 'body': memo['body'], 'color': color.upper(),
            'pin_level': memo.get('pin_level', 1 if memo.get('pinned') else 0)}


def fingerprint(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def acknowledged_payload_matches(memo: dict, expected: str) -> bool:
    """Accept legacy v0.7.9 ACKs without a pin field on first upgrade only.

    The legacy fingerprint omitted pin state; this is not an unconditional
    bypass and still rejects changes to title/body/color.
    """
    payload = sync_payload(memo)
    legacy = {k: payload[k] for k in ('title', 'body', 'color')}
    return fingerprint(payload) == expected or fingerprint(legacy) == expected


@dataclass
class RemoteEdit:
    """A single remote edit awaiting validation and application on Tk thread."""
    memo_id: str
    expected_revision: int
    expected_fingerprint: str
    remote: dict
    owner: object
    done: threading.Event = field(default_factory=threading.Event)
    accepted: bool = False
    error: str = 'PC側の変更との競合'


@dataclass
class RemoteCreate:
    """A cloud-only new note awaiting a safe Tk-thread import/adoption."""
    memo_id: str
    remote: dict
    owner: object
    done: threading.Event = field(default_factory=threading.Event)
    accepted: bool = False
    error: str = 'クラウド付箋の新規取り込みに失敗しました'
    created: bool = False


@dataclass
class RemoteTrash:
    """Cloud soft-delete to be applied by the Tk thread with local safeguards."""
    memo_id: str
    expected_revision: int
    expected_fingerprint: str
    remote: dict
    owner: object
    done: threading.Event = field(default_factory=threading.Event)
    accepted: bool = False
    error: str = 'クラウド削除の取り込みに失敗しました'


@dataclass
class RemoteRestore:
    """Cloud restoration, preserving the original local geometry."""
    memo_id: str
    expected_revision: int
    expected_fingerprint: str
    remote: dict
    owner: object
    done: threading.Event = field(default_factory=threading.Event)
    accepted: bool = False
    error: str = 'クラウド復元の取り込みに失敗しました'
    restored: bool = False


def apply_remote_trash_to_storage(storage, trash, directory: Path, edit: RemoteTrash) -> None:
    """Persist recovery copy before removing a locally unchanged note.

    Retry tolerates a crash after the live file was saved but before the ACK.
    """
    directory = Path(directory)
    state_path = directory / STATE_FILE
    state = json.loads(state_path.read_text(encoding='utf-8'))
    previous = state.get(edit.memo_id) if isinstance(state, dict) else None
    if (not isinstance(previous, dict) or previous.get('status','active') != 'active'
            or previous.get('revision') != edit.expected_revision
            or previous.get('fingerprint') != edit.expected_fingerprint):
        raise SyncConflict('同期履歴が変更されています')
    remote = edit.remote
    if (remote['deleted_at'] is None or remote['deleted_at'] == 'PURGED'
            or remote['revision'] <= edit.expected_revision):
        raise SyncConflict('クラウド削除情報が不正です')
    live = storage.find(edit.memo_id)
    trash_items = trash.load()
    old_item = next((item for item in trash_items if item['memo']['id'] == edit.memo_id), None)
    if live is not None:
        if old_item is not None:
            raise SyncConflict('保存途中か、PC側のゴミ箱と重複しています')
        if not acknowledged_payload_matches(vars(live), edit.expected_fingerprint):
            raise SyncConflict('PC側に未同期の変更があります。クラウド削除を保留しました')
        trash.add(live)  # durable recovery copy first
        index = storage.memos.index(live)
        storage.memos.remove(live)
        try:
            storage.save()
        except Exception:
            storage.memos.insert(index, live)
            raise
    elif old_item is None or not acknowledged_payload_matches(old_item['memo'], edit.expected_fingerprint):
        raise SyncConflict('PCの付箋とゴミ箱に一致する履歴がありません')
    # Store current fingerprint after transitioning off the legacy schema.
    trashed = next(item['memo'] for item in trash.load() if item['memo']['id'] == edit.memo_id)
    state[edit.memo_id] = {'revision': remote['revision'], 'status': 'trashed',
                            'fingerprint': fingerprint(sync_payload(trashed))}
    write_json_atomic(state_path, state)


def apply_remote_restore_to_storage(storage, trash, directory: Path, edit: RemoteRestore) -> None:
    """Restore only an acknowledged trash item, never overwriting local edits."""
    from memocha import Memo, now_text

    directory = Path(directory)
    state_path = directory / STATE_FILE
    state = json.loads(state_path.read_text(encoding='utf-8'))
    previous = state.get(edit.memo_id) if isinstance(state, dict) else None
    if (not isinstance(previous, dict) or previous.get('status') != 'trashed'
            or previous.get('revision') != edit.expected_revision
            or previous.get('fingerprint') != edit.expected_fingerprint):
        raise SyncConflict('同期履歴が変更されています')
    remote = edit.remote
    if remote['deleted_at'] is not None or remote['revision'] <= edit.expected_revision:
        raise SyncConflict('クラウド復元情報が不正です')
    trash_items = trash.load()
    old_item = next((item for item in trash_items if item['memo']['id'] == edit.memo_id), None)
    live = storage.find(edit.memo_id)
    desired = {'title': remote['title'], 'body': remote['body'], 'color': remote['color'].upper(),
               'pin_level': remote.get('pin_level', 0)}
    if old_item is None:
        # An interrupted previous attempt may have already restored and removed trash.
        if live is None or fingerprint(sync_payload(vars(live))) != fingerprint(desired):
            raise SyncConflict('PCのゴミ箱に復元対象がありません')
    else:
        if not acknowledged_payload_matches(old_item['memo'], edit.expected_fingerprint):
            raise SyncConflict('PCのゴミ箱内容が変更されています')
        if live is not None:
            if fingerprint(sync_payload(vars(live))) != fingerprint(desired):
                raise SyncConflict('PCに同じIDの異なる付箋があります')
        else:
            memo = Memo.from_dict(old_item['memo'])
            memo.title, memo.body = remote['title'], remote['body']
            memo.color = next((name for name, color in COLORS.items()
                               if color.upper() == remote['color'].upper()), remote['color'].upper())
            memo.updated_at = now_text()
            memo.pin_level = remote.get('pin_level', 0)
            memo.pinned = memo.pin_level > 0
            storage.memos.append(memo)
            try:
                storage.save()
            except Exception:
                storage.memos.remove(memo)
                raise
            edit.restored = True
        trash.remove(edit.memo_id)
    state[edit.memo_id] = {'revision': remote['revision'], 'status': 'active',
                            'fingerprint': fingerprint(desired)}
    write_json_atomic(state_path, state)


def apply_remote_create_to_storage(storage, directory: Path, edit: RemoteCreate) -> None:
    """Import a NEW cloud note with its original ID, never overwrite a local note.

    If a previous import saved memos.json but crashed before syncing the ACK,
    adopt the exact same content instead of duplicating the note.
    """
    from memocha import Memo, now_text

    directory = Path(directory)
    state_path = directory / STATE_FILE
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
    if not isinstance(state, dict) or edit.memo_id in state:
        raise SyncConflict('同期履歴に同じ付箋IDが存在します')
    remote = edit.remote
    if (remote.get('id') != edit.memo_id or not re.fullmatch(r'[a-fA-F0-9]{32}', edit.memo_id) or
            remote.get('deleted_at') is not None or
            type(remote.get('revision')) is not int or remote['revision'] < 1 or
            not isinstance(remote.get('title'), str) or len(remote['title']) > 100 or
            not isinstance(remote.get('body'), str) or len(remote['body']) > 16000 or
            not isinstance(remote.get('color'), str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', remote['color'])):
        raise SyncConflict('クラウド新規付箋の内容が不正です')
    trash_ids, _ = MemoSync._load_trash(directory)
    if edit.memo_id in trash_ids:
        raise SyncConflict('PCのゴミ箱に同じ付箋IDがあります（復元しません）')
    payload = {**{k: remote[k] for k in ('title', 'body')}, 'color': remote['color'].upper(),
               'pin_level': remote.get('pin_level', 0)}
    existing = storage.find(edit.memo_id)
    if existing is not None:
        if fingerprint(sync_payload(vars(existing))) != fingerprint(payload):
            raise SyncConflict('PCに同じIDの異なる内容があるため上書きしません')
        edit.created = False
    else:
        memo = Memo.create(remote['title'], remote['body'], index=len(storage.memos))
        memo.id = edit.memo_id
        memo.color = next((name for name, color in COLORS.items()
                           if color.upper() == remote['color'].upper()), remote['color'].upper())
        memo.updated_at = now_text()
        memo.pin_level = remote.get('pin_level', 0)
        memo.pinned = memo.pin_level > 0
        storage.memos.append(memo)
        try:
            storage.save()
        except Exception:
            storage.memos.remove(memo)
            raise
        edit.created = True
    state[edit.memo_id] = {
        'revision': remote['revision'],
        'fingerprint': fingerprint(payload),
        'status': 'active',
    }
    write_json_atomic(state_path, state)


def apply_remote_to_storage(storage, directory: Path, edit: RemoteEdit) -> None:
    """Validate then persist one remote edit on the calling (GUI) thread.

    Preserve local geometry, visibility, pinned state and creation timestamp.
    When a local edit exists, refuse the remote update instead of overwriting.
    """
    directory = Path(directory)
    state_path = directory / STATE_FILE
    state = json.loads(state_path.read_text(encoding='utf-8'))
    if not isinstance(state, dict):
        raise SyncConflict('同期履歴が不正です')
    previous = state.get(edit.memo_id)
    if (not isinstance(previous, dict) or previous.get('status', 'active') != 'active'
            or previous.get('revision') != edit.expected_revision
            or previous.get('fingerprint') != edit.expected_fingerprint):
        raise SyncConflict('同期履歴が変更されています')
    memo = storage.find(edit.memo_id)
    if memo is None:
        raise SyncConflict('PC側で付箋が削除されています')
    if not acknowledged_payload_matches(vars(memo), edit.expected_fingerprint):
        raise SyncConflict('PC側に未同期の編集があるため上書きしません')
    remote = edit.remote
    if remote['deleted_at'] is not None or remote['revision'] <= edit.expected_revision:
        raise SyncConflict('クラウド側の削除または更新番号が不正です')
    before = (memo.title, memo.body, memo.color, memo.updated_at, memo.pin_level, memo.pinned)
    remote_color = remote['color'].upper()
    memo.title = remote['title']
    memo.body = remote['body']
    memo.pin_level = remote.get('pin_level', 0)
    memo.pinned = memo.pin_level > 0
    memo.color = next((name for name, color in COLORS.items() if color == remote_color), remote_color)
    from datetime import datetime
    memo.updated_at = datetime.now().astimezone().isoformat(timespec='seconds')
    try:
        storage.save()  # durable local content before acknowledging a revision
    except Exception:
        memo.title, memo.body, memo.color, memo.updated_at, memo.pin_level, memo.pinned = before
        raise
    state[edit.memo_id] = {
        'revision': remote['revision'],
        'fingerprint': fingerprint({'title': remote['title'], 'body': remote['body'], 'color': remote_color, 'pin_level': remote.get('pin_level', 0)}),
        'status': 'active',
    }
    write_json_atomic(state_path, state)


class SyncConflict(RuntimeError):
    """A conflict that MUST NOT be silently resolved by choosing one side."""


class MemoSync:
    """Upload local snapshots and queue remote edits for Tk main thread.

    Worker never modifies memos.json, trash.json, or Tk widgets.
    """
    def __init__(self, directory: Path, interval: float = 30, incoming: queue.Queue | None = None):
        self.directory = Path(directory)
        self.interval = interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._generation_lock = threading.Lock()
        self._requested_generation = 0
        self._processed_generation = 0
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.initial_cycle_done = threading.Event()
        self.initial_pull_success = False
        self.uploaded = 0
        self.received = 0
        self.incoming = incoming

    def _request(self, config: dict, memo_id: str, payload: dict, revision: int, *, restore: bool = False) -> int:
        request = Request(
            config['server_url'] + '/v1/sync/notes/' + memo_id,
            data=json.dumps({**payload, 'expected_revision': revision, 'restore': restore}, ensure_ascii=False).encode('utf-8'),
            headers={'Authorization': f"Bearer {config['token']}", 'Content-Type': 'application/json',
                     'Accept': 'application/json', 'User-Agent': 'MemoCha-sync/0.1'},
            method='PUT',
        )
        with urlopen(request, timeout=10) as response:
            if response.status != 200:
                raise RuntimeError(f'HTTP {response.status}')
            obj = json.loads(response.read(10240).decode('utf-8'))
        if (not isinstance(obj, dict) or obj.get('id') != memo_id or
                type(obj.get('revision')) is not int or obj['revision'] != revision + 1):
            raise ValueError('同期応答の形式が不正です')
        return obj['revision']

    def _request_delete(self, config: dict, memo_id: str, revision: int, *, purge: bool) -> int:
        """Conditionally mark remote trash/purge. No untracked IDs are deleted."""
        request = Request(
            config['server_url'] + '/v1/sync/notes/' + memo_id,
            data=json.dumps({'expected_revision': revision, 'purge': purge}).encode('utf-8'),
            headers={'Authorization': f"Bearer {config['token']}", 'Content-Type': 'application/json',
                     'Accept': 'application/json', 'User-Agent': 'MemoCha-sync/0.2'},
            method='DELETE',
        )
        with urlopen(request, timeout=10) as response:
            if response.status != 200:
                raise RuntimeError(f'HTTP {response.status}')
            obj = json.loads(response.read(10240).decode('utf-8'))
        if (not isinstance(obj, dict) or obj.get('id') != memo_id or
                type(obj.get('revision')) is not int or obj['revision'] != revision + 1 or
                obj.get('status') != ('purged' if purge else 'trashed')):
            raise ValueError('削除同期の応答形式が不正です')
        return obj['revision']

    @staticmethod
    def _load_trash(directory: Path) -> tuple[set[str], bool]:
        """Don't infer permanent deletion if trash file does not exist."""
        path = directory / 'trash.json'
        if not path.exists():
            return set(), False
        data = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(data, dict) or data.get('format_version') != 1 or
                not isinstance(data.get('items'), list)):
            raise ValueError('ゴミ箱データの形式が不正です（削除同期を中断）')
        ids: set[str] = set()
        for item in data['items']:
            if (not isinstance(item, dict) or not isinstance(item.get('memo'), dict)
                    or not isinstance(item.get('deleted_at'), str)):
                raise ValueError('ゴミ箱のデータが不正です')
            key = item['memo'].get('id')
            if not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', key):
                raise ValueError('ゴミ箱の付箋IDが不正です')
            if key in ids:
                raise ValueError('ゴミ箱の付箋IDが重複しています')
            ids.add(key)
        return ids, True

    def _fetch_snapshot(self, config: dict) -> list[dict]:
        """Fetch every cloud row incl. tombstones. Refuse incomplete snapshots."""
        result: list[dict] = []
        seen: set[str] = set()
        after = ''
        while True:
            url = config['server_url'] + '/v1/sync/snapshot'
            if after:
                url += '?' + urlencode({'after': after})
            request = Request(url, headers={
                'Authorization': f"Bearer {config['token']}",
                'Accept': 'application/json', 'User-Agent': 'MemoCha-sync/0.3',
                'Cache-Control': 'no-store',
            }, method='GET')
            with urlopen(request, timeout=10) as response:
                if response.status != 200:
                    raise RuntimeError(f'HTTP {response.status}')
                raw = response.read(MAX_REMOTE_RESPONSE + 1)
            if len(raw) > MAX_REMOTE_RESPONSE:
                raise ValueError('クラウド応答が大きすぎます')
            page = json.loads(raw.decode('utf-8'))
            if (not isinstance(page, dict) or not isinstance(page.get('items'), list)
                    or len(page['items']) > 100):
                raise ValueError('クラウド一覧の形式が不正です')
            for item in page['items']:
                if not isinstance(item, dict):
                    raise ValueError('クラウドの付箋形式が不正です')
                key = item.get('id')
                if (not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', key)
                        or key in seen or (after and key <= after)):
                    raise ValueError('クラウドの付箋IDが不正です')
                if (type(item.get('pin_level')) is not int or item['pin_level'] not in (0, 1, 2)
                        or not isinstance(item.get('title'), str) or len(item['title']) > 100
                        or '\x00' in item['title'] or not isinstance(item.get('body'), str)
                        or len(item['body']) > 16000 or '\x00' in item['body']
                        or not isinstance(item.get('color'), str)
                        or not re.fullmatch(r'#[0-9a-fA-F]{6}', item['color'])
                        or type(item.get('revision')) is not int or item['revision'] < 1
                        or (item.get('deleted_at') is not None and not isinstance(item['deleted_at'], str))):
                    raise ValueError('クラウド付箋の内容が不正です')
                seen.add(key)
                result.append(item)
                if len(result) > MAX_REMOTE_NOTES:
                    raise ValueError('クラウド付箋が上限を超えています')
            next_cursor = page.get('next_cursor')
            if next_cursor is None:
                break
            if (not isinstance(next_cursor, str) or not page['items'] or
                    next_cursor != page['items'][-1]['id'] or (after and next_cursor <= after)):
                raise ValueError('クラウドのページ情報が不正です')
            after = next_cursor
        return result

    def pull_once(self, config: dict) -> int:
        """Read remote changes before any outbound writes; wait for Tk ACK."""
        if self.incoming is None or not config.get('receive_enabled'):
            return 0
        state_path = self.directory / STATE_FILE
        state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
        if not isinstance(state, dict):
            raise ValueError('同期履歴が不正です')
        memos_path = self.directory / 'memos.json'
        if not memos_path.exists():
            return 0
        local_data = json.loads(memos_path.read_text(encoding='utf-8'))
        if not isinstance(local_data, dict) or local_data.get('format_version') != 1 or not isinstance(local_data.get('memos'), list):
            raise ValueError('付箋データが不正です')
        local = {m['id']: m for m in local_data['memos']}
        if len(local) != len(local_data['memos']):
            raise ValueError('付箋IDが重複しています')
        cloud = {item['id']: item for item in self._fetch_snapshot(config)}
        count = 0
        for key, previous in state.items():
            if self._stop.is_set():
                return count
            if not isinstance(previous, dict) or not re.fullmatch(r'[a-fA-F0-9]{32}', key):
                raise ValueError('同期履歴が不正です')
            remote = cloud.get(key)
            if remote is None:
                # Remote disappears: no safe basis for restoring/pushing it.
                raise SyncConflict('クラウドに同期済みIDが見つかりません')
            rev = previous.get('revision')
            if type(rev) is not int or rev < 1:
                raise ValueError('同期履歴の更新番号が不正です')
            if remote['revision'] < rev:
                raise SyncConflict('クラウドの更新番号が過去に戻っています')
            if remote['revision'] == rev:
                continue
            status = previous.get('status', 'active')
            if status == 'active' and remote['deleted_at'] is not None and remote['deleted_at'] != 'PURGED':
                edit = RemoteTrash(key, rev, previous.get('fingerprint', ''), remote, self)
            elif status == 'trashed' and remote['deleted_at'] is None:
                if key in local:
                    raise SyncConflict('PC側で既に復元されています。同期の競合です')
                edit = RemoteRestore(key, rev, previous.get('fingerprint', ''), remote, self)
            elif status == 'active' and key in local and remote['deleted_at'] is None:
                if not acknowledged_payload_matches(local[key], previous.get('fingerprint', '')):
                    raise SyncConflict('PCとクラウドで同じ付箋が変更されています')
                edit = RemoteEdit(key, rev, previous['fingerprint'], remote, self)
            else:
                raise SyncConflict('削除・復元状態の競合です。PC側を保護します')
            self.incoming.put(edit)
            while not edit.done.wait(0.2):
                if self._stop.is_set():
                    return count
            if not edit.accepted:
                raise SyncConflict(edit.error)
            count += 1
        # Cloud-created notes are not in the Windows queue. Import only IDs
        # that have never been acknowledged locally, and never import trash.
        trash_ids, _ = self._load_trash(self.directory)
        imported_this_cycle = 0
        for key, remote in cloud.items():
            if imported_this_cycle >= MAX_NEW_IMPORTS_PER_CYCLE:
                break
            if self._stop.is_set():
                return count
            if key in state or remote['deleted_at'] is not None:
                continue
            if key in trash_ids:
                raise SyncConflict('クラウドの新規付箋とPCゴミ箱のIDが競合しています')
            if key in local:
                if fingerprint(sync_payload(local[key])) != fingerprint({
                        'title': remote['title'], 'body': remote['body'], 'color': remote['color'].upper(),
                        'pin_level': remote.get('pin_level', 0)}):
                    raise SyncConflict('PCに同じIDの異なる内容があります')
            edit = RemoteCreate(key, remote, self)
            self.incoming.put(edit)
            while not edit.done.wait(0.2):
                if self._stop.is_set():
                    return count
            if not edit.accepted:
                raise SyncConflict(edit.error)
            count += 1
            imported_this_cycle += 1
        self.received += count
        return count

    def sync_once(self) -> int:
        config = load_settings(self.directory)
        if not config['enabled']:
            return 0
        validate_url(config['server_url'])
        validate_token(config['token'])
        source = self.directory / 'memos.json'
        if not source.exists():
            return 0
        data = json.loads(source.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('format_version') != 1 or not isinstance(data.get('memos'), list):
            raise ValueError('ローカル付箋の形式が不正です')
        state_path = self.directory / STATE_FILE
        state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
        if not isinstance(state, dict):
            raise ValueError('同期状態ファイルが不正です（上書きしません）')
        trash_ids, has_trash = self._load_trash(self.directory)
        live_memos: dict[str, dict] = {}
        for memo in data['memos']:
            if (not isinstance(memo, dict) or not isinstance(memo.get('id'), str) or
                    not re.fullmatch(r'[0-9a-fA-F]{32}', memo['id'])):
                raise ValueError('付箋IDが不正です')
            if memo['id'] in live_memos:
                raise ValueError('付箋IDが重複しています')
            live_memos[memo['id']] = memo
        # During a two-file delete or restore, the note can briefly appear in
        # both stores. Wait for the next stable snapshot, never guess.
        if trash_ids.intersection(live_memos):
            raise ValueError('保存途中のメモを検出しました。次回再同期します')
        changed = 0
        for key, memo in live_memos.items():
            if self._stop.is_set():
                break
            payload = sync_payload(memo)
            sig = fingerprint(payload)
            previous = state.get(key, {})
            if not isinstance(previous, dict):
                raise ValueError('同期履歴が不正です')
            if previous.get('status') == 'purged':
                raise ValueError('完全削除済みIDが再利用されています。同期を停止します')
            if previous.get('fingerprint') == sig and previous.get('status', 'active') == 'active':
                continue
            revision = previous.get('revision', 0)
            if type(revision) is not int or revision < 0:
                raise ValueError('同期履歴が不正です')
            new_revision = self._request(config, key, payload, revision,
                                         restore=previous.get('status') == 'trashed')
            state[key] = {'revision': new_revision, 'fingerprint': sig, 'status': 'active'}
            write_json_atomic(state_path, state)
            changed += 1
        # Only notes previously ACKed by Cloudflare may be deleted remotely.
        # An unsynced note in the trash has no remote counterpart to delete.
        for key, previous in list(state.items()):
            if self._stop.is_set():
                break
            if key in live_memos:
                continue
            if not isinstance(previous, dict) or not re.fullmatch(r'[0-9a-fA-F]{32}', key):
                raise ValueError('同期履歴が不正です')
            revision = previous.get('revision')
            if type(revision) is not int or revision < 1:
                raise ValueError('同期履歴が不正です')
            if key in trash_ids:
                if previous.get('status') in ('trashed', 'purged'):
                    continue
                target = 'trashed'
            elif has_trash:
                if previous.get('status') == 'purged':
                    continue
                target = 'purged'
            else:
                # Missing trash.json may mean the local file is not available.
                # Fail safe and do NOT interpret absence as permanent deletion.
                continue
            next_revision = self._request_delete(config, key, revision, purge=target == 'purged')
            state[key] = {'revision': next_revision, 'status': target,
                          'fingerprint': previous.get('fingerprint', '')}
            write_json_atomic(state_path, state)
            changed += 1
        self.uploaded += changed
        self.last_error = None
        return changed

    def request_sync(self) -> int:
        """Wake the worker for a locally saved change (including soft delete)."""
        with self._generation_lock:
            self._requested_generation += 1
            generation = self._requested_generation
        self._wake.set()
        return generation

    def cycle_finished(self, generation: int) -> bool:
        """True only after a worker pass which observed this request."""
        with self._generation_lock:
            return self._processed_generation >= generation

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name='MemoCha-sync')
        self._thread.start()

    def _run(self):
        # A request after the worker starts is handled even if its normal
        # interval has not elapsed. Failed requests keep their durable files
        # and are retried on the next cycle.
        retry_delay = min(self.interval, 5.0)
        while not self._stop.is_set():
            with self._generation_lock:
                observed_generation = self._requested_generation
            network_error = False
            error = None
            try:
                config = load_settings(self.directory)
                if config['enabled'] and config.get('receive_enabled'):
                    self.pull_once(config)
                    self.initial_pull_success = True
                if not self._stop.is_set():
                    self.sync_once()
            except SyncConflict as exc:
                error = '同期競合：' + str(exc)
            except HTTPError as exc:
                error = ('競合：クラウド側の変更を上書きしません' if exc.code == 409
                         else f'HTTP {exc.code}')
                network_error = exc.code == 429 or exc.code >= 500
            except (URLError, OSError, ValueError, RuntimeError, KeyError, TypeError, CloudConfigError) as exc:
                error = type(exc).__name__
                network_error = isinstance(exc, (URLError, TimeoutError, ConnectionError))
            if error is not None:
                self.last_error = error
            self.initial_cycle_done.set()
            with self._generation_lock:
                self._processed_generation = max(self._processed_generation, observed_generation)
                pending = self._requested_generation > self._processed_generation
            if self._stop.is_set():
                break
            if pending:
                continue
            if network_error:
                delay = retry_delay
                retry_delay = min(self.interval, retry_delay * 2)
            else:
                delay = self.interval
                retry_delay = min(self.interval, 5.0)
            self._wake.clear()
            # If a request arrived immediately before clear(), it is still
            # visible via the monotonically increasing generation counter.
            with self._generation_lock:
                pending = self._requested_generation > self._processed_generation
            if not pending:
                self._wake.wait(delay)

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread is not None and threading.current_thread() is not self._thread:
            self._thread.join(timeout=0.5)
        self._thread = None
