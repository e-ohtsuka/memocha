"""付箋本文のタブ整列と表示用の装飾。本文の文字列は変更しない。"""

import re
import tkinter as tk
from collections.abc import Callable, Collection, Iterator
from datetime import date
from tkinter import font as tkfont


_TAG_PREFIX = "memocha_rich_"
_NUMBER = re.compile(
    r"[+\-−]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
    r"(?:\s*(?:°[CF]?|℃|℉|[%％]|円|件|人|位|点|倍|mm|cm|km|m|kg|km/h))?"
)
_WEATHER_HEADINGS = (
    {"日付", "日にち"}, {"マーク", "天気マーク"}, {"最高", "最高気温"},
    {"最低", "最低気温"}, {"降水", "降水確率"}, {"天気", "天候"},
)
_TABLE_HEADINGS = {
    "日付", "曜日", "日時", "日程", "開始", "時刻", "時間", "終了", "内容", "項目", "名称",
    "会社", "企業", "求人", "職種", "給与", "勤務地", "開催地", "場所", "会場", "セッション",
}

# 天気記号を追加するときは、対応する色の行に文字を足す。絵文字の異体字セレクターは別に扱う。
_WEATHER_SYMBOLS = {
    "sun": "☀🌞",
    "partly_cloudy": "⛅🌤🌥",
    "cloud": "☁🌫",
    "rain": "☂☔🌦🌧",
    "snow": "☃⛄❄🌨",
    "storm": "⚡☇⛈🌩",
}
_WEATHER_ROLES = {symbol: role for role, symbols in _WEATHER_SYMBOLS.items() for symbol in symbols}
_WEATHER_MARK = re.compile(rf"[{''.join(_WEATHER_ROLES)}][\ufe0e\ufe0f]?")

# 日本語の本文フォントからの自動代替に頼らず、天気記号を持つ書体をこの順で探す。
# Windows では単色の Segoe UI Symbol を優先し、本文の前景色で記号を描画する。
_WEATHER_FONTS = ("Segoe UI Symbol", "Segoe UI Emoji", "Noto Sans Symbols 2", "DejaVu Sans")

# 見出しがないときは、6列すべてが予報の書式に合う行だけを対象にする。
_WEATHER_DATE = re.compile(
    r"(?:(?P<year>[0-9]{4})[-/])?(?P<month>[0-9]{1,2})[-/](?P<day>[0-9]{1,2})"
    r"(?:[ \u3000]*[（(](?P<weekday>[月火水木金土日])(?:曜(?:日)?)?[）)])?"
)
_WEEKDAY_ROLES = {"土": "saturday", "日": "sunday"}
_TEMPERATURE = re.compile(r"[+\-−]?[0-9]{1,3}(?:\.[0-9]+)?(?:\s*(?:°[CF]?|℃|℉))?")
_PRECIPITATION = re.compile(r"([0-9]{1,3}(?:\.[0-9]+)?)\s*[%％]")
_CONDITIONS = r"(?:快晴|晴れ?|くもり|曇り?|小雨|大雨|雨|みぞれ|雪|吹雪|暴風雪|雷雨|雷|霧)"
_WEATHER_CONDITION = re.compile(
    rf"{_CONDITIONS}(?:(?:のち|後|時々|ときどき|一時|所により|ところにより|または|[／/・→]){_CONDITIONS})*"
)

# 各組は明色背景向けの濃い色、暗色背景向けの明るい色。背景に対するコントラストで選ぶ。
# 配色を変更する場合は、同じ役割の組の両方を調整する。
_COLORS = {
    "high": ("#880F23", "#FFD4CE"),
    "low": ("#003471", "#C9E5FF"),
    "saturday": ("#004DA0", "#9CD4FF"),
    "sunday": ("#A0182C", "#FFB3AF"),
    "sun": ("#7D3900", "#FFE39A"),
    "partly_cloudy": ("#654000", "#FFE8BC"),
    "cloud": ("#343E60", "#DCE1FF"),
    "rain": ("#004863", "#B6EFFF"),
    "snow": ("#004F4B", "#B9F8F4"),
    "storm": ("#562263", "#F0CEFF"),
}


def _is_number(cell: str) -> bool:
    return _NUMBER.fullmatch(cell.strip()) is not None


def _is_weather_header(cells: list[str]) -> bool:
    return len(cells) == len(_WEATHER_HEADINGS) and all(
        cell.strip() in aliases for cell, aliases in zip(cells, _WEATHER_HEADINGS)
    )


def _weather_weekday(cell: str) -> str | None:
    """日付が妥当なら曜日を返す。年も曜日もない場合は空文字を返す。"""
    match = _WEATHER_DATE.fullmatch(cell.strip())
    if match is None:
        return None
    year, month, day, weekday = match.groups()
    try:
        parsed = date(int(year or 2000), int(month), int(day))
    except ValueError:
        return None
    # 年なしの日付は入力された曜日を使う。年があるときだけ省略された曜日を補える。
    return weekday or ("月火水木金土日"[parsed.weekday()] if year else "")


def _is_weather_row(cells: list[str], *, headed: bool = False) -> bool:
    if len(cells) != len(_WEATHER_HEADINGS):
        return False
    day, mark, high, low, precipitation, condition = (cell.strip() for cell in cells)
    if _weather_weekday(day) is None:
        return False
    if headed:
        # 見出しが列の意味を示すので、欠測値や複数の天気記号も予報行に残す。
        return (
            (_WEATHER_MARK.search(mark) is not None or _WEATHER_CONDITION.fullmatch(condition) is not None)
            and all(not value or _TEMPERATURE.fullmatch(value) for value in (high, low))
        )
    rate = _PRECIPITATION.fullmatch(precipitation)
    return (
        _WEATHER_MARK.fullmatch(mark) is not None
        and _TEMPERATURE.fullmatch(high) is not None
        and _TEMPERATURE.fullmatch(low) is not None
        and rate is not None and float(rate[1]) <= 100
        and _WEATHER_CONDITION.fullmatch(condition) is not None
    )


# 自動で等幅にする根拠は、開始・終了が対応した独立行のコードフェンスに限る。
# 対応する記法を増やすときはこの式と対の判定を更新し、箇条書きや表との混在をテストする。
_CODE_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(?:[ \t]*([A-Za-z][A-Za-z0-9_+.#-]*))?[ \t]*\r?")


def _code_blocks(lines: list[str]) -> Iterator[tuple[int, int]]:
    opening = ""
    first = 0
    for number, line in enumerate(lines, start=1):
        match = _CODE_FENCE.fullmatch(line)
        if match is None:
            continue
        marker, language = match.groups()
        if not opening:
            opening, first = marker, number
        elif not language and marker[0] == opening[0] and len(marker) >= len(opening):
            yield first, number
            opening = ""


def _table_blocks(body: str, *, code_lines: Collection[int] = ()) -> Iterator[list[tuple[int, list[str]]]]:
    """空行・文章・天気見出しで区切り、見出し付き予報は予報行だけを取り込む。"""
    rows = []
    headed_forecast = False
    for line_number, line in enumerate(body.split("\n"), start=1):
        cells = line.split("\t")
        # タブだけの空行も区切りにし、内容のある行の空セルは表に残す。
        if line_number in code_lines or not line.strip() or len(cells) < 2:
            if rows:
                yield rows
                rows = []
            headed_forecast = False
            continue
        header = _is_weather_header(cells)
        if rows and (header or (headed_forecast and not _is_weather_row(cells, headed=True))):
            yield rows
            rows = []
            headed_forecast = False
        if rows or sum(bool(cell.strip()) for cell in cells) > 1:
            rows.append((line_number, cells))
            headed_forecast = headed_forecast or header
    if rows:
        yield rows


def _has_header(rows: list[tuple[int, list[str]]]) -> bool:
    first = [cell.strip() for cell in rows[0][1] if cell.strip()]
    if any(_is_number(cell) for cell in first):
        return False
    if any(cell in _TABLE_HEADINGS for cell in first):
        return True
    return any(_is_number(cell) for _, cells in rows[1:] for cell in cells)


def _luminance(rgb: tuple[int, int, int]) -> float:
    def linear(channel: int) -> float:
        fraction = channel / 65535
        return fraction / 12.92 if fraction <= 0.04045 else ((fraction + 0.055) / 1.055) ** 2.4

    return sum(weight * linear(channel) for weight, channel in zip((0.2126, 0.7152, 0.0722), rgb))


def _blend_color(rgb: tuple[int, int, int], endpoint: int, amount: int) -> str:
    return "#" + "".join(f"{round(channel + (endpoint - channel) * amount / 255):02X}" for channel in rgb)


class RichTextDisplay:
    """Text の既存フォントと背景を使い、装飾と列の位置を再計算する。"""

    def __init__(self, text: tk.Text) -> None:
        self.text = text
        self.table_width = 0
        self._bold_font = tkfont.Font(root=text, font=text.cget("font"))
        installed = {family.casefold() for family in tkfont.families(root=text)}
        weather_family = next((family for family in _WEATHER_FONTS if family.casefold() in installed), None)
        self._mark_font = tkfont.Font(root=text, family=weather_family) if weather_family else None
        self._layout_tags: dict[tuple[tuple[int | str, ...], int], str] = {}
        self._color_background: str | None = None
        text.tag_configure(_TAG_PREFIX + "heading", font=self._bold_font, underline=True)
        text.tag_configure(_TAG_PREFIX + "number", font=self._bold_font)
        if self._mark_font is not None:
            text.tag_configure(_TAG_PREFIX + "weather_mark", font=self._mark_font)
        for role in _COLORS:
            text.tag_configure(_TAG_PREFIX + role)

    def apply(self, code_font: Callable[[], tuple[str, int, str]] | None = None) -> bool:
        """表示タグを更新し、タブ区切りの表があるかを返す。"""
        self.table_width = 0
        if self._layout_tags:
            self.text.tag_delete(*self._layout_tags.values())
            self._layout_tags.clear()
        for role in ("heading", "number", "weather_mark", "code", *_COLORS):
            self.text.tag_remove(_TAG_PREFIX + role, "1.0", "end")

        body = self.text.get("1.0", "end-1c")
        code_blocks = list(_code_blocks(body.split("\n")))
        if code_font is not None and code_blocks:
            tag = _TAG_PREFIX + "code"
            self.text.tag_configure(tag, font=code_font())
            for first, last in code_blocks:
                self.text.tag_add(tag, f"{first + 1}.0", f"{last}.0")
        # コード内のタブはインデントとして扱い、表はコードの外で従来どおり整列・装飾する。
        code_lines = {line for first, last in code_blocks for line in range(first, last + 1)}
        blocks = list(_table_blocks(body, code_lines=code_lines))
        self.text.tag_raise("sel")
        if not blocks:
            return False

        normal = tkfont.Font(root=self.text, font=self.text.cget("font"))
        # 本文の標準・等幅切替に合わせて強調表示のファミリーとサイズもそろえる。
        normal_options = normal.actual()
        self._bold_font.configure(**(normal_options | {"weight": "bold"}))
        if self._mark_font is not None:
            self._mark_font.configure(size=normal_options["size"])
        self._apply_colors()
        for rows in blocks:
            self.table_width = max(self.table_width, self._apply_table(rows, normal))
        return True

    def _apply_colors(self) -> None:
        background_color = self.text.cget("background")
        if background_color == self._color_background:
            return
        self._color_background = background_color
        background = _luminance(self.text.winfo_rgb(background_color))

        def contrast(color: str) -> float:
            foreground = _luminance(self.text.winfo_rgb(color))
            return (max(background, foreground) + 0.05) / (min(background, foreground) + 0.05)

        toward_white = contrast("#FFFFFF") > contrast("#000000")
        for role, colors in _COLORS.items():
            color = max(colors, key=contrast)
            if contrast(color) < 4.5:
                # 中間色の背景では、元の色味を保てる範囲で白または黒へ近づける。
                base = tuple(channel // 257 for channel in self.text.winfo_rgb(colors[1 if toward_white else 0]))
                endpoint = 255 if toward_white else 0
                low, high = 0, 255
                while low < high:
                    amount = (low + high) // 2
                    if contrast(_blend_color(base, endpoint, amount)) < 4.5:
                        low = amount + 1
                    else:
                        high = amount
                color = _blend_color(base, endpoint, low)
            self.text.tag_configure(_TAG_PREFIX + role, foreground=color)

    def _apply_table(self, rows: list[tuple[int, list[str]]], normal: tkfont.Font) -> int:
        weather_header = _is_weather_header(rows[0][1])
        weather = weather_header or all(_is_weather_row(cells) for _, cells in rows)
        has_header = weather_header or (not weather and _has_header(rows))
        columns = max(len(cells) for _, cells in rows)
        nonempty = [False] * columns
        all_numeric = [True] * columns
        widths = [0] * columns
        first_widths = []

        for row_index, (line_number, cells) in enumerate(rows):
            is_heading = has_header and row_index == 0
            forecast_row = weather and not is_heading
            offset = 0
            for column, cell in enumerate(cells):
                is_numeric = _is_number(cell)
                start = f"{line_number}.{offset}"
                # Tk 8.6 のインデックスでは絵文字が 2 文字分になる場合があるため、
                # タグの位置を Python の len() ではなく Tcl の文字数で求める。
                offset += int(self.text.tk.call("string", "length", cell))
                end = f"{line_number}.{offset}"
                offset += 1  # 次のセルとの間にあるタブ
                if not is_heading and cell.strip():
                    nonempty[column] = True
                    all_numeric[column] = all_numeric[column] and is_numeric

                # 描画に使う書体で実測し、書体を切り替えても各列の位置をそろえる。
                font = self._bold_font if is_heading or is_numeric else normal
                if forecast_row:
                    role = self._weather_role(column, cell, is_numeric)
                    if role:
                        self.text.tag_add(_TAG_PREFIX + role, start, end)
                    if column == 1 and self._mark_font is not None and _WEATHER_MARK.fullmatch(cell.strip()):
                        self.text.tag_add(_TAG_PREFIX + "weather_mark", start, end)
                        font = self._mark_font
                width = font.measure(cell, displayof=self.text)
                widths[column] = max(widths[column], width)
                if column == 0:
                    first_widths.append(width)
                if is_heading:
                    self.text.tag_add(_TAG_PREFIX + "heading", start, end)
                elif is_numeric:
                    self.text.tag_add(_TAG_PREFIX + "number", start, end)

        right_aligned = [present and numeric for present, numeric in zip(nonempty, all_numeric)]
        if weather:
            right_aligned[:len(_WEATHER_HEADINGS)] = [False, False, True, True, True, False]

        # 列間の余白は空白 2 文字分。変更する場合は個数を調整する。
        # フォントで測ったピクセル値を渡すため、表示スケールの二重適用を避けられる。
        gap = max(normal.measure("  ", displayof=self.text), self._bold_font.measure("  ", displayof=self.text))
        tabs = []
        left = widths[0] + gap
        for width, right in zip(widths[1:], right_aligned[1:]):
            tabs.extend((left + width, "right") if right else (left, "left"))
            left += width + gap
        stops = tuple(tabs)

        for (line_number, _), first_width in zip(rows, first_widths):
            # 最初の列の前にタブはない。右寄せの場合だけ行頭の余白で調整する。
            margin = widths[0] - first_width if right_aligned[0] else 0
            key = (stops, margin)
            if key not in self._layout_tags:
                tag = f"{_TAG_PREFIX}layout_{len(self._layout_tags)}"
                # 表だけ折り返さず、表示幅を超えた列は横スクロールで読めるようにする。
                self.text.tag_configure(tag, tabs=stops, tabstyle="tabular", wrap="none", lmargin1=margin)
                self._layout_tags[key] = tag
            self.text.tag_add(self._layout_tags[key], f"{line_number}.0", f"{line_number + 1}.0")
        # 最終列の後ろには余白を足さず、本文全体で必要な横幅を呼び出し側へ返す。
        return left - gap

    @staticmethod
    def _weather_role(column: int, cell: str, numeric: bool) -> str | None:
        if column == 0:
            return _WEEKDAY_ROLES.get(_weather_weekday(cell) or "")
        if column in (2, 3) and numeric:
            return "high" if column == 2 else "low"
        if column == 1:
            mark = _WEATHER_MARK.search(cell)
            return _WEATHER_ROLES[mark[0][0]] if mark else None
        return None
