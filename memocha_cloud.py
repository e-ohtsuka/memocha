"""MemoCha optional HTTPS relay client. No cloud configuration means no network calls."""
from __future__ import annotations

import json
import os
import sys
import ctypes
from ctypes import wintypes
import re
import threading
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from memocha_bridge import MemoChaInbox, ValidationError, validate_upsert, write_json_atomic

CONFIG_FILENAME = 'cloud_link.json'
MAX_BATCH = 20


class CloudConfigError(ValueError):
    pass


TOKEN_FILENAME = 'cloud_token.dpapi'


def _validate_url(uri: str) -> str:
    if not isinstance(uri, str):
        raise CloudConfigError('接続先URLを入力してください')
    uri = uri.strip()
    parsed = urlparse(uri)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or
            parsed.password or parsed.query or parsed.fragment or
            parsed.path not in ('', '/')):
        raise CloudConfigError('接続先は https:// で始まるサーバーURLを入力してください')
    return uri.rstrip('/')


def _validate_token(token: str) -> str:
    if not isinstance(token, str) or not 32 <= len(token) <= 512 or re.search(r'\s', token):
        raise CloudConfigError('受信用認証キーは空白のない32～512文字にしてください')
    return token


def _dpapi_transform(value: bytes, *, decrypt: bool) -> bytes:
    """Encrypt/decrypt using current Windows user's DPAPI; never store cleartext."""
    if sys.platform != 'win32':
        raise CloudConfigError('認証キーの保存はWindows版で利用してください')

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(value)
    source = DATA_BLOB(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = DATA_BLOB()
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    crypt32.CryptProtectData.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_wchar_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    fn = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    if not ok:
        raise CloudConfigError(f'Windowsの認証キー保護に失敗しました (Win32: {ctypes.get_last_error()})')
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)


def protect_token(token: str) -> bytes:
    return _dpapi_transform(token.encode('utf-8'), decrypt=False)


def unprotect_token(blob: bytes) -> str:
    try:
        return _dpapi_transform(blob, decrypt=True).decode('utf-8')
    except UnicodeDecodeError as exc:
        raise CloudConfigError('受信用認証キーを復元できません') from exc


def load_cloud_settings(data_dir: Path) -> dict:
    """Public UI settings only. Never return credentials from JSON."""
    path = Path(data_dir) / CONFIG_FILENAME
    if not path.exists():
        return {'enabled': False, 'server_url': '', 'receive_token': ''}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise CloudConfigError('クラウド設定を読み込めません') from exc
    if not isinstance(data, dict):
        raise CloudConfigError('クラウド設定の形式が不正です')
    # Older developer builds used a cleartext receive_token in cloud_link.json.
    # Read the legacy value only in memory, so the user can migrate via Save.
    token = data.get('receive_token', '')
    encrypted = Path(data_dir) / TOKEN_FILENAME
    if encrypted.is_file():
        try:
            token = unprotect_token(encrypted.read_bytes())
        except OSError as exc:
            raise CloudConfigError('保存済み認証キーを読み込めません') from exc
    if not isinstance(token, str):
        raise CloudConfigError('認証キーの形式が不正です')
    return {
        'enabled': data.get('enabled', bool(data.get('receive_token'))),
        'server_url': str(data.get('server_url', '')),
        'receive_token': token,
    }


def save_cloud_settings(data_dir: Path, *, enabled: bool, server_url: str, receive_token: str) -> None:
    """Validate before modification. Config contains no secret; DPAPI protects token."""
    data_dir = Path(data_dir)
    if enabled:
        server_url = _validate_url(server_url)
        receive_token = _validate_token(receive_token)
    elif server_url.strip():
        server_url = _validate_url(server_url)
    else:
        server_url = ''
    if receive_token:
        _validate_token(receive_token)
        encrypted = protect_token(receive_token)
        data_dir.mkdir(parents=True, exist_ok=True)
        import tempfile
        fd, tmp = tempfile.mkstemp(dir=data_dir, prefix='.cloud-token-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(encrypted)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, data_dir / TOKEN_FILENAME)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    # Store enabled flag as explicit OFF by default; no cloud requests when disabled.
    write_json_atomic(data_dir / CONFIG_FILENAME, {
        'enabled': bool(enabled), 'server_url': server_url,
    })


def load_cloud_config(data_dir: Path) -> dict | None:
    settings = load_cloud_settings(data_dir)
    if settings['enabled'] is not True:
        return None
    return {'server_url': _validate_url(settings['server_url']),
            'receive_token': _validate_token(settings['receive_token'])}


class CloudReceiver:
    """Poll relay; persist locally *before* acknowledgement. Thread-safe for UI."""

    def __init__(self, inbox: MemoChaInbox, config: dict, interval: float = 20):
        self.inbox = inbox
        self.config = config
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None
        self.received = 0

    def _request(self, method: str, route: str, payload: dict | None = None) -> dict:
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        request = Request(
            self.config['server_url'] + route,
            data=body,
            headers={'Authorization': f"Bearer {self.config['receive_token']}",
                     'Accept': 'application/json', 'Content-Type': 'application/json',
                     'User-Agent': 'MemoCha/0.6.2 (Windows; cloud receiver)'},
            method=method,
        )
        with urlopen(request, timeout=8) as response:
            if response.status != 200:
                raise RuntimeError(f'クラウド受信エラー HTTP {response.status}')
            result = json.loads(response.read(512_000).decode('utf-8'))
        if not isinstance(result, dict):
            raise ValueError('サーバーの応答形式が不正です')
        return result

    def poll_once(self) -> int:
        data = self._request('GET', f'/v1/notes/pending?limit={MAX_BATCH}')
        items = data.get('items')
        if not isinstance(items, list) or len(items) > MAX_BATCH:
            raise ValueError('受信データの形式が不正です')
        complete_ids = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                raise ValueError('受信したメモIDが不正です')
            message_id = item['id']
            if not re.fullmatch(r'[a-fA-F0-9-]{36}', message_id):
                raise ValueError('受信したメモIDが不正です')
            fields = {key: item[key] for key in ('key', 'title', 'body', 'color') if key in item}
            # Validating means we never write untrusted commands straight to Tk.
            validate_upsert(fields)
            self.inbox.enqueue(fields)  # Atomic disk write. Safe if app crashes here.
            complete_ids.append(message_id)
        if complete_ids:
            # On an ACK failure, same items may be queued again. Upsert by key is idempotent.
            self._request('POST', '/v1/notes/ack', {'ids': complete_ids})
        self.received += len(complete_ids)
        self.last_error = None
        return len(complete_ids)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name='MemoCha-cloud-receiver')
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
            except (HTTPError, URLError, OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
                # Network interruptions must not interrupt the sticky-note app.
                self.last_error = type(exc).__name__
            if self._stop.wait(self.interval):
                break

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.0)
