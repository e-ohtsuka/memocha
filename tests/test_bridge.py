import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from memocha_bridge import MemoChaInbox, ValidationError, make_server, validate_upsert


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.inbox = MemoChaInbox(Path(self.temp.name))
        self.token = 'dummy-token-for-test-only-at-least-thirtytwo'
        self.server = make_server(self.inbox, self.token, port=0)
        self.addCleanup(self.server.server_close)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.server.shutdown)
        self.url = f'http://127.0.0.1:{self.server.server_port}/v1/notes/upsert'

    def request(self, payload, token=None):
        request = Request(self.url,
                          data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          method='POST',
                          headers={'Content-Type': 'application/json',
                                   'Authorization': 'Bearer ' + (token or self.token)})
        return urlopen(request, timeout=3)

    def test_queues_unicode_json_and_callback(self):
        with self.request({'key': 'python-basics', 'title': '覚え書き',
                           'body': '辞書に対する in はキー判定。'}) as response:
            self.assertEqual(response.status, 202)
            response_data = json.loads(response.read())
        self.assertEqual(response_data['key'], 'python-basics')
        stored = list(self.inbox.pending.glob('*.json'))
        self.assertEqual(len(stored), 1)
        self.assertIn('覚え書き', stored[0].read_text(encoding='utf-8'))
        received = []
        self.assertEqual(self.inbox.process_pending(received.append), 1)
        self.assertEqual(received[0]['operation'], 'upsert')
        self.assertFalse(list(self.inbox.pending.glob('*.json')))
        self.assertEqual(len(list(self.inbox.completed.glob('*.json'))), 1)

    def test_token_is_required(self):
        with self.assertRaises(HTTPError) as ctx:
            self.request({'key': 'x', 'title': 'T', 'body': 'B'}, 'wrong')
        self.assertEqual(ctx.exception.code, 401)
        self.assertFalse(self.inbox.pending.exists())

    def test_invalid_payload_cannot_write(self):
        for payload in [
            {'key': '../hack', 'title': 'A', 'body': 'B', 'path': 'C:/'},
            {'key': 'x', 'title': 'A', 'body': ''},
            {'key': 'x', 'title': 'A', 'body': 'text', 'color': 'red'},
        ]:
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPError) as ctx:
                    self.request(payload)
                self.assertEqual(ctx.exception.code, 400)
        self.assertFalse(list(self.inbox.pending.glob('*.json')))

    def test_failed_callback_keeps_pending_for_retry(self):
        self.inbox.enqueue({'key': 'same-key', 'title': 'Before', 'body': 'Body'})
        def fail(_command):
            raise RuntimeError('store unavailable')
        with self.assertRaises(RuntimeError):
            self.inbox.process_pending(fail)
        self.assertEqual(len(list(self.inbox.pending.glob('*.json'))), 1)

    def test_validations(self):
        with self.assertRaises(ValidationError):
            validate_upsert({'key': 'foo', 'title': 'title', 'body': 'x' * 16001})
        self.assertEqual(validate_upsert({'key': 'x', 'title': 'title', 'body': 'body',
                                          'color': '#aabbcc'})['color'], '#AABBCC')


if __name__ == '__main__':
    unittest.main()
