"""v0.7.10 pin-state and legacy synchronization compatibility tests."""
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from memocha import Memo, MemoStorage
from memocha_sync import sync_payload, fingerprint, acknowledged_payload_matches


class PinStorageTests(unittest.TestCase):
    def test_old_pinned_true_becomes_on(self):
        data = asdict(Memo.create())
        data.pop('pin_level')
        data['pinned'] = True
        memo = Memo.from_dict(data)
        self.assertEqual(memo.pin_level, 1)
        self.assertTrue(memo.pinned)

    def test_pin_levels_survive_json_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            store = MemoStorage(Path(d) / 'memos.json')
            for level in (0, 1, 2):
                memo = Memo.create()
                memo.pin_level = level
                memo.pinned = level > 0
                store.memos.append(memo)
            store.save()
            loaded = MemoStorage(store.file_path).load()
            self.assertEqual([m.pin_level for m in loaded], [0, 1, 2])
            self.assertEqual([m.pinned for m in loaded], [False, True, True])

    def test_unknown_pin_rejected(self):
        data = asdict(Memo.create())
        data['pin_level'] = 5
        with self.assertRaises(ValueError):
            Memo.from_dict(data)

    def test_legacy_fingerprint_matches_original_but_not_edited_text(self):
        memo = asdict(Memo.create('旧データ', 'テスト'))
        payload = sync_payload(memo)
        old = {k: payload[k] for k in ('title', 'body', 'color')}
        old_sig = fingerprint(old)
        self.assertTrue(acknowledged_payload_matches(memo, old_sig))
        memo['body'] = '変更後'
        self.assertFalse(acknowledged_payload_matches(memo, old_sig))

    def test_pin_change_affects_sync_fingerprint(self):
        memo = asdict(Memo.create())
        original = fingerprint(sync_payload(memo))
        memo['pin_level'] = 2
        self.assertNotEqual(original, fingerprint(sync_payload(memo)))


if __name__ == '__main__':
    unittest.main()
