"""MemoCha local bridge-to-desktop integration regression tests."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from memocha import (
    COLORS,
    Memo,
    MemoStorage,
    MemoChaApp,
    MemoWindow,
    apply_bridge_upsert,
    bridge_memo_id,
    memo_colors,
)
from memocha_bridge import ValidationError


class UpsertStorageTests(unittest.TestCase):
    def test_same_key_updates_instead_of_creating_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoStorage(Path(tmp) / 'memos.json')
            ordinary = Memo.create('既存メモ', '既存本文')
            store.memos.append(ordinary)
            store.save()
            command = {'key': 'python-study', 'title': 'Python学習メモ',
                       'body': 'setを使う', 'color': '#ffddbb'}
            memo, created = apply_bridge_upsert(store, command)
            self.assertTrue(created)
            self.assertEqual(memo.color, '#FFDDBB')
            self.assertEqual(len(store.memos), 2)
            fixed_id = memo.id
            self.assertEqual(fixed_id, bridge_memo_id('python-study'))
            created_at = memo.created_at
            memo.x = 444
            memo.y = 345
            memo.pinned = True
            memo.visible = False
            newer = {'key': 'python-study', 'title': '最新のPythonメモ',
                     'body': '辞書のinはキーを判定します'}
            updated, created = apply_bridge_upsert(store, {**newer, 'color': '#D1E8FF'})
            self.assertFalse(created)
            self.assertIs(updated, memo)
            self.assertEqual(updated.color, '#D1E8FF')
            updated, created = apply_bridge_upsert(store, newer)
            self.assertFalse(created)
            self.assertIs(updated, memo)
            self.assertEqual(memo.color, '#D1E8FF')
            self.assertEqual((memo.x, memo.y, memo.visible, memo.pinned), (444, 345, False, True))
            self.assertEqual(memo.created_at, created_at)
            restored = MemoStorage(store.file_path).load()
            self.assertEqual(restored[1].id, fixed_id)
            self.assertEqual(restored[1].color, '#D1E8FF')
            self.assertEqual(restored[0].color, 'クリーム')
            saved = json.loads(store.file_path.read_text(encoding='utf-8'))
            self.assertEqual(saved['format_version'], 1)
            self.assertEqual(set(saved['memos'][1]), set(memo.__dataclass_fields__))
            self.assertEqual(saved['memos'][0]['body'], '既存本文')

    def test_separate_keys_can_have_same_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoStorage(Path(tmp) / 'memos.json')
            for key in ('first', 'second'):
                apply_bridge_upsert(store, {'key': key, 'title': '同名', 'body': '確認'})
            self.assertEqual(len(store.memos), 2)
            self.assertNotEqual(store.memos[0].id, store.memos[1].id)
            self.assertTrue(all(memo.color == 'クリーム' for memo in store.memos))

    def test_save_failure_rolls_back_in_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoStorage(Path(tmp) / 'memos.json')
            apply_bridge_upsert(store, {'key': 'same', 'title': '前', 'body': '元の本文'})
            with patch.object(store, 'save', side_effect=OSError('disk unavailable')):
                with self.assertRaises(OSError):
                    apply_bridge_upsert(store, {'key': 'same', 'title': '後', 'body': '変更'})
            self.assertEqual(store.memos[0].body, '元の本文')
            self.assertEqual(store.memos[0].title, '前')

    def test_invalid_colors_leave_existing_note_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoStorage(Path(tmp) / 'memos.json')
            command = {'key': 'same', 'title': '前', 'body': '本文'}
            memo, _ = apply_bridge_upsert(store, {**command, 'color': '#123456'})
            for color in ('blue', '#123', '#GGGGGG', '#12345678', None):
                with self.subTest(color=color), self.assertRaises(ValidationError):
                    apply_bridge_upsert(store, {**command, 'color': color, 'title': '後'})
            self.assertEqual((memo.title, memo.color), ('前', '#123456'))

    def test_fixed_and_custom_colors(self):
        for name, (bg, accent) in COLORS.items():
            self.assertEqual(memo_colors(name)[:2], (bg, accent))
        self.assertEqual(memo_colors('クリーム')[2], None)
        self.assertEqual(memo_colors('抹茶'), ('#A9B875', '#82944F', None))
        self.assertEqual(memo_colors('深緑')[2], '#FFFFFF')
        self.assertEqual(memo_colors('#123456'), ('#123456', '#657B91', '#FFFFFF'))
        bg, _, fg = memo_colors('#FFDDBB')
        self.assertEqual((bg, fg), ('#FFDDBB', '#000000'))
        self.assertEqual(memo_colors('#D1E8FF')[0], '#D1E8FF')

    def test_transparent_key_avoids_custom_color_collision(self):
        window = object.__new__(MemoWindow)
        for color in (MemoWindow.TRANSPARENT, MemoWindow.ALTERNATE_TRANSPARENT, '#123456'):
            bg, accent, fg = memo_colors(color)
            self.assertNotIn(window._transparent_key(bg), (bg, accent, fg))


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'), 'Tk needs a display')
class LiveDesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.app = MemoChaApp(MemoStorage(self.path / 'memos.json'), bridge_port=0)
        self.addCleanup(self.safe_destroy)
        self.app.update()
        self.url = f'http://127.0.0.1:{self.app._bridge_server.server_port}/v1/notes/upsert'
        self.token = (self.path / 'bridge_token.txt').read_text(encoding='utf-8').strip()

    def safe_destroy(self):
        if self.app.winfo_exists():
            self.app.close_app()

    def send(self, command):
        req = Request(self.url, data=json.dumps(command, ensure_ascii=False).encode('utf-8'),
                      headers={'Content-Type': 'application/json; charset=utf-8',
                               'Authorization': f'Bearer {self.token}'}, method='POST')
        with urlopen(req, timeout=3) as res:
            self.assertEqual(res.status, 202)
            return json.load(res)

    def wait_for(self, predicate, timeout=5):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            self.app.update()
            if predicate():
                return
            time.sleep(0.03)
        self.fail('Timeout waiting for desktop memo update')

    def test_receive_create_update_show_and_persist(self):
        starting = len(self.app.storage.memos)
        payload = {'key': 'python-demo', 'title': 'Python学習メモ',
                   'body': 'setによる重複削除', 'color': '#FFDDBB'}
        self.send(payload)
        memo_id = bridge_memo_id('python-demo')
        self.wait_for(lambda: self.app.storage.find(memo_id) is not None)
        memo = self.app.storage.find(memo_id)
        self.assertEqual(len(self.app.storage.memos), starting + 1)
        self.assertIn(memo_id, self.app.windows)
        win = self.app.windows[memo_id]
        self.assertTrue(win.overrideredirect())
        self.assertEqual(win.body.get('1.0', 'end-1c'), 'setによる重複削除')
        self.assertEqual(win.body.cget('bg'), '#FFDDBB')
        self.send({**payload, 'color': '#D1E8FF'})
        self.wait_for(lambda: win.body.cget('bg') == '#D1E8FF')
        self.send({**payload, 'body': '辞書のinはキー判定', 'title': '更新後のメモ', 'color': '#123456'})
        self.wait_for(lambda: win.body.get('1.0', 'end-1c') == '辞書のinはキー判定')
        self.assertEqual(win.title_var.get(), '更新後のメモ')
        self.assertEqual((win.body.cget('bg'), win.body.cget('fg')), ('#123456', '#FFFFFF'))
        self.assertEqual(win.title_entry.cget('insertbackground'), '#FFFFFF')
        self.assertEqual(win.grip.cget('fg'), '#FFFFFF')
        self.assertEqual(win.seam.cget('bg'), memo_colors('#123456')[1])
        self.assertEqual(len(self.app.storage.memos), starting + 1)
        reloaded = MemoStorage(self.path / 'memos.json').load()
        restored = next(m for m in reloaded if m.id == memo_id)
        self.assertEqual((restored.body, restored.color), ('辞書のinはキー判定', '#123456'))
        self.assertFalse(list(self.app.bridge_inbox.pending.glob('*.json')))
        self.assertEqual(len(list(self.app.bridge_inbox.completed.glob('*.json'))), 3)

    def test_hidden_memo(self):
        self.assertTrue(self.app.winfo_exists())
        self.send({'key': 'hidden-note', 'title': '一時的なメモ', 'body': '最初'})
        mid = bridge_memo_id('hidden-note')
        self.wait_for(lambda: mid in self.app.windows)
        self.app.hide_memo(mid)
        self.assertFalse(self.app.storage.find(mid).visible)
        self.send({'key': 'hidden-note', 'title': '更新', 'body': '隠したまま更新'})
        self.wait_for(lambda: self.app.storage.find(mid).body == '隠したまま更新')
        self.assertFalse(self.app.storage.find(mid).visible)
        self.assertNotIn(mid, self.app.windows)


if __name__ == '__main__':
    unittest.main()
