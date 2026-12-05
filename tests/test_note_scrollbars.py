"""付箋のスクロール範囲・配置・配色をTkの描画結果で検証する。"""

import os
import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest.mock import Mock

from memocha import Memo, MemoWindow
from memocha_dpi import BASE_TK_SCALING, display_scale
from memocha_rich_text import _luminance


@unittest.skipIf(os.name != "nt" and not os.environ.get("DISPLAY"), "Tk needs a display")
class NoteScrollbarTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        original_scale = self.root.tk.call("tk", "scaling")
        self.addCleanup(self.root.tk.call, "tk", "scaling", original_scale)
        self.root.dpi_scale = display_scale(self.root)
        self.root.mouse_passthrough = False
        self.root.memo_changed = Mock()
        self.root.request_save = Mock()
        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")

    def open_note(self):
        self.window = MemoWindow(self.root, Memo.create(body="短い文章"))
        self.root.update()

    def set_body(self, contents):
        self.window.body.delete("1.0", "end")
        self.window.body.insert("1.0", contents)
        self.root.update()

    def wait_for_bars(self, vertical, horizontal):
        # Tkは本文の行高を遅延計算し、完了後に縦のスクロール範囲を通知する。
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            self.root.update()
            shown = (bool(self.window.scroll.winfo_ismapped()), bool(self.window.hscroll.winfo_ismapped()))
            if shown == (vertical, horizontal):
                return
            time.sleep(0.01)
        self.assertEqual(shown, (vertical, horizontal))

    def test_scrollbars_follow_overflow_without_reflowing_the_viewport(self):
        for scale in (1, 1.25, 1.5, 1.75, 2):
            with self.subTest(scale=scale):
                self.root.tk.call("tk", "scaling", BASE_TK_SCALING * scale)
                self.root.dpi_scale = display_scale(self.root)
                self.open_note()
                try:
                    self.check_scrollbar_layout()
                finally:
                    self.window.capture()
                    self.window.destroy()

    def check_scrollbar_layout(self):
        window = self.window
        body = window.body
        original_size = body.winfo_width(), body.winfo_height()
        self.wait_for_bars(False, False)

        prose = "A sentence in the note. " * 60
        self.set_body(prose)
        self.assertGreater(body.count("1.0", "2.0", "displaylines")[0], 1)
        self.wait_for_bars(True, False)
        self.assertEqual((body.winfo_width(), body.winfo_height()), original_size)

        table = "項目\t内容\n対象\t" + "ABCDEFGHIJKLMN" * 4 + "右端"
        self.set_body(table)
        self.wait_for_bars(False, True)
        self.assertEqual((body.winfo_width(), body.winfo_height()), original_size)
        body.xview_moveto(1)
        self.root.update()
        self.assertGreater(body.xview()[0], 0)
        self.assertIsNotNone(body.bbox("2.end - 1c"))

        self.set_body(table + "\n" + "縦方向を確認\n" * 40)
        self.wait_for_bars(True, True)
        self.assertEqual((body.winfo_width(), body.winfo_height()), original_size)
        self.assertEqual(window.scroll.winfo_x(), body.winfo_x() + body.winfo_width())
        self.assertEqual(window.hscroll.winfo_y(), body.winfo_y() + body.winfo_height())

        window.geometry(f"{original_size[0] * 3}x{window.winfo_height()}")
        self.wait_for_bars(True, False)
        self.assertEqual(body.xview(), (0.0, 1.0))

        self.set_body("短い文章")
        self.wait_for_bars(False, False)

    def test_thumb_and_trough_have_contrast_on_light_and_dark_notes(self):
        self.open_note()
        palettes = []
        for color in ("クリーム", "チャコール", "#FFFFFF", "#000000"):
            self.window.memo.color = color
            self.window._paint_color_widgets()
            palette = []
            for scrollbar in (self.window.scroll, self.window.hscroll):
                style_name = scrollbar.cget("style")
                track = self.style.lookup(style_name, "troughcolor")
                thumb = self.style.lookup(style_name, "background")
                light, dark = sorted(
                    (_luminance(self.root.winfo_rgb(color)) for color in (track, thumb)),
                    reverse=True,
                )
                self.assertGreaterEqual((light + 0.05) / (dark + 0.05), 3)
                palette.append((track, thumb))
            palettes.append(palette)
        self.assertEqual(palettes[0], palettes[2])
        self.assertEqual(palettes[1], palettes[3])
        self.assertNotEqual(palettes[0], palettes[1])
