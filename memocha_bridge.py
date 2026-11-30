"""MemoCha v0.3 integration prototype: loopback-only, authenticated command inbox.

The existing MemoCha UI consumes queued commands on Tk's main thread.
The HTTP handler runs only on localhost and never accesses Tk widgets.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import stat
import sys
import tempfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit
from uuid import uuid4

MAX_REQUEST_BYTES = 64 * 1024
MAX_TITLE_CHARS = 100
MAX_BODY_CHARS = 16_000
MAX_KEY_CHARS = 160
PRODUCTION_BRIDGE_PORT = 8765
DEVELOPMENT_BRIDGE_PORT = 8766


def app_data_directory(*, development: bool | None = None) -> Path:
    """Resolve the selected profile without migrating or copying any data."""
    if development is None:
        development = not getattr(sys, 'frozen', False)
    if development:
        return development_data_dir()
    if sys.platform == 'win32':
        return Path(os.environ.get('APPDATA') or (Path.home() / 'AppData' / 'Roaming')) / 'MemoCha'
    return Path.home() / '.memocha'


def _development_path_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    reparse = getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if stat.S_ISLNK(info.st_mode) or reparse:
        raise RuntimeError('開発版の保存先にリンクが含まれています。')
    return info


def _check_profile_path(path: Path) -> None:
    if (not path.is_absolute() or '..' in path.parts or path.drive.startswith('\\\\')
            or (sys.platform == 'win32' and any(
                ':' in part or part.endswith(('.', ' ')) for part in path.parts[1:]
            ))):
        raise RuntimeError('開発版の保存先を安全に解決できません。')


def development_data_dir() -> Path:
    if sys.platform == 'win32':
        raw = os.environ.get('LOCALAPPDATA')
        if not raw:
            raise RuntimeError('開発版の LOCALAPPDATA が無効です。')
        base, name = Path(raw), 'MemoCha-dev'
    else:
        base, name = Path.home(), '.memocha-dev'

    _check_profile_path(base)
    data = base / name
    production = app_data_directory(development=False)
    # 運用側のパスに曖昧な表記がある場合も、重複の判定を省略せず停止する。
    _check_profile_path(production)
    if data.is_relative_to(production) or production.is_relative_to(data):
        raise RuntimeError('開発版と通常使用モードの保存先が重複しています。')

    # 親から順に確認し、リンク先のディレクトリや通常使用モードのデータをたどらない。
    for directory in (*reversed(base.parents), base):
        try:
            info = _development_path_stat(directory)
        except OSError as exc:
            raise RuntimeError('開発版の保存先を安全に解決できません。') from exc
        if not stat.S_ISDIR(info.st_mode):
            raise RuntimeError('開発版の保存先を安全に解決できません。')
    # 短縮名などの別表記で通常使用プロファイルとの重複確認をすり抜けないようにする。
    if base.resolve(strict=True) != base:
        raise RuntimeError('開発版の保存先を安全に解決できません。')
    try:
        info = _development_path_stat(data)
    except FileNotFoundError:
        return data
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError('開発版の保存先はフォルダである必要があります。')

    def fail_walk(error: OSError) -> None:
        raise error

    for directory, folders, files in os.walk(data, onerror=fail_walk):
        for name in (*folders, *files):
            item = _development_path_stat(Path(directory) / name)
            if not (stat.S_ISREG(item.st_mode) or stat.S_ISDIR(item.st_mode)):
                raise RuntimeError('開発版の保存先に通常のファイル・フォルダ以外が含まれています。')
            if stat.S_ISREG(item.st_mode) and item.st_nlink > 1:
                raise RuntimeError('開発版の保存先にハードリンクが含まれています。')
    return data


def block_development_network(event: str, _args: tuple) -> None:
    # 受信用のループバック待受は許可し、クライアント側の通信と名前解決を停止する。
    if event in {'socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname',
                 'socket.gethostbyaddr', 'socket.getnameinfo', 'socket.sendto',
                 'socket.sendmsg'}:
        raise PermissionError('開発版では外部接続を無効にしています。')


class ValidationError(ValueError):
    pass


def validate_upsert(request: object) -> dict:
    """Normalize a single create-or-update request, rejecting unknown fields."""
    if not isinstance(request, dict):
        raise ValidationError('JSONオブジェクトを指定してください。')
    allowed = {'key', 'title', 'body', 'color'}
    if set(request) - allowed:
        raise ValidationError('未対応の項目が含まれています。')

    def require_text(key: str, limit: int, *, optional: bool = False) -> str:
        value = request.get(key, '')
        if not isinstance(value, str):
            raise ValidationError(f'{key} は文字列にしてください。')
        value = value.strip()
        if not optional and not value:
            raise ValidationError(f'{key} は必須です。')
        if len(value) > limit:
            raise ValidationError(f'{key} の文字数が上限を超えています。')
        if '\x00' in value:
            raise ValidationError(f'{key} に利用できない文字があります。')
        return value

    external_key = require_text('key', MAX_KEY_CHARS)
    title = require_text('title', MAX_TITLE_CHARS)
    body = require_text('body', MAX_BODY_CHARS)
    color = require_text('color', 7, optional=True)
    if color and (len(color) != 7 or color[0] != '#' or
                  any(c not in '0123456789abcdefABCDEF' for c in color[1:])):
        raise ValidationError('color は #RRGGBB 形式にしてください。')
    command = {
        'schema_version': 1,
        'command_id': str(uuid4()),
        'operation': 'upsert',
        'key': external_key,
        'title': title,
        'body': body,
        'submitted_at': datetime.now(timezone.utc).isoformat(),
    }
    if color:
        command['color'] = color.upper()
    return command


def write_json_atomic(destination: Path, value: dict) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(
        dir=destination.parent, prefix='.memocha-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write('\n')
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, destination)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


class MemoChaInbox:
    """Durable commands awaiting integration with the existing Tkinter UI."""

    def __init__(self, data_dir: Path | None = None):
        self.directory = Path(data_dir) if data_dir is not None else app_data_directory()
        self.pending = self.directory / 'bridge_inbox' / 'pending'
        self.completed = self.directory / 'bridge_inbox' / 'completed'

    def enqueue(self, request: object) -> dict:
        command = validate_upsert(request)
        self.pending.mkdir(parents=True, exist_ok=True)
        write_json_atomic(self.pending / f"{command['command_id']}.json", command)
        return command

    def process_pending(self, apply_command: Callable[[dict], None], *, limit: int = 20) -> int:
        """Call the existing app's upsert callback; remove only after success.

        The callback MUST upsert by `key` and save its state atomically. This is
        at-least-once delivery: the same command may be retried after a crash.
        """
        if limit < 1:
            raise ValueError('limit must be positive')
        if not self.pending.exists():
            return 0
        processed = 0
        for path in sorted(self.pending.glob('*.json'))[:limit]:
            # Never process a temporary file. Malformed JSON is left for review.
            command = json.loads(path.read_text(encoding='utf-8'))
            if command.get('schema_version') != 1 or command.get('operation') != 'upsert':
                raise ValidationError(f'未対応の命令形式: {path.name}')
            # Basic content revalidation (command ID is not accepted as input).
            validate_upsert({k: command[k] for k in ('key', 'title', 'body') if k in command} |
                            ({'color': command['color']} if 'color' in command else {}))
            apply_command(command)  # May raise: do NOT mark as completed.
            self.completed.mkdir(parents=True, exist_ok=True)
            os.replace(path, self.completed / path.name)
            processed += 1
        return processed


def load_or_create_token(data_dir: Path) -> str:
    token_file = data_dir / 'bridge_token.txt'
    if token_file.exists():
        token = token_file.read_text(encoding='utf-8').strip()
        if len(token) < 32:
            raise RuntimeError('既存トークンの形式が不正です。')
        return token
    data_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(48)
    try:
        with token_file.open('x', encoding='utf-8', newline='\n') as file:
            file.write(token + '\n')
    except FileExistsError:
        return load_or_create_token(data_dir)
    return token


def make_handler(inbox: MemoChaInbox, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'MemoChaBridge/0.3'
        sys_version = ''

        def _reply(self, status: int, result: dict):
            data = json.dumps(result, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if urlsplit(self.path).path == '/health':
                self._reply(200, {'service': 'MemoChaBridge', 'status': 'ready',
                                  'delivery': 'queued'})
            else:
                self._reply(404, {'error': 'not_found'})

        def do_POST(self):
            if urlsplit(self.path).path != '/v1/notes/upsert':
                self._reply(404, {'error': 'not_found'})
                return
            supplied = self.headers.get('Authorization', '')
            if not secrets.compare_digest(supplied, f'Bearer {token}'):
                self._reply(401, {'error': 'unauthorized'})
                return
            content_type = self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
            if content_type != 'application/json':
                self._reply(415, {'error': 'json_required'})
                return
            length_header = self.headers.get('Content-Length', '')
            try:
                length = int(length_header)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_REQUEST_BYTES:
                self._reply(413, {'error': 'invalid_size'})
                return
            try:
                body = self.rfile.read(length)
                payload = json.loads(body.decode('utf-8'))
                command = inbox.enqueue(payload)
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
                self._reply(400, {'error': 'invalid_input', 'detail': str(exc)})
                return
            except OSError:
                self._reply(500, {'error': 'storage_error'})
                return
            self._reply(202, {'status': 'queued', 'command_id': command['command_id'],
                              'key': command['key']})

        def log_message(self, format_string: str, *args):
            # Suppress accidental disclosure of body and auth values in logs.
            return
    return Handler


def make_server(inbox: MemoChaInbox, token: str, *, port: int | None = None) -> ThreadingHTTPServer:
    # Bind only to the loopback address. Never use 0.0.0.0 for this prototype.
    if port is None:
        port = PRODUCTION_BRIDGE_PORT if getattr(sys, 'frozen', False) else DEVELOPMENT_BRIDGE_PORT
    return ThreadingHTTPServer(('127.0.0.1', port), make_handler(inbox, token))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='MemoCha 開発用ローカル受信サーバー（本体にも統合）', allow_abbrev=False)
    parser.add_argument('--port', type=int, default=DEVELOPMENT_BRIDGE_PORT)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535 or args.port == PRODUCTION_BRIDGE_PORT:
        parser.error('開発用の待受ポートを指定してください（8765 は通常使用モード専用です）。')
    try:
        inbox = MemoChaInbox(development_data_dir())
        sys.addaudithook(block_development_network)
        token = load_or_create_token(inbox.directory)
        server = make_server(inbox, token, port=args.port)
    except RuntimeError as exc:
        parser.exit(1, f'開発用受信サーバーを開始できません：{exc}\n')
    except (OSError, ValueError):
        parser.exit(1, '開発用受信サーバーを開始できません。保存先と待受ポートを確認してください。\n')
    with server:
        print(f'MemoChaBridge: http://127.0.0.1:{server.server_port}', flush=True)
        print(f'認証トークン保存先: {inbox.directory / "bridge_token.txt"}', flush=True)
        print('メモチャ本体を起動すると受信した付箋が表示されます。', flush=True)
        try:
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
