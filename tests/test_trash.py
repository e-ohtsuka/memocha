"""Soft deletion, recovery and coordinate preservation regressions."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from memocha import Memo, MemoChaApp, MemoStorage, MemoTrash


class TrashStorageTests(unittest.TestCase):
    def test_durable_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            trash = MemoTrash(Path(d))
            memo = Memo.create('大切なメモ', '本文')
            memo.x, memo.y = 312, 244
            trash.add(memo)
            second = MemoTrash(Path(d)).load()
            self.assertEqual(second[0]['memo']['x'], 312)
            self.assertEqual(second[0]['memo']['body'], '本文')
            trash.remove(memo.id)
            self.assertEqual(trash.load(), [])

    def test_clear_all_is_atomic_and_persists(self):
        with tempfile.TemporaryDirectory() as d:
            trash = MemoTrash(Path(d))
            trash.add(Memo.create('1', 'one'))
            trash.add(Memo.create('2', 'two'))
            self.assertEqual(trash.clear(), 2)
            self.assertEqual(MemoTrash(Path(d)).load(), [])
            self.assertEqual(trash.clear(), 0)

    def test_clear_failure_preserves_all_entries(self):
        with tempfile.TemporaryDirectory() as d:
            trash = MemoTrash(Path(d))
            trash.add(Memo.create('1', 'one'))
            with patch.object(trash, 'save', side_effect=OSError('disk error')):
                with self.assertRaises(OSError):
                    trash.clear()
            self.assertEqual(len(trash.load()), 1)

    def test_invalid_data_is_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            trash = MemoTrash(Path(d))
            trash.path.write_text('invalid', encoding='utf-8')
            with self.assertRaises(ValueError):
                trash.add(Memo.create())
            self.assertEqual(trash.path.read_text(encoding='utf-8'), 'invalid')


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'), 'GUI required')
class TrashUITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = MemoChaApp(MemoStorage(Path(self.temp.name) / 'memos.json'), bridge_port=0)
        self.addCleanup(self.close)
        self.app.update()

    def close(self):
        if self.app.winfo_exists():
            self.app.close_app()

    def test_menu_and_soft_delete_keep_other_windows_positions(self):
        self.app.add_memo('残す', 'important')
        first, survivor = self.app.storage.memos
        before = (survivor.x, survivor.y, survivor.width, survivor.height)
        other_window = self.app.windows[survivor.id]
        from types import SimpleNamespace
        note = self.app.windows[first.id]
        note._show_context(SimpleNamespace(x_root=90, y_root=90))
        self.assertIn('ゴミ箱へ移動…', [a[0] for a in note.context._actions])
        note.context.close()
        self.app.delete_memo(first.id)
        self.app.update()
        self.assertIsNone(self.app.storage.find(first.id))
        self.assertIs(self.app.windows[survivor.id], other_window)
        self.assertEqual((survivor.x, survivor.y, survivor.width, survivor.height), before)
        trash = MemoTrash(Path(self.temp.name)).load()
        self.assertEqual(trash[0]['memo']['id'], first.id)

    def test_soft_delete_requires_no_confirmation(self):
        memo = self.app.storage.memos[0]
        with patch('tkinter.messagebox.askyesno', side_effect=AssertionError('Soft delete must not prompt')):
            self.app.delete_memo(memo.id)
        self.assertIsNone(self.app.storage.find(memo.id))
        self.assertEqual(self.app.trash.load()[0]['memo']['id'], memo.id)

    def test_restore_original_geometry(self):
        original = self.app.storage.memos[0]
        original_id = original.id
        original_coords = (original.x, original.y, original.width, original.height)
        self.app.delete_memo(original.id)
        self.app.open_trash()
        dialog = next(w for w in self.app.winfo_children() if w.winfo_class() == 'Toplevel' and 'ゴミ箱' in w.title())
        tree = next(w for w in dialog.winfo_children()[0].winfo_children() if w.winfo_class() == 'Treeview')
        tree.selection_set(original_id)
        self.app.update()
        controls = next(w for w in dialog.winfo_children()[0].winfo_children() if w.winfo_class() == 'TFrame')
        restore_button = next(w for w in controls.winfo_children() if w.cget('text') == '選択したメモを復元')
        restore_button.invoke()
        restored = self.app.storage.find(original_id)
        self.assertIsNotNone(restored)
        self.assertEqual((restored.x, restored.y, restored.width, restored.height), original_coords)
        self.assertEqual(self.app.trash.load(), [])
        dialog.destroy()
        self.app.update()

    def test_trash_window_single_instance_and_restore_guidance(self):
        memo = self.app.storage.memos[0]
        self.app.delete_memo(memo.id)
        self.app.open_trash()
        dialog = self.app._trash_dialog
        self.assertIsNotNone(dialog)
        self.app.open_trash()
        self.app.open_trash()
        self.assertIs(self.app._trash_dialog, dialog)
        dialogs = [w for w in self.app.winfo_children() if w.winfo_class() == 'Toplevel' and 'ゴミ箱' in w.title()]
        self.assertEqual(len(dialogs), 1)
        panel = dialog.winfo_children()[0]
        tree = next(w for w in panel.winfo_children() if w.winfo_class() == 'Treeview')
        controls = next(w for w in panel.winfo_children() if w.winfo_class() == 'TFrame')
        restore_button = next(w for w in controls.winfo_children() if w.cget('text') == '選択したメモを復元')
        self.assertEqual(str(restore_button.cget('state')), 'disabled')
        tree.selection_set(memo.id)
        self.app.update()
        self.assertEqual(str(restore_button.cget('state')), 'normal')
        restore_button.invoke()
        self.assertIsNotNone(self.app.storage.find(memo.id))
        self.assertEqual(str(restore_button.cget('state')), 'disabled')
        dialog.destroy()
        self.app.update()
        self.assertIsNone(self.app._trash_dialog)

    def test_open_trash_updates_immediately_after_soft_delete(self):
        self.app.open_trash()
        dialog = self.app._trash_dialog
        panel = dialog.winfo_children()[0]
        tree = next(w for w in panel.winfo_children() if w.winfo_class() == 'Treeview')
        controls = next(w for w in panel.winfo_children() if w.winfo_class() == 'TFrame')
        purge_all = next(w for w in controls.winfo_children() if w.cget('text') == 'すべて完全削除…')
        self.assertEqual(len(tree.get_children()), 0)
        self.assertEqual(str(purge_all.cget('state')), 'disabled')
        memo = self.app.storage.memos[0]
        self.app.delete_memo(memo.id)
        self.assertIs(self.app._trash_dialog, dialog)
        self.assertEqual(len(tree.get_children()), 1)
        self.assertTrue(tree.exists(memo.id))
        self.assertEqual(str(purge_all.cget('state')), 'normal')

    def test_failed_delete_does_not_refresh_open_trash(self):
        self.app.open_trash()
        dialog = self.app._trash_dialog
        tree = next(w for w in dialog.winfo_children()[0].winfo_children() if w.winfo_class() == 'Treeview')
        memo = self.app.storage.memos[0]
        with patch.object(self.app.trash, 'add', side_effect=OSError('disk error')), \
             patch('tkinter.messagebox.showerror'):
            self.app.delete_memo(memo.id)
        self.assertEqual(len(tree.get_children()), 0)
        self.assertIsNotNone(self.app.storage.find(memo.id))

    def test_trash_actions_always_above_list_even_when_resized(self):
        self.app.show_manager()
        self.app.open_trash()
        dialog = self.app._trash_dialog
        panel = dialog.winfo_children()[0]
        tree = next(w for w in panel.winfo_children() if w.winfo_class() == 'Treeview')
        controls = next(w for w in panel.winfo_children() if w.winfo_class() == 'TFrame')
        restore_button = next(w for w in controls.winfo_children() if w.cget('text') == '選択したメモを復元')
        for size in ('700x480', '540x290'):
            dialog.geometry(size)
            self.app.update()
            self.assertTrue(dialog.winfo_viewable())
            self.assertEqual(controls.winfo_manager(), 'pack')
            self.assertLess(restore_button.winfo_rooty(), tree.winfo_rooty())
            self.assertGreater(restore_button.winfo_height(), 0)
        dialog.destroy()
        self.app.update()

    def test_purge_all_confirm_and_disable_when_empty(self):
        first = self.app.storage.memos[0]
        self.app.delete_memo(first.id)
        second = Memo.create('another', 'body')
        self.app.trash.add(second)
        self.app.open_trash()
        dialog = self.app._trash_dialog
        panel = dialog.winfo_children()[0]
        controls = next(w for w in panel.winfo_children() if w.winfo_class() == 'TFrame')
        purge_all = next(w for w in controls.winfo_children() if w.cget('text') == 'すべて完全削除…')
        self.assertEqual(str(purge_all.cget('state')), 'normal')
        with patch('tkinter.messagebox.askyesno', return_value=False) as ask:
            purge_all.invoke()
        self.assertIn('2件', ask.call_args.args[1])
        self.assertEqual(len(self.app.trash.load()), 2)
        with patch('tkinter.messagebox.askyesno', return_value=True):
            purge_all.invoke()
        self.assertEqual(self.app.trash.load(), [])
        self.assertEqual(str(purge_all.cget('state')), 'disabled')
        self.assertEqual(self.app.trash.clear(), 0)
        dialog.destroy()
        self.app.update()

    def test_purge_all_storage_error_preserves_items(self):
        memo = self.app.storage.memos[0]
        self.app.delete_memo(memo.id)
        self.app.open_trash()
        dialog = self.app._trash_dialog
        panel = dialog.winfo_children()[0]
        controls = next(w for w in panel.winfo_children() if w.winfo_class() == 'TFrame')
        button = next(w for w in controls.winfo_children() if w.cget('text') == 'すべて完全削除…')
        with patch('tkinter.messagebox.askyesno', return_value=True), \
             patch.object(self.app.trash, 'save', side_effect=OSError('disk error')), \
             patch('tkinter.messagebox.showerror') as showerror:
            button.invoke()
        showerror.assert_called_once()
        self.assertEqual(len(self.app.trash.load()), 1)
        dialog.destroy()
        self.app.update()

    def test_trash_save_failure_does_not_delete_note(self):
        memo = self.app.storage.memos[0]
        with patch.object(self.app.trash, 'add', side_effect=OSError('disk error')), \
             patch('tkinter.messagebox.showerror'):
            self.app.delete_memo(memo.id)
        self.assertIsNotNone(self.app.storage.find(memo.id))


if __name__ == '__main__':
    unittest.main()
