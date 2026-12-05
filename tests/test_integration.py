"""MemoCha local bridge-to-desktop integration regression tests."""
from __future__ import annotations

import gc
import json
import os
import tempfile
import time
import unittest
from dataclasses import asdict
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
from memocha_bridge import ValidationError, write_json_atomic
from memocha_sync import MemoSync, RemoteEdit, STATE_FILE, fingerprint, sync_payload


FORECAST = ("日付\tマーク\t最高\t最低\t降水\t天気\n"
            "11/29(日)\t☁\t14°\t7°\t0%\t曇り\n"
            "11/30(月)\t☀\t3°\t-5°\t100%\t晴れ")


class UpsertStorageTests(unittest.TestCase):
    def test_font_mode_loads_legacy_memo_and_leaves_sync_payload_unchanged(self):
        saved = asdict(Memo.create(body=FORECAST))
        saved.pop("font_mode")
        self.assertEqual(Memo.from_dict(saved).font_mode, "auto")
        self.assertEqual(Memo.from_dict(dict(saved, font_mode="unknown")).font_mode, "auto")
        self.assertEqual(Memo.from_dict(dict(saved, font_mode="standard")).font_mode, "standard")
        self.assertEqual(Memo.from_dict(asdict(Memo.create())).font_mode, "auto")
        changed = asdict(Memo.from_dict(dict(saved, font_mode="monospace")))
        self.assertEqual(changed["font_mode"], "monospace")
        self.assertEqual(sync_payload(changed), sync_payload(saved))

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
        # GUI の参照循環をテストのメインスレッドで回収し、次の HTTP スレッドに持ち越さない。
        self.app = None
        gc.collect()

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

    def test_tabular_memo_copy_edit_resize_autosave_and_restart(self):
        body = FORECAST.replace("曇り", "曇りのち晴れ" * 4)
        payload = {"key": "forecast", "title": "週間天気予報", "body": body}
        self.send(payload)
        memo_id = bridge_memo_id("forecast")
        self.wait_for(lambda: memo_id in self.app.windows)
        win = self.app.windows[memo_id]
        win.geometry(f"270x330+{win.winfo_x()}+{win.winfo_y()}")
        self.wait_for(win.hscroll.winfo_ismapped)
        win.body.xview_moveto(1.0)
        self.app.update()
        self.assertGreater(win.body.xview()[0], 0)
        self.assertIsNotNone(win.body.bbox("2.end -1c"))
        win.geometry(f"1100x330+{win.winfo_x()}+{win.winfo_y()}")
        self.wait_for(lambda: not win.hscroll.winfo_ismapped())
        self.assertEqual(win.body.xview(), (0., 1.))

        win.body.tag_add("sel", "1.0", "end-1c")
        win.body.event_generate("<<Copy>>")
        self.assertEqual(win.clipboard_get().replace("\r\n", "\n"), body)
        win.body.delete("1.0", "end-1c")
        win.body.event_generate("<<Paste>>")
        self.app.update()
        self.assertEqual(win.body.get("1.0", "end-1c"), body)
        win.body.insert("end-1c", "\n12/01(火)\t🌤\t102°\t-12°\t10%\t晴れ時々曇り")
        self.assertTrue(self.app.set_note_font_mode(win.memo, "monospace"))
        expected = win.body.get("1.0", "end-1c")
        self.wait_for(lambda: MemoStorage(self.path / "memos.json").load()[-1].body == expected)

        self.app.close_app()
        self.app = MemoChaApp(MemoStorage(self.path / "memos.json"), bridge_port=0)
        self.wait_for(lambda: memo_id in self.app.windows)
        restored = self.app.windows[memo_id]
        self.assertEqual(restored.memo.font_mode, "monospace")
        self.assertEqual(restored.body.get("1.0", "end-1c"), expected)
        self.assertGreater(restored.body_display.table_width, 0)

    def test_remote_update_reapplies_tags_without_saving_again(self):
        payload = {"key": "cloud-forecast", "title": "週間天気予報", "body": "取得待ち"}
        self.send(payload)
        memo_id = bridge_memo_id("cloud-forecast")
        self.wait_for(lambda: memo_id in self.app.windows)
        # 初回起動のサンプル付箋が予約した保存を切り離してから、遠隔更新だけを測定する。
        # これを残したままテスト用クライアントを接続すると Tk の実行順で余分な呼び出しを観測する。
        self.app.flush_save()
        win = self.app.windows[memo_id]
        expected = fingerprint(sync_payload(vars(win.memo)))
        state_file = self.path / STATE_FILE
        write_json_atomic(state_file, {memo_id: {"revision": 1, "fingerprint": expected}})
        client = MemoSync(self.path)
        remote = dict(title=payload["title"], body=FORECAST, color="#303238", revision=2, deleted_at=None)
        edit = RemoteEdit(memo_id, 1, expected, remote, client)
        self.app._sync_client = client
        try:
            with patch.object(client, "request_sync") as sync, patch.object(self.app, "memo_changed") as changed:
                self.app._sync_inbox.put(edit)
                self.wait_for(edit.done.is_set)
                self.assertTrue(edit.accepted, edit.error)
                self.assertEqual(win.body.get("1.0", "end-1c"), FORECAST)
                self.assertGreater(win.body_display.table_width, 0)
                self.assertEqual(win.body.cget("bg"), "#303238")
                win._render_body()
                self.assertTrue(self.app.set_note_font_mode(win.memo, "monospace"))
                self.assertEqual(MemoStorage(self.path / "memos.json").load()[-1].font_mode, "monospace")
                self.app.update()
                self.assertFalse(win.body.edit_modified())
                changed.assert_not_called()
                sync.assert_not_called()
            self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))[memo_id]["revision"], 2)
        finally:
            self.app._sync_client = None

    def test_geometry_save_never_uploads_and_keeps_pending_text_sync(self):
        self.app.flush_save()
        win = next(iter(self.app.windows.values()))
        client = MemoSync(self.path)
        self.app._sync_client = client
        try:
            # Tk の after を通知順に実行し、待ち時間やデスクトップ負荷に依存させない。
            with patch.object(self.app, "after", return_value="synthetic-save") as after, \
                 patch.object(self.app, "after_cancel"), patch.object(client, "request_sync") as sync:
                win.geometry(f"+{win.winfo_x() + 20}+{win.winfo_y() + 20}")
                win.update_idletasks()
                win._remember_geometry()
                after.call_args.args[1]()
                sync.assert_not_called()
                self.assertEqual(MemoStorage(self.path / "memos.json").load()[0].x, win.memo.x)
                self.app.request_save()
                self.app.request_save(sync=False)
                after.call_args.args[1]()
                sync.assert_called_once()
        finally:
            self.app._sync_client = None


if __name__ == '__main__':
    unittest.main()
