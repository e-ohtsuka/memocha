"""Regression: remote soft-delete/restore must never lose local unacknowledged changes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memocha import Memo, MemoStorage, MemoTrash
from memocha_bridge import write_json_atomic
from memocha_sync import (RemoteTrash, RemoteRestore, SyncConflict, fingerprint,
                          sync_payload, apply_remote_trash_to_storage,
                          apply_remote_restore_to_storage)


class MobileTrashSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.storage = MemoStorage(self.base / 'memos.json')
        self.trash = MemoTrash(self.base)
        self.memo = Memo.create('test', 'important', 0)
        self.storage.memos.append(self.memo)
        self.storage.save()
        self.fp = fingerprint(sync_payload(vars(self.memo)))
        write_json_atomic(self.base/'sync_state.json', {self.memo.id: {
            'revision': 1, 'status': 'active', 'fingerprint': self.fp}})
        self.remote = {'id': self.memo.id, 'title':'test', 'body':'important',
                       'color':'#FFF6D8', 'revision':2,
                       'deleted_at':'2026-11-27 01:00:00'}

    def delete(self):
        edit = RemoteTrash(self.memo.id, 1, self.fp, self.remote, object())
        apply_remote_trash_to_storage(self.storage, self.trash, self.base, edit)
        return edit

    def test_delete_persists_recoverable_copy_and_state(self):
        self.delete()
        self.assertIsNone(self.storage.find(self.memo.id))
        self.assertEqual(len(self.trash.load()), 1)
        self.assertEqual(json.loads((self.base/'sync_state.json').read_text())[self.memo.id]['status'], 'trashed')

    def test_pending_local_edit_is_protected(self):
        self.memo.body = 'UNSYNCED!'
        self.storage.save()
        with self.assertRaises(SyncConflict): self.delete()
        self.assertEqual(self.storage.find(self.memo.id).body, 'UNSYNCED!')
        self.assertEqual(self.trash.load(), [])

    def test_retry_after_local_save_before_ack(self):
        self.trash.add(self.memo)
        self.storage.memos.remove(self.memo)
        self.storage.save()
        self.delete()
        self.assertEqual(len(self.trash.load()),1)

    def test_restore_to_pc_preserves_geometry_and_ack(self):
        self.memo.x, self.memo.y = 222, 333
        self.storage.save()
        self.delete()
        remote = {**self.remote, 'revision':3, 'deleted_at':None}
        edit = RemoteRestore(self.memo.id, 2, self.fp, remote, object())
        apply_remote_restore_to_storage(self.storage, self.trash, self.base, edit)
        self.assertTrue(edit.restored)
        self.assertEqual((self.storage.find(self.memo.id).x,self.storage.find(self.memo.id).y), (222,333))
        self.assertEqual(self.trash.load(), [])
        self.assertEqual(json.loads((self.base/'sync_state.json').read_text())[self.memo.id]['status'], 'active')

    def test_restore_after_local_purge_is_rejected(self):
        self.delete()
        self.trash.clear()
        remote = {**self.remote,'revision':3,'deleted_at':None}
        with self.assertRaises(SyncConflict):
            apply_remote_restore_to_storage(self.storage,self.trash,self.base,
                RemoteRestore(self.memo.id,2,self.fp,remote,object()))
        self.assertIsNone(self.storage.find(self.memo.id))

    def test_delete_rejects_older_revision(self):
        self.remote['revision'] = 1
        with self.assertRaises(SyncConflict): self.delete()

    def test_trash_write_failure_preserves_live_note(self):
        with patch.object(self.trash, 'add', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.delete()
        self.assertIsNotNone(self.storage.find(self.memo.id))

    def test_restore_retry_after_file_restore(self):
        self.delete()
        # Simulate crash after local restored & trash removed, before state ACK.
        restored = Memo.from_dict(self.trash.load()[0]['memo'])
        self.storage.memos.append(restored)
        self.storage.save()
        self.trash.remove(self.memo.id)
        remote = {**self.remote,'revision':3,'deleted_at':None}
        apply_remote_restore_to_storage(self.storage,self.trash,self.base,
            RemoteRestore(self.memo.id,2,self.fp,remote,object()))
        self.assertEqual(len(self.storage.memos),1)


if __name__ == '__main__': unittest.main()
