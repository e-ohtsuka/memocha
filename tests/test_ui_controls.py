"""v0.3.1 の操作ボタンと付箋表示状態に関する回帰テスト。"""
import gc
import os
import tempfile
import unittest
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont
from unittest.mock import patch

from memocha import COLORS, FONT_NAME, MemoChaApp, MemoStorage, memo_colors


class _TkAppTestCase(unittest.TestCase):
    def close_app(self):
        if self.app is not None:
            self.app.close_app()
            self.app = None
            # 次のTkを起動する前に、破棄したTkの循環参照を生成元のスレッドで回収する。
            gc.collect()


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'),
                 'GUIテストにはディスプレイが必要です')
class UIControlTests(_TkAppTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = Path(self.temp.name)
        self.app = MemoChaApp(MemoStorage(self.data_dir / 'memos.json'), bridge_port=0)
        self.addCleanup(self.close_app)
        self.app.update()

    def select(self, memo):
        self.app.tree.selection_set(memo.id)
        self.app.tree.focus(memo.id)
        self.app._refresh_action_buttons()
        self.app.update()

    def test_custom_context_menu_and_color_palette(self):
        from types import SimpleNamespace
        from memocha_ui import NotePopupMenu
        memo = self.app.storage.memos[0]
        win = self.app.windows[memo.id]
        self.assertTrue(hasattr(win, 'pin_button'))
        self.assertFalse(hasattr(win, 'close_button'))
        self.assertFalse(hasattr(win, 'status'))
        win._show_context(SimpleNamespace(x_root=100, y_root=150))
        menu = win.context
        self.assertIsInstance(menu, NotePopupMenu)
        self.assertEqual([label for label, _icon, _callback in menu._actions],
                         ['管理画面を開く', '付箋を隠す', '---', 'ゴミ箱へ移動…'])
        self.assertFalse(menu._colors_open)
        menu._toggle_colors()
        self.assertTrue(menu._colors_open)
        self.assertEqual(len(menu.palette.winfo_children()), len(COLORS))
        menu._choose('ミント')
        self.assertEqual(memo.color, 'ミント')
        self.assertEqual(win.body.cget('bg'), COLORS['ミント'][0])
        self.assertEqual(win.seam.cget('bg'), COLORS['ミント'][1])
        win._toggle_pin()
        self.assertTrue(memo.pinned)
        self.assertFalse(hasattr(win, '_chips'))

    @patch("memocha.DEVELOPMENT", False)
    @patch("memocha.autostart_enabled", return_value=False)
    def test_modern_settings_have_custom_toggles_and_cloud_subpages(self, _autostart_enabled):
        from memocha_ui import ModernDialog, ToggleRow, ChoiceRow
        self.app.show_manager()
        self.app.open_settings()
        dialog = next(w for w in self.app.winfo_children() if isinstance(w,ModernDialog))
        self.assertEqual(dialog.title(), 'MemoCha | 設定')
        def descendants(node):
            for child in node.winfo_children():
                yield child
                yield from descendants(child)
        self.assertEqual(len([w for w in descendants(dialog) if isinstance(w,ChoiceRow)]), 3)
        self.assertEqual(len([w for w in descendants(dialog) if isinstance(w,ToggleRow)]), 1)
        self.app.open_sync_settings(dialog)
        self.app.update()
        # The parent is hidden while a subpage is open, so both cannot
        # compete for Windows Z-order and the active dialog stays reachable.
        self.assertEqual(dialog.state(), 'withdrawn')
        dialogs = [w for w in self.app.winfo_children() if isinstance(w, ModernDialog)]
        sync = next(w for w in dialogs if w.title() == 'MemoCha | データ同期')
        self.assertEqual(sync.state(), 'normal')
        self.assertEqual(sync._return_to, dialog)
        self.assertEqual(len([w for w in descendants(sync) if isinstance(w,ToggleRow)]), 2)
        sync.close()
        self.app.update()
        self.assertEqual(dialog.state(), 'normal')
        self.app.open_receiver_settings(dialog)
        self.app.update()
        self.assertEqual(dialog.state(), 'withdrawn')
        receiver = next(w for w in self.app.winfo_children() if isinstance(w, ModernDialog)
                        and w.title() == 'MemoCha | 外部メモ受信')
        self.assertEqual(receiver.state(), 'normal')
        self.assertEqual(len([w for w in descendants(receiver) if isinstance(w,ToggleRow)]), 1)
        receiver.close()
        self.app.update()
        self.assertEqual(dialog.state(), 'normal')
        dialog.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows font fallback required')
    def test_standard_body_font_and_monospace_fallback(self):
        memo = self.app.storage.memos[0]
        win = self.app.windows[memo.id]
        self.assertEqual(memo.font_mode, 'auto')
        font = tkfont.Font(root=win, font=win.body.cget('font'))
        self.assertEqual(font.actual('family'), FONT_NAME)
        self.assertEqual(font.actual('weight'), 'normal')

        memo.font_mode = 'monospace'
        with patch('memocha.tkfont.families', return_value=()):
            win._configure_body_font()
        font = tkfont.Font(root=win, font=win.body.cget('font'))
        self.assertEqual(font.actual('family'), tkfont.nametofont('TkFixedFont', root=win).actual('family'))
        self.assertEqual(font.actual('weight'), 'bold')
        self.assertEqual(font.measure('i'), font.measure('W'))

    def test_note_details_choices_save_and_restore_at_150_percent(self):
        from memocha_dpi import BASE_TK_SCALING
        from memocha_ui import ChoiceRow, ModernDialog

        original_app = self.app
        old_scale = original_app.tk.call("tk", "scaling")

        def restore_scale():
            if self.app is original_app:
                original_app.tk.call("tk", "scaling", old_scale)

        self.addCleanup(restore_scale)
        self.app.tk.call("tk", "scaling", BASE_TK_SCALING * 1.5)
        self.app.dpi_scale = 1.5
        self.app.show_manager()
        memo = self.app.storage.memos[0]
        self.select(memo)
        timestamp = memo.updated_at
        expected = {"auto": "自動選択（推奨）", "standard": "標準フォント", "monospace": "等幅フォント"}

        for previous, mode in (("auto", "standard"), ("standard", "monospace"), ("monospace", "auto")):
            self.app.details_button.invoke()
            self.app.update()
            dialog = next(w for w in self.app.winfo_children() if isinstance(w, ModernDialog))
            self.assertEqual(dialog.title(), "MemoCha | 付箋の詳細設定")
            rows = {row.value: row for section in dialog.body.winfo_children()
                    for row in section.winfo_children() if isinstance(row, ChoiceRow)}
            self.assertEqual({key: row.caption.cget("text") for key, row in rows.items()}, expected)
            self.assertEqual(rows[previous].mark.cget("text"), "✓")
            for row in rows.values():
                self.assertTrue(row.winfo_viewable())
                self.assertGreaterEqual(row.winfo_width(), row.caption.winfo_reqwidth())
            rows[mode].select()
            save = next(w for frame in dialog.body.winfo_children() for w in frame.winfo_children()
                        if isinstance(w, tk.Button) and w.cget("text") == "設定を保存")
            self.assertTrue(save.winfo_viewable())
            self.assertLessEqual(save.winfo_rooty() + save.winfo_height(),
                                 dialog.winfo_rooty() + dialog.winfo_height())
            save.invoke()
            self.assertFalse(dialog.winfo_exists())
            self.assertEqual(MemoStorage(self.data_dir / "memos.json").load()[0].font_mode, mode)
            self.assertEqual(memo.updated_at, timestamp)

        self.app.hide_memo(memo.id)
        self.select(memo)
        self.assertTrue(self.app.set_note_font_mode(memo, "monospace"))
        self.assertNotIn(memo.id, self.app.windows)
        restore_scale()
        self.close_app()
        self.app = MemoChaApp(MemoStorage(self.data_dir / "memos.json"), bridge_port=0)
        self.assertEqual(self.app.storage.find(memo.id).font_mode, "monospace")

    def test_auto_font_scopes_code_and_keeps_weather_and_tables(self):
        body = ("見出しと説明\n- 箇条書き\n\n~~~python\nvalues\t= [1, 2]\n~~~\n"
                "日付\tマーク\t最高\t最低\t降水\t天気\n11/29(日)\t☀\t9°\t2°\t0%\t晴れ\n\n"
                "項目\t件数\nA\t24\n\n~~~python\n未閉じのコード")
        self.app.add_memo("混在の検証", body)
        memo = self.app.storage.memos[-1]
        win = self.app.windows[memo.id]
        code_tag = "memocha_rich_code"
        self.assertEqual(memo.font_mode, "auto")
        self.assertEqual(tuple(map(str, win.body.tag_ranges(code_tag))), ("5.0", "6.0"))
        for line, column, role in ((8, 11, "high"), (11, 2, "number")):
            index = f"{line}.{column}"
            self.assertIn(f"memocha_rich_{role}", win.body.tag_names(index))
        self.assertFalse(win.body.tag_names("2.0"))
        self.assertFalse(win.body.tag_names("14.0"))
        self.assertFalse(any(tag.startswith("memocha_rich_layout") for tag in win.body.tag_names("5.0")))
        for mode in ("standard", "monospace", "auto"):
            self.assertTrue(self.app.set_note_font_mode(memo, mode))
            self.assertEqual(bool(win.body.tag_ranges(code_tag)), mode == "auto")
            self.assertTrue(win.body.tag_ranges("memocha_rich_high"))
            self.assertTrue(win.body.tag_ranges("memocha_rich_number"))
            self.assertEqual(win.body.get("1.0", "end-1c"), body)
        win.body.delete("6.0", "7.0")
        self.app.update()
        self.assertFalse(win.body.tag_ranges(code_tag))
        self.assertEqual(memo.font_mode, "auto")

    def test_destroying_notes_and_details_releases_variable_callbacks(self):
        from memocha_ui import ChoiceRow, ModernDialog

        memo = self.app.storage.memos[0]
        title = self.app.windows[memo.id].title_var
        self.assertTrue(title.trace_info())
        self.app.hide_memo(memo.id)
        self.assertFalse(title.trace_info())

        self.app.show_manager()
        self.select(memo)
        self.app.details_button.invoke()
        self.app.update()
        dialog = next(w for w in self.app.winfo_children() if isinstance(w, ModernDialog))
        choice = next(row.variable for section in dialog.body.winfo_children()
                      for row in section.winfo_children() if isinstance(row, ChoiceRow))
        self.assertEqual(len(choice.trace_info()), 3)
        dialog.close()
        self.assertFalse(choice.trace_info())

    def test_development_label_follows_note_colors(self):
        memo = self.app.storage.memos[0]
        win = self.app.windows[memo.id]
        label = win.development_label
        self.assertIsNotNone(label)
        self.assertEqual(label.cget('text'), '開発版')
        for color, fg in (('クリーム', '#333034'), ('チャコール', '#FFFFFF'),
                          ('#FFFFFF', '#000000'), ('#000000', '#FFFFFF')):
            with self.subTest(color=color):
                memo.color = color
                win.apply_bridge_update()
                self.assertEqual(str(label.cget('background')), memo_colors(color)[0])
                self.assertEqual(str(label.cget('foreground')), fg)

    @unittest.skipUnless(os.name == 'nt', 'Windows color key required')
    def test_transparent_key_switches_on_color_update(self):
        memo = self.app.storage.memos[0]
        win = self.app.windows[memo.id]
        self.assertTrue(win._transparency_enabled)
        for color, key in ((win.TRANSPARENT, win.ALTERNATE_TRANSPARENT),
                           (win.ALTERNATE_TRANSPARENT, win.TRANSPARENT)):
            memo.color = color
            win.apply_bridge_update()
            self.assertEqual(win.body.cget('bg'), color)
            self.assertEqual(str(win.attributes('-transparentcolor')), key)
            self.assertEqual(win.sheet.cget('bg'), key)

    def test_manager_is_opened_from_note(self):
        memo = self.app.storage.memos[0]
        win = self.app.windows[memo.id]
        self.app.withdraw()
        self.assertEqual(self.app.state(), 'withdrawn')
        win._open_manager()
        self.app.update()
        self.assertEqual(self.app.state(), 'normal')

    def test_hide_manager_when_tray_available_and_restore(self):
        self.app._tray_available = True
        self.app.hide_manager()
        self.assertEqual(self.app.state(), 'withdrawn')
        self.app.show_manager()
        self.assertEqual(self.app.state(), 'normal')

    def test_fallback_when_last_note_is_hidden_without_tray(self):
        self.app.withdraw()
        memo = self.app.storage.memos[0]
        with patch.object(self.app, '_tray_available', False):
            self.app.hide_memo(memo.id)
            self.app.update()
            self.assertEqual(self.app.state(), 'normal')

    def test_tray_command_queue_reaches_main_thread(self):
        self.app.withdraw()
        self.app._tray_commands.put('open')
        self.app._drain_tray_commands()
        self.assertEqual(self.app.state(), 'normal')
        starting = len(self.app.storage.memos)
        self.app._tray_commands.put('new')
        self.app._drain_tray_commands()
        self.assertEqual(len(self.app.storage.memos), starting + 1)

    def test_tray_ready_displays_icon_through_tk_queue(self):
        from types import SimpleNamespace

        # 実トレイの準備通知と同じキューから、Tk 側で表示が有効になることを確認する。
        marker = SimpleNamespace(visible=False)
        with patch.object(self.app, "_tray_icon", marker):
            self.app._tray_commands.put("tray_ready")
            self.app._drain_tray_commands()
        self.assertTrue(marker.visible)

    def test_global_toggle_and_partial_display(self):
        self.app.add_memo('2枚目', 'second')
        self.app.hide_memo(self.app.storage.memos[0].id)
        self.app.update()
        originals = {m.id: m.visible for m in self.app.storage.memos}
        self.assertFalse(self.app.all_restore_button.winfo_manager())
        self.app.hide_all()
        self.app.update()
        self.assertTrue(all(not m.visible for m in self.app.storage.memos))
        self.assertEqual(self.app.all_restore_button['text'], '元に戻す')
        self.assertEqual(self.app.all_restore_button.winfo_manager(), 'pack')
        self.assertFalse(self.app.all_show_button.winfo_manager())
        self.app.restore_visibility()
        self.app.update()
        self.assertEqual({m.id: m.visible for m in self.app.storage.memos}, originals)
        self.assertFalse(self.app.all_restore_button.winfo_manager())
        self.app.show_all()
        self.app.update()
        self.assertTrue(all(m.visible for m in self.app.storage.memos))
        self.app.restore_visibility()
        self.app.update()
        self.assertEqual({m.id: m.visible for m in self.app.storage.memos}, originals)

    def test_no_copy_or_duplicate_button_and_normal_paste_supported(self):
        self.assertFalse(hasattr(self.app, 'duplicate_button'))
        self.assertFalse(hasattr(self.app, 'duplicate_selected'))
        memo = self.app.storage.memos[0]
        win = self.app.windows[memo.id]
        self.assertTrue(win.body.winfo_exists())
        self.assertEqual(str(win.body['state']), 'normal')

    def test_memo_created_during_bulk_is_retained_after_undo(self):
        self.app.hide_all()
        self.app.add_memo('追加したメモ', '保存する内容')
        made = self.app.storage.memos[-1]
        self.app.restore_visibility()
        self.assertTrue(made.visible)
        self.assertEqual(made.body, '保存する内容')

    def test_individual_changes_survive_bulk_undo(self):
        self.app.add_memo('2枚目', 'second')
        original = self.app.storage.memos[0]
        second = self.app.storage.memos[1]
        self.app.hide_all()
        self.app.update()
        self.select(original)
        self.app.toggle_selected_visibility()
        self.app.add_memo('一括操作中に作成', 'new')
        third = self.app.storage.memos[2]
        self.app.restore_visibility()
        self.app.update()
        self.assertTrue(original.visible)
        self.assertTrue(second.visible)
        self.assertTrue(third.visible)

    def test_relaunch_normal_restores_prebulk_state(self):
        self.app.add_memo('2枚目', 'second')
        first, second = self.app.storage.memos
        self.app.hide_memo(second.id)
        self.app.hide_all()
        self.app.flush_save()
        self.assertTrue(self.app.visibility_settings.snapshot is not None)
        self.close_app()
        self.app = MemoChaApp(MemoStorage(self.data_dir / 'memos.json'), bridge_port=0)
        self.app.update()
        self.assertTrue(self.app.storage.find(first.id).visible)
        self.assertFalse(self.app.storage.find(second.id).visible)
        self.assertIsNone(self.app.visibility_settings.snapshot)

    def test_relaunch_last_keeps_undo_available(self):
        self.app.visibility_settings.set_startup_mode('last')
        self.app.hide_all()
        self.app.flush_save()
        self.close_app()
        self.app = MemoChaApp(MemoStorage(self.data_dir / 'memos.json'), bridge_port=0)
        self.app.update()
        self.assertIsNotNone(self.app.visibility_settings.snapshot)
        self.assertFalse(self.app.storage.memos[0].visible)
        self.app.restore_visibility()
        self.app.update()
        self.assertTrue(self.app.storage.memos[0].visible)

    def test_relaunch_all_shows_everything(self):
        self.app.visibility_settings.set_startup_mode('all')
        self.app.hide_all()
        self.app.flush_save()
        self.close_app()
        self.app = MemoChaApp(MemoStorage(self.data_dir / 'memos.json'), bridge_port=0)
        self.app.update()
        self.assertTrue(all(m.visible for m in self.app.storage.memos))
        self.assertIsNone(self.app.visibility_settings.snapshot)

    def test_individual_toggle_and_edit(self):
        memo = self.app.storage.memos[0]
        self.app.show_manager()
        self.select(memo)
        # 編集ボタンを押したときと同じように、管理画面にキーボードフォーカスを置く。
        self.app.tree.focus_force()
        self.app.update()
        self.assertEqual(self.app.visibility_button['text'], '隠す')
        self.assertEqual(self.app.edit_button['text'], '編集')
        self.app.toggle_selected_visibility()
        self.app.update()
        self.assertFalse(memo.visible)
        self.assertEqual(self.app.visibility_button['text'], '表示')
        self.assertNotIn(memo.id, self.app.windows)
        self.app.edit_button.invoke()
        self.app.update()
        self.assertTrue(memo.visible)
        self.assertEqual(self.app.visibility_button['text'], '隠す')
        self.assertIn(memo.id, self.app.windows)
        self.assertEqual(self.app.focus_get(), self.app.windows[memo.id].body)
        self.app.toggle_selected_visibility()
        self.app.update()
        self.assertFalse(memo.visible)
        self.app.toggle_selected_visibility()
        self.app.update()
        self.assertTrue(memo.visible)

    def test_all_hidden_persists(self):
        self.app.toggle_all_visibility()
        self.app.flush_save()
        stored = MemoStorage(self.data_dir / 'memos.json').load()
        self.assertTrue(all(not memo.visible for memo in stored))
        self.assertEqual(self.app.all_restore_button['text'], '元に戻す')

    def test_empty_list_disables_unavailable_actions(self):
        with patch('tkinter.messagebox.askyesno', return_value=True):
            self.select(self.app.storage.memos[0])
            self.app.delete_selected()
        self.app.update()
        self.assertFalse(self.app.storage.memos)
        self.assertEqual(str(self.app.all_show_button['state']), 'disabled')
        self.assertEqual(str(self.app.all_hide_button['state']), 'disabled')
        self.assertEqual(str(self.app.visibility_button['state']), 'disabled')
        self.assertEqual(str(self.app.edit_button['state']), 'disabled')
        self.assertEqual(str(self.app.delete_button['state']), 'disabled')


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'),
                 'GUIテストにはディスプレイが必要です')
class ClickThroughTests(_TkAppTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = MemoChaApp(MemoStorage(Path(self.temp.name) / 'memos.json'), bridge_port=0)
        self.addCleanup(self.close_app)
        self.app.update()

    def test_initially_interactive_and_toggle_all_windows(self):
        self.assertFalse(self.app.mouse_passthrough)
        self.app.add_memo('追加', 'テスト')
        with patch('memocha.MemoWindow.apply_mouse_passthrough') as apply:
            self.app.toggle_mouse_passthrough()
            self.assertTrue(self.app.mouse_passthrough)
            self.assertEqual(apply.call_count, 2)
            self.assertTrue(all(c.args == (True,) for c in apply.call_args_list))
            apply.reset_mock()
            self.app.toggle_mouse_passthrough()
            self.assertFalse(self.app.mouse_passthrough)
            self.assertEqual(apply.call_count, 2)
            self.assertTrue(all(c.args == (False,) for c in apply.call_args_list))

    def test_tray_command_and_new_note_inherits_mode(self):
        with patch('memocha.MemoWindow.apply_mouse_passthrough') as apply:
            self.app._tray_commands.put('toggle_passthrough')
            self.app._drain_tray_commands()
            self.assertTrue(self.app.mouse_passthrough)
            apply.reset_mock()
            self.app.add_memo('新規', 'テスト')
            self.assertGreaterEqual(apply.call_count, 1)
            self.assertTrue(all(c.args == (True,) for c in apply.call_args_list))

    def test_failure_rolls_back_and_keeps_interactive(self):
        self.app.add_memo('もう一枚', 'テスト')
        counter = {'n': 0}
        def sometimes_fail(win, enabled):
            if enabled:
                counter['n'] += 1
                if counter['n'] == 2:
                    raise OSError('mock error')
        with patch('memocha.MemoWindow.apply_mouse_passthrough', autospec=True, side_effect=sometimes_fail), \
             patch('memocha.messagebox.showerror') as showerror:
            self.app.toggle_mouse_passthrough()
            self.assertFalse(self.app.mouse_passthrough)
            showerror.assert_called_once()

    def test_relaunch_defaults_to_normal_mouse_input(self):
        with patch('memocha.MemoWindow.apply_mouse_passthrough'):
            self.app.toggle_mouse_passthrough()
            self.assertTrue(self.app.mouse_passthrough)
        self.close_app()
        self.app = MemoChaApp(MemoStorage(Path(self.temp.name) / 'memos.json'), bridge_port=0)
        self.app.update()
        self.assertFalse(self.app.mouse_passthrough)

    def test_non_windows_native_helper_rejects_unsupported_os(self):
        from memocha import set_windows_mouse_passthrough
        with patch('memocha.sys.platform', 'linux'):
            with self.assertRaises(RuntimeError):
                set_windows_mouse_passthrough(None, True)
