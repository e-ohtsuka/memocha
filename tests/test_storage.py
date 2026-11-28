import json
import tempfile
import unittest
from pathlib import Path

from memocha import Memo, MemoStorage


class StorageTests(unittest.TestCase):
    def test_japanese_roundtrip_and_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "memos.json"
            store = MemoStorage(path)
            memo = Memo.create(title="作業状況", body="日本語のメモ\n次の作業", index=2)
            store.memos.append(memo)
            store.save()
            self.assertTrue(path.is_file())
            self.assertIn("作業状況", path.read_text(encoding="utf-8"))
            self.assertEqual(MemoStorage(path).load()[0].body, "日本語のメモ\n次の作業")
            store.memos[0].body = "変更済み"
            store.save()
            self.assertEqual(MemoStorage(path).load()[0].body, "変更済み")
            self.assertIn("日本語のメモ", path.with_suffix(".json.bak").read_text(encoding="utf-8"))

    def test_invalid_data_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "memos.json"
            path.write_text("not JSON", encoding="utf-8")
            store = MemoStorage(path)
            with self.assertRaises(ValueError):
                store.load()
            self.assertEqual(path.read_text(encoding="utf-8"), "not JSON")

    def test_unknown_color_uses_default(self):
        memo = Memo.create()
        from dataclasses import asdict
        info = asdict(memo)
        info["color"] = "不明な色"
        self.assertEqual(Memo.from_dict(info).color, "クリーム")


if __name__ == "__main__":
    unittest.main()
