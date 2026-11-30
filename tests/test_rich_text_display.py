"""Tk が実際に描画する座標と本文用タグを検証する。"""

import os
import tkinter as tk
import unittest
from tkinter import font as tkfont

from memocha import FONT_NAME
from memocha_dpi import BASE_TK_SCALING
from memocha_rich_text import RichTextDisplay, _luminance, _table_blocks


ROWS = (
    ("日付", "マーク", "最高", "最低", "降水", "天気"),
    ("11/29(日)", "☁", "9°", "-7°", "0%", "曇り"),
    ("11/30(月)", "☀", "14°", "5°", "10%", "快晴"),
    ("12/01(火)", "🌤", "100°", "-12°", "100%", "晴れ時々曇り"),
)
HEADERLESS_ROWS = (
    ("11/28（土曜）", "⛅\ufe0f", "+9", "-7", "0%", "晴れ時々曇り"),
    ("2026-11-29", "🌤", "123℃", "-10°", "100％", "晴れのち雨"),
    ("11/30(月)", "☂", "12°", "-123°", "60%", "雨"),
)


class TableBlockTests(unittest.TestCase):
    def test_blank_rows_split_tables_and_empty_cells_are_kept(self):
        body = "項目\t数値\n\t7\n\n種類\t個数\nA\t\n \t\t \n型\t値\nC\t9"
        self.assertEqual(
            list(_table_blocks(body)),
            [[(1, ["項目", "数値"]), (2, ["", "7"])],
             [(4, ["種類", "個数"]), (5, ["A", ""])],
             [(7, ["型", "値"]), (8, ["C", "9"])]],
        )


@unittest.skipIf(os.name != "nt" and not os.environ.get("DISPLAY"), "Tk needs a display")
class RichTextDisplayTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        # Tk の拡大率は後続の Tk インスタンスにも影響するため、変更前の値へ戻す。
        original_scale = self.root.tk.call("tk", "scaling")
        self.addCleanup(self.root.tk.call, "tk", "scaling", original_scale)
        self.root.geometry("920x280")

    def make_body(self, rows):
        text = tk.Text(self.root, font=(FONT_NAME, 11), wrap="word")
        text.pack(fill="both", expand=True)
        raw = "\n".join("\t".join(row) for row in rows)
        text.insert("1.0", raw)
        text.edit_modified(False)
        display = RichTextDisplay(text)
        self.assertTrue(display.apply())
        self.root.update()
        self.assertEqual(text.get("1.0", "end-1c"), raw)
        self.assertFalse(text.edit_modified())
        return text, display

    def cell_start(self, text, cells, column):
        prefix = "".join(cell + "\t" for cell in cells[:column])
        return int(text.tk.call("string", "length", prefix))

    def cell_edges(self, text, row, cells, column):
        start = self.cell_start(text, cells, column)
        end = start + int(text.tk.call("string", "length", cells[column])) - 1
        first = text.bbox(f"{row}.{start}")
        last = text.bbox(f"{row}.{end}")
        self.assertIsNotNone(first)
        self.assertIsNotNone(last)
        return first[0], last[0] + last[2]

    def test_weather_column_edges_at_five_display_scales(self):
        for scale in (1, 1.25, 1.5, 1.75, 2):
            for rows in (ROWS, HEADERLESS_ROWS):
                with self.subTest(scale=scale, header=rows is ROWS):
                    self.root.tk.call("tk", "scaling", BASE_TK_SCALING * scale)
                    text, display = self.make_body(rows)
                    for column in range(6):
                        edge = 1 if column in (2, 3, 4) else 0
                        positions = {self.cell_edges(text, row, cells, column)[edge]
                                     for row, cells in enumerate(rows, start=1)}
                        self.assertEqual(len(positions), 1, (column, positions))
                    self.assertGreater(display.table_width, 0)
                    text.destroy()

    def test_weather_tags_follow_background_and_do_not_affect_prose(self):
        text, display = self.make_body(ROWS + (("通常のメモ本文 42",),))
        heading = "memocha_rich_heading"
        self.assertIn(heading, text.tag_names("1.0"))
        self.assertEqual(str(text.tag_cget(heading, "underline")), "1")
        schemes = []
        for bg in ("#FFF6D8", "#FFFFFF", "#777777", "#303238", "#000000"):
            text.configure(background=bg)
            display.apply()
            roles = {0: "sunday", 1: "cloud", 2: "high", 3: "low"}
            colors = []
            for column, role in roles.items():
                index = self.cell_start(text, ROWS[1], column)
                tag = f"memocha_rich_{role}"
                self.assertIn(tag, text.tag_names(f"2.{index}"))
                color = text.tag_cget(tag, "foreground")
                foreground = _luminance(text.winfo_rgb(color))
                background = _luminance(text.winfo_rgb(bg))
                lighter, darker = sorted((foreground, background), reverse=True)
                self.assertGreaterEqual((lighter + 0.05) / (darker + 0.05), 4.5)
                colors.append(color)
            schemes.append(colors)
        self.assertNotEqual(schemes[0], schemes[-1])
        self.assertFalse(text.tag_names("5.0"))
        self.assertEqual(text.cget("wrap"), "word")
        self.assertFalse(text.edit_modified())

    def test_headerless_forecast_colors_marks_temperatures_and_weekends(self):
        text, _display = self.make_body(HEADERLESS_ROWS)
        self.assertFalse(text.tag_ranges("memocha_rich_heading"))
        self.assertIn("memocha_rich_saturday", text.tag_names("1.0"))
        self.assertIn("memocha_rich_sunday", text.tag_names("2.0"))
        self.assertNotIn("memocha_rich_saturday", text.tag_names("3.0"))
        self.assertNotIn("memocha_rich_sunday", text.tag_names("3.0"))
        for row, cells in enumerate(HEADERLESS_ROWS, start=1):
            for role, column in (("high", 2), ("low", 3)):
                index = self.cell_start(text, cells, column)
                self.assertIn(f"memocha_rich_{role}", text.tag_names(f"{row}.{index}"))
        if "Segoe UI Symbol" in tkfont.families(root=self.root):
            name = text.tag_cget("memocha_rich_weather_mark", "font")
            font = tkfont.nametofont(name, root=self.root)
            self.assertEqual(font.actual("family"), "Segoe UI Symbol")
            start = self.cell_start(text, HEADERLESS_ROWS[1], 1)
            self.assertIn("memocha_rich_weather_mark", text.tag_names(f"2.{start}"))

    def test_weather_like_ordinary_tables_do_not_receive_forecast_tags(self):
        row = HEADERLESS_ROWS[0]
        for changed_column, ordinary_value in ((0, "11/31(土)"), (1, "✓"), (2, "80人"),
                                               (3, "-5点"), (4, "100件"), (4, "101%"),
                                               (5, "快晴時の参加者")):
            with self.subTest(column=changed_column, value=ordinary_value):
                cells = list(row)
                cells[changed_column] = ordinary_value
                text, _display = self.make_body((row, cells))
                for role in ("high", "low", "saturday", "partly_cloudy", "weather_mark"):
                    self.assertFalse(text.tag_ranges(f"memocha_rich_{role}"))
                text.destroy()

    def test_mixed_tables_receive_weather_colors_only_in_forecast_blocks(self):
        ordinary = (
            ("日付", "担当", "件数", "経過", "達成率", "備考"),
            ("11/29(日)", "担当A", "108件", "4件", "10%", "試験中"),
        )
        rows = ROWS + ((),) + ordinary + ((" \t  ",),) + HEADERLESS_ROWS + (("通常の文章",),) + ROWS
        text, _display = self.make_body(rows)
        ordinary_heading = len(ROWS) + 2
        ordinary_data = ordinary_heading + 1
        headerless_first = ordinary_data + 2
        prose = headerless_first + len(HEADERLESS_ROWS)
        for row, cells, day_role in (
            (2, ROWS[1], "sunday"),
            (headerless_first, HEADERLESS_ROWS[0], "saturday"),
            (prose + 2, ROWS[1], "sunday"),
        ):
            with self.subTest(row=row):
                self.assertIn(f"memocha_rich_{day_role}", text.tag_names(f"{row}.0"))
                for column, role in ((2, "high"), (3, "low")):
                    start = self.cell_start(text, cells, column)
                    self.assertIn(f"memocha_rich_{role}", text.tag_names(f"{row}.{start}"))

        for row in (ordinary_heading, ordinary_data):
            for role in ("high", "low", "sunday", "saturday", "weather_mark"):
                self.assertFalse(text.tag_nextrange(f"memocha_rich_{role}", f"{row}.0", f"{row + 1}.0"))
        self.assertIn("memocha_rich_heading", text.tag_names(f"{ordinary_heading}.0"))
        self.assertNotIn("memocha_rich_heading", text.tag_names(f"{headerless_first}.0"))
        self.assertFalse(text.tag_names(f"{prose}.0"))
        self.assertFalse(text.tag_names(f"{ordinary_heading - 1}.0"))
        self.assertFalse(text.tag_names(f"{ordinary_data + 1}.0"))

    def test_generic_numeric_table_and_removal_of_layout(self):
        rows = (("件数", "項目"), ("1", "A"), ("-123", "B"))
        text, display = self.make_body(rows)
        edges = [self.cell_edges(text, row, cells, 0)[1] for row, cells in enumerate(rows, start=1)]
        self.assertEqual(len(set(edges)), 1)
        self.assertIn("memocha_rich_number", text.tag_names("2.0"))
        self.assertFalse(text.tag_ranges("memocha_rich_high"))
        text.delete("1.0", "end")
        text.insert("1.0", "通常の文章\n\tインデント付きの文章")
        self.assertFalse(display.apply())
        self.assertEqual(display.table_width, 0)
        self.assertFalse(text.tag_names("2.1"))

    def test_weather_heading_does_not_capture_an_adjacent_ordinary_table(self):
        ordinary = (
            ("日付", "担当者名", "件数", "経過", "達成率", "備考"),
            ("11/29(日)", "A", "108件", "4件", "10%", "試験中"),
        )
        text, _display = self.make_body(ROWS + ordinary + ROWS)
        for line in (5, 6):
            for role in ("sunday", "high", "low", "weather_mark"):
                self.assertFalse(text.tag_nextrange(f"memocha_rich_{role}", f"{line}.0", f"{line + 1}.0"))
        self.assertIn("memocha_rich_heading", text.tag_names("5.0"))
        self.assertIn("memocha_rich_sunday", text.tag_names("8.0"))
        self.assertEqual(self.cell_edges(text, 5, ordinary[0], 2)[1],
                         self.cell_edges(text, 6, ordinary[1], 2)[1])

    def test_weather_heading_keeps_incomplete_forecast_rows_aligned(self):
        incomplete = ("11/29(日)", "☁→☂", "9°", "", "", "曇りのち雨")
        text, _display = self.make_body((ROWS[0], incomplete, ROWS[2]))
        self.assertIn("memocha_rich_sunday", text.tag_names("2.0"))
        self.assertIn("memocha_rich_cloud", text.tag_names(f"2.{self.cell_start(text, incomplete, 1)}"))
        self.assertIn("memocha_rich_high", text.tag_names(f"2.{self.cell_start(text, incomplete, 2)}"))
        self.assertEqual(self.cell_edges(text, 2, incomplete, 2)[1],
                         self.cell_edges(text, 3, ROWS[2], 2)[1])
