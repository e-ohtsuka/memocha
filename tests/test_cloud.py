"""Offline cloud receive tests; no internet connection needed."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memocha_bridge import MemoChaInbox
from memocha_cloud import CloudConfigError, CloudReceiver, load_cloud_config


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.inbox = MemoChaInbox(self.directory)

    def test_absent_config_does_not_connect(self):
        self.assertIsNone(load_cloud_config(self.directory))

    def test_secure_config(self):
        conf = {'server_url': 'https://example.workers.dev/', 'receive_token': 'a'*40}
        (self.directory/'cloud_link.json').write_text(json.dumps(conf), encoding='utf-8')
        self.assertEqual(load_cloud_config(self.directory)['server_url'], 'https://example.workers.dev')

    def test_http_rejected(self):
        (self.directory/'cloud_link.json').write_text(json.dumps({'server_url':'http://localhost', 'receive_token':'a'*40}))
        with self.assertRaises(CloudConfigError):
            load_cloud_config(self.directory)

    def test_pull_saved_before_ack(self):
        receiver = CloudReceiver(self.inbox, {'server_url':'https://example.workers.dev','receive_token':'a'*40})
        message = {'id':'11111111-1111-1111-1111-111111111111','key':'test','title':'日本語','body':'本文'}
        calls = []
        def request(method, route, data=None):
            calls.append((method, route, data))
            if method == 'GET':
                return {'items':[message]}
            self.assertEqual(len(list(self.inbox.pending.glob('*.json'))), 1)
            return {'status':'acknowledged'}
        receiver._request = request
        self.assertEqual(receiver.poll_once(), 1)
        self.assertEqual(calls[1][2]['ids'], [message['id']])

    def test_validation_prevents_ack(self):
        receiver = CloudReceiver(self.inbox, {'server_url':'https://example.workers.dev','receive_token':'a'*40})
        calls=[]
        def request(method, route, data=None):
            calls.append(method)
            return {'items':[{'id':'11111111-1111-1111-1111-111111111111','key':'a','title':'hi','body':42}]}
        receiver._request=request
        with self.assertRaises(Exception):
            receiver.poll_once()
        self.assertEqual(calls, ['GET'])

    def test_failed_ack_leaves_durable_queue(self):
        receiver = CloudReceiver(self.inbox, {'server_url':'https://example.workers.dev','receive_token':'a'*40})
        message = {'id':'11111111-1111-1111-1111-111111111111','key':'a','title':'hi','body':'text'}
        def request(method, route, data=None):
            if method == 'GET':
                return {'items':[message]}
            raise OSError('offline')
        receiver._request=request
        with self.assertRaises(OSError):
            receiver.poll_once()
        self.assertEqual(len(list(self.inbox.pending.glob('*.json'))), 1)

if __name__ == '__main__':
    unittest.main()
