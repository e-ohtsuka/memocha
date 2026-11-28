"""MemoCha v0.3 integration prototype: loopback-only, authenticated command inbox.

The existing MemoCha UI consumes queued commands on Tk's main thread.
The HTTP handler runs only on localhost and never accesses Tk widgets.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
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


def app_data_directory() -> Path:
    """Use MemoCha's existing Windows data location, with a testable fallback."""
    if sys.platform == 'win32':
        return Path(os.environ.get('APPDATA') or (Path.home() / 'AppData' / 'Roaming')) / 'MemoCha'
    return Path.home() / '.memocha'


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


def make_server(inbox: MemoChaInbox, token: str, *, port: int = 8765) -> ThreadingHTTPServer:
    # Bind only to the loopback address. Never use 0.0.0.0 for this prototype.
    return ThreadingHTTPServer(('127.0.0.1', port), make_handler(inbox, token))


def main() -> None:
    parser = argparse.ArgumentParser(description='MemoCha ローカル連携受信サーバー（本体統合済み）')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    inbox = MemoChaInbox()
    token = load_or_create_token(inbox.directory)
    with make_server(inbox, token, port=args.port) as server:
        print(f'MemoChaBridge: http://127.0.0.1:{server.server_port}', flush=True)
        print(f'認証トークン保存先: {inbox.directory / "bridge_token.txt"}', flush=True)
        print('メモチャ本体を起動すると受信した付箋が表示されます。', flush=True)
        try:
            server.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
