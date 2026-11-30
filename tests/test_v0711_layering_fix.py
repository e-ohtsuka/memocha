"""Regression checks for pin legibility, font choices, and modal ownership."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memocha_ui import FONT, ModernDialog, pin_photo
from memocha import MemoChaApp, MemoStorage


class PinVisualTests(unittest.TestCase):
    def test_no_white_highlight_inside_colored_pins(self):
        from PIL import Image
        output=[]
        with patch('PIL.ImageTk.PhotoImage', side_effect=lambda im, master=None: output.append(im) or im):
            for state in (1, 2):
                pin_photo(None, state, size=72)
        self.assertEqual(len(output), 2)
        for img in output:
            solid_whites = sum(1 for r,g,b,a in img.convert('RGBA').getdata()
                               if a > 100 and min(r,g,b) > 225)
            self.assertEqual(solid_whites, 0)

    def test_panel_font_consistent_with_desktop_controls(self):
        self.assertEqual(FONT, 'Meiryo UI')


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'), 'display needed')
class LayeringTests(unittest.TestCase):
    def test_dialog_is_window_managed_owned_and_grabbed(self):
        with tempfile.TemporaryDirectory() as td:
            app=MemoChaApp(MemoStorage(Path(td)/'memos.json'),bridge_port=0)
            try:
                app.update()
                app.show_manager()
                app.open_settings()
                app.update()
                dialog=next(w for w in app.winfo_children() if isinstance(w,ModernDialog))
                self.assertFalse(dialog.overrideredirect())
                self.assertEqual(str(dialog.transient()), str(app))
                self.assertIs(app.grab_current(), dialog)
                if app.tk.call('tk','windowingsystem') == 'x11':
                    self.assertTrue(int(app.tk.call('wm','stackorder',str(dialog),'isabove',str(app))))
                dialog.close()
                app.update()
                self.assertIsNone(app.grab_current())
            finally:
                if app.winfo_exists():app.close_app()

    @patch("memocha.DEVELOPMENT", False)
    def test_child_page_grab_and_return(self):
        with tempfile.TemporaryDirectory() as td:
            app=MemoChaApp(MemoStorage(Path(td)/'memos.json'),bridge_port=0)
            try:
                app.update(); app.show_manager(); app.open_settings();app.update()
                first=next(w for w in app.winfo_children() if isinstance(w,ModernDialog))
                app.open_sync_settings(first); app.update()
                child=next(w for w in app.winfo_children() if isinstance(w,ModernDialog) and w is not first)
                self.assertEqual(first.state(),'withdrawn')
                self.assertEqual(str(child.transient()),str(app))
                self.assertIs(app.grab_current(),child)
                child.close();app.update()
                self.assertEqual(first.state(),'normal')
                self.assertIs(app.grab_current(),first)
                first.close();app.update()
            finally:
                if app.winfo_exists(): app.close_app()
