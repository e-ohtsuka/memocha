"""v0.7.12: DPI geometry compatibility without modifying stored note data."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from memocha_dpi import to_device, to_logical, BASE_TK_SCALING
from memocha import MemoChaApp, MemoStorage


class DPIMathTests(unittest.TestCase):
    def test_round_trip_96_dpi_saved_coordinates(self):
        for scale in (1.0, 1.25, 1.5, 2.0):
            for value in (0, 100, 270, 345, 800, 1200):
                self.assertLessEqual(abs(to_logical(to_device(value, scale), scale) - value), 1)

    def test_scaling_reference(self):
        self.assertAlmostEqual(BASE_TK_SCALING, 4.0 / 3.0)


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'), 'GUI display required')
class DisplayGeometryTests(unittest.TestCase):
    def test_150percent_visible_and_saved_geometry_remain_logical(self):
        with tempfile.TemporaryDirectory() as td, patch('memocha.display_scale', return_value=1.5):
            app = MemoChaApp(MemoStorage(Path(td) / 'notes.json'), bridge_port=0)
            try:
                app.update()
                memo = app.storage.memos[0]
                win = app.windows[memo.id]
                win.update_idletasks()
                self.assertAlmostEqual(win.winfo_width(), memo.width * 1.5, delta=2)
                self.assertAlmostEqual(win.winfo_height(), memo.height * 1.5, delta=2)
                before = memo.width, memo.height
                win._remember_geometry()
                self.assertEqual((memo.width, memo.height), before)
                win.geometry('600x510+300+150')
                win.update_idletasks()
                win._remember_geometry()
                self.assertEqual((memo.x, memo.y, memo.width, memo.height), (200,100,400,340))
            finally:
                if app.winfo_exists():
                    app.close_app()
