"""Opt-in cloud upload: do not modify local notes, protect revision history."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memocha_sync import MemoSync, fingerprint, load_settings, save_settings, sync_payload


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.secret = 's' * 64
        self.p1 = patch('memocha_sync.protect_token', side_effect=lambda v: b'SAFE:' + v.encode())
        self.p2 = patch('memocha_sync.unprotect_token', side_effect=lambda v: v.removeprefix(b'SAFE:').decode())
        self.p1.start(); self.p2.start()
        self.addCleanup(self.p1.stop); self.addCleanup(self.p2.stop)
        self.memo = {'id':'a'*32,'title':'予定','body':'パン','color':'ピンク'}

    def enable(self):
        save_settings(self.base, enabled=True, server_url='https://example.workers.dev', token=self.secret)

    def save_memos(self):
        (self.base/'memos.json').write_text(json.dumps({'format_version':1,'memos':[self.memo]}), encoding='utf-8')

    def test_initially_disabled_and_no_upload(self):
        self.assertFalse(load_settings(self.base)['enabled'])
        self.save_memos()
        with patch.object(MemoSync, '_request') as fn:
            self.assertEqual(MemoSync(self.base).sync_once(), 0)
            fn.assert_not_called()

    def test_no_plaintext_token(self):
        self.enable()
        self.assertNotIn(self.secret, (self.base/'sync_link.json').read_text())
        self.assertEqual((self.base/'sync_token.dpapi').read_bytes(), b'SAFE:' + self.secret.encode())
        self.assertEqual(load_settings(self.base)['token'], self.secret)

    def test_upload_once_and_revision_after_edit(self):
        self.enable(); self.save_memos()
        original = (self.base/'memos.json').read_bytes()
        with patch.object(MemoSync, '_request', side_effect=[1,2]) as send:
            cli = MemoSync(self.base)
            self.assertEqual(cli.sync_once(), 1)
            self.assertEqual(cli.sync_once(), 0)
            self.memo['body']='パンと牛乳'; self.save_memos()
            self.assertEqual(cli.sync_once(), 1)
            self.assertEqual(send.call_args_list[0].args[-1], 0)
            self.assertEqual(send.call_args_list[1].args[-1], 1)
        self.assertEqual((self.base/'sync_state.json').exists(), True)
        self.assertNotEqual((self.base/'memos.json').read_bytes(), original)  # edited by test, never by sync

    def test_failure_does_not_ack(self):
        self.enable(); self.save_memos()
        with patch.object(MemoSync, '_request', side_effect=ConnectionError):
            with self.assertRaises(ConnectionError): MemoSync(self.base).sync_once()
        self.assertFalse((self.base/'sync_state.json').exists())

    def test_colors_and_hash(self):
        value = sync_payload(self.memo)
        self.assertEqual(value['color'], '#FFF0F2')
        self.assertEqual(fingerprint(value), fingerprint(dict(value)))

    def test_bad_url_rejected_before_write(self):
        from memocha_cloud import CloudConfigError
        with self.assertRaises(CloudConfigError):
            save_settings(self.base, enabled=True, server_url='http://example.com', token=self.secret)
        self.assertFalse((self.base/'sync_link.json').exists())

    def test_zero_notes_no_requests(self):
        self.enable(); (self.base/'memos.json').write_text('{"format_version":1,"memos":[]}', encoding='utf-8')
        with patch.object(MemoSync, '_request') as send:
            self.assertEqual(MemoSync(self.base).sync_once(), 0)
            send.assert_not_called()


    def trash_memo(self):
        (self.base/'trash.json').write_text(json.dumps({
            'format_version': 1,
            'items': [{'deleted_at': '2026-11-26 23:00:00', 'memo': self.memo}],
        }, ensure_ascii=False), encoding='utf-8')
        (self.base/'memos.json').write_text('{"format_version":1,"memos":[]}', encoding='utf-8')

    def test_existing_acked_note_moves_to_cloud_trash(self):
        self.enable(); self.save_memos()
        client = MemoSync(self.base)
        with patch.object(MemoSync, '_request', return_value=1):
            self.assertEqual(client.sync_once(), 1)
        self.trash_memo()
        with patch.object(MemoSync, '_request_delete', return_value=2) as deletion:
            self.assertEqual(client.sync_once(), 1)
            self.assertEqual(client.sync_once(), 0)
        deletion.assert_called_once_with(__import__('memocha_sync').load_settings(self.base), 'a'*32, 1, purge=False)
        state = json.loads((self.base/'sync_state.json').read_text())
        self.assertEqual(state['a'*32]['status'], 'trashed')

    def test_restored_note_is_explicitly_restored(self):
        self.enable(); self.save_memos()
        cli = MemoSync(self.base)
        with patch.object(MemoSync, '_request', return_value=1): cli.sync_once()
        self.trash_memo()
        with patch.object(MemoSync, '_request_delete', return_value=2): cli.sync_once()
        self.save_memos()
        (self.base/'trash.json').write_text('{"format_version":1,"items":[]}', encoding='utf-8')
        with patch.object(MemoSync, '_request', return_value=3) as put:
            self.assertEqual(cli.sync_once(), 1)
        self.assertEqual(put.call_args.kwargs, {'restore': True})
        self.assertEqual(json.loads((self.base/'sync_state.json').read_text())['a'*32]['status'], 'active')

    def test_permanent_delete_wipes_remote_and_prevents_reappearance(self):
        self.enable(); self.save_memos()
        cli = MemoSync(self.base)
        with patch.object(MemoSync, '_request', return_value=1): cli.sync_once()
        self.trash_memo()
        with patch.object(MemoSync, '_request_delete', return_value=2): cli.sync_once()
        (self.base/'trash.json').write_text('{"format_version":1,"items":[]}', encoding='utf-8')
        with patch.object(MemoSync, '_request_delete', return_value=3) as delete:
            self.assertEqual(cli.sync_once(), 1)
            self.assertEqual(cli.sync_once(), 0)
        self.assertTrue(delete.call_args.kwargs['purge'])
        self.assertEqual(json.loads((self.base/'sync_state.json').read_text())['a'*32]['status'], 'purged')
        self.save_memos()
        with patch.object(MemoSync, '_request') as put, self.assertRaises(ValueError):
            cli.sync_once()
        put.assert_not_called()

    def test_missing_trash_file_not_inferred_as_purge(self):
        self.enable(); self.save_memos()
        cli = MemoSync(self.base)
        with patch.object(MemoSync, '_request', return_value=1): cli.sync_once()
        (self.base/'memos.json').write_text('{"format_version":1,"memos":[]}', encoding='utf-8')
        with patch.object(MemoSync, '_request_delete') as delete:
            self.assertEqual(cli.sync_once(), 0)
        delete.assert_not_called()

    def test_unsynced_trash_memo_never_deletes_unknown_cloud_record(self):
        self.enable(); self.trash_memo()
        with patch.object(MemoSync, '_request_delete') as delete:
            self.assertEqual(MemoSync(self.base).sync_once(), 0)
        delete.assert_not_called()

    def test_overlap_between_active_and_trash_stops_without_requests(self):
        self.enable(); self.save_memos()
        (self.base/'trash.json').write_text(json.dumps({
            'format_version':1, 'items':[{'deleted_at':'now', 'memo':self.memo}]}, ensure_ascii=False), encoding='utf-8')
        with patch.object(MemoSync, '_request') as put, self.assertRaises(ValueError):
            MemoSync(self.base).sync_once()
        put.assert_not_called()

    def test_failed_delete_does_not_ack(self):
        self.enable(); self.save_memos()
        cli = MemoSync(self.base)
        with patch.object(MemoSync, '_request', return_value=1): cli.sync_once()
        self.trash_memo()
        with patch.object(MemoSync, '_request_delete', side_effect=ConnectionError):
            with self.assertRaises(ConnectionError): cli.sync_once()
        state=json.loads((self.base/'sync_state.json').read_text())
        self.assertEqual(state['a'*32]['status'], 'active')


if __name__ == '__main__': unittest.main()

class SyncWakeTests(unittest.TestCase):
    def test_request_generation_is_monotonic(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            sync = MemoSync(Path(tmp))
            first = sync.request_sync()
            second = sync.request_sync()
            self.assertEqual(second, first + 1)
            self.assertFalse(sync.cycle_finished(second))
            sync.stop()

    def test_request_is_processed_even_if_sync_disabled(self):
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            sync = MemoSync(Path(tmp), interval=60)
            sync.start()
            try:
                target = sync.request_sync()
                deadline = time.monotonic() + 2
                while not sync.cycle_finished(target) and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(sync.cycle_finished(target))
            finally:
                sync.stop()
