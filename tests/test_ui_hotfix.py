"""Visual/theme and dialog-stack regressions for v0.7.11 UI hotfix."""
import os
import tempfile
import unittest
from pathlib import Path

from memocha_ui import BG, CARD, FONT, BLUE, load_theme
from memocha import MemoChaApp, MemoStorage


class ThemeTests(unittest.TestCase):
    def test_supplied_json_palette_loaded(self):
        theme = load_theme()
        self.assertEqual(theme['schema_version'], 1)
        self.assertEqual(BG, theme['colors']['background'])
        self.assertEqual(CARD, theme['colors']['surface'])
        self.assertEqual(BLUE, theme['colors']['accent'])
        self.assertEqual(FONT, theme['options']['font_family'])

    def test_missing_or_invalid_theme_is_safe(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_theme(Path(d) / 'none.json'), {})
            broken = Path(d) / 'broken.json'
            broken.write_text('{not a theme}', encoding='utf-8')
            self.assertEqual(load_theme(broken), {})


@unittest.skipIf(os.name != 'nt' and not os.environ.get('DISPLAY'), 'GUI display required')
class ShapeTests(unittest.TestCase):
    def test_four_symmetrical_corners_and_small_pin(self):
        with tempfile.TemporaryDirectory() as d:
            app = MemoChaApp(MemoStorage(Path(d) / 'memos.json'), bridge_port=0)
            try:
                app.update()
                win = next(iter(app.windows.values()))
                win._paint_sheet()
                self.assertEqual(int(win.pin_button.cget('width')), 28)
                self.assertEqual(int(win.pin_button.cget('height')), 28)
                arcs = [i for i in win.sheet.find_withtag('card') if win.sheet.type(i) == 'arc']
                self.assertEqual(len(arcs), 8)
                starts = [float(win.sheet.itemcget(i, 'start')) % 360 for i in arcs]
                self.assertEqual(sorted(starts), sorted([0, 90, 180, 270] * 2))
                sizes = [im.width() for im in win._pin_images]
                self.assertEqual(sizes, [24, 24, 24])
            finally:
                if app.winfo_exists():
                    app.close_app()
