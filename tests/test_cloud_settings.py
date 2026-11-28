"""Cloud settings: safe opt-in, no plaintext secrets and authenticated connectivity."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memocha_cloud import (CloudConfigError, CloudReceiver, load_cloud_config,
                           load_cloud_settings, save_cloud_settings)
from memocha_bridge import MemoChaInbox

class CloudSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        # Mock DPAPI only for non-Windows unit tests. Real Windows uses crypt32.
        def protect(token): return b'ENCRYPTED:' + token.encode('utf-8')
        def unprotect(blob): return blob.removeprefix(b'ENCRYPTED:').decode('utf-8')
        self.p1 = patch('memocha_cloud.protect_token', side_effect=protect)
        self.p2 = patch('memocha_cloud.unprotect_token', side_effect=unprotect)
        self.p1.start(); self.p2.start()
        self.addCleanup(self.p1.stop); self.addCleanup(self.p2.stop)

    def test_initial_off_and_no_network(self):
        self.assertIsNone(load_cloud_config(self.base))
        self.assertFalse(load_cloud_settings(self.base)['enabled'])

    def test_persist_secret_separately_and_disable_without_deleting(self):
        token = 'a' * 64
        save_cloud_settings(self.base, enabled=True, server_url='https://example.workers.dev/', receive_token=token)
        raw = (self.base / 'cloud_link.json').read_text(encoding='utf-8')
        self.assertNotIn(token, raw)
        self.assertEqual(json.loads(raw), {'enabled':True,'server_url':'https://example.workers.dev'})
        self.assertEqual((self.base/'cloud_token.dpapi').read_bytes(), b'ENCRYPTED:' + token.encode())
        self.assertEqual(load_cloud_config(self.base)['receive_token'], token)
        save_cloud_settings(self.base, enabled=False, server_url='https://example.workers.dev', receive_token=token)
        self.assertIsNone(load_cloud_config(self.base))
        self.assertEqual(load_cloud_settings(self.base)['receive_token'], token)

    def test_no_token_when_off(self):
        save_cloud_settings(self.base, enabled=False, server_url='', receive_token='')
        self.assertFalse((self.base/'cloud_token.dpapi').exists())

    def test_invalid_url_does_not_modify_previous_settings(self):
        save_cloud_settings(self.base, enabled=True, server_url='https://example.workers.dev', receive_token='a'*40)
        before = (self.base/'cloud_link.json').read_bytes()
        with self.assertRaises(CloudConfigError):
            save_cloud_settings(self.base, enabled=True, server_url='http://test', receive_token='b'*40)
        self.assertEqual((self.base/'cloud_link.json').read_bytes(), before)

    def test_legacy_cleartext_migration(self):
        legacy = {'server_url':'https://example.workers.dev','receive_token':'c'*50}
        (self.base/'cloud_link.json').write_text(json.dumps(legacy), encoding='utf-8')
        self.assertEqual(load_cloud_config(self.base)['receive_token'], 'c'*50)
        save_cloud_settings(self.base, enabled=True, server_url=legacy['server_url'], receive_token=legacy['receive_token'])
        self.assertNotIn('receive_token', (self.base/'cloud_link.json').read_text(encoding='utf-8'))

    def test_request_user_agent_is_explicit(self):
        receiver = CloudReceiver(MemoChaInbox(self.base), {'server_url':'https://example.workers.dev', 'receive_token':'d'*64})
        class FakeResponse:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, n): return b'{"items":[]}'
        with patch('memocha_cloud.urlopen', return_value=FakeResponse()) as urlopen:
            receiver._request('GET','/v1/notes/pending?limit=1')
            request = urlopen.call_args.args[0]
            self.assertIn('MemoCha/0.6.2', request.get_header('User-agent'))
            self.assertEqual(request.get_header('Authorization'), 'Bearer ' + 'd'*64)

if __name__ == '__main__': unittest.main()
