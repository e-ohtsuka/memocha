"""MemoCha: Windows desktop sticky notes, version 0.7.14.

Python 3.10+ / Tkinter; Windows system tray requires pystray + Pillow.
Local inbox and an optional HTTPS relay receiver are integrated.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import tkinter as tk
import uuid
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont, messagebox, ttk

from memocha_dpi import (enable_system_dpi_awareness, display_scale, to_device, to_logical)
from memocha_rich_text import RichTextDisplay
from memocha_ui import (BG as UI_BG, CARD as UI_CARD, BORDER as UI_BORDER,
                        NAVY as UI_NAVY, INK as UI_INK, MUTED as UI_MUTED,
                        SURFACE_ALT as UI_SURFACE_ALT, BLUE as UI_BLUE, FIELD as UI_FIELD,
                        SELECTION as UI_SELECTION,
                        ModernDialog, NotePopupMenu, ToggleRow, ChoiceRow,
                        section as ui_section, field as ui_field,
                        action_button as ui_action_button, pin_photo)
from memocha_bridge import (DEVELOPMENT_BRIDGE_PORT, PRODUCTION_BRIDGE_PORT,
                            MemoChaInbox, app_data_directory,
                            block_development_network, development_data_dir,
                            load_or_create_token, make_server)
from memocha_sync import (MemoSync, RemoteEdit, RemoteCreate, RemoteTrash, RemoteRestore,
                          apply_remote_trash_to_storage, apply_remote_restore_to_storage, apply_remote_to_storage,
                          apply_remote_create_to_storage,
                          load_settings as load_sync_settings, save_settings as save_sync_settings)
from memocha_cloud import (CloudReceiver, CloudConfigError, load_cloud_config,
                           load_cloud_settings, save_cloud_settings)

APP_NAME = "メモチャ"
VERSION = "0.7.14"
APP_ICON = Path(__file__).with_name("memocha.ico")
FONT_NAME = "Meiryo UI" if sys.platform == "win32" else "Noto Sans CJK JP"
BODY_FONT_MODES = (
    ("auto", "自動選択（推奨）"),
    ("standard", "標準フォント"),
    ("monospace", "等幅フォント"),
)
BODY_FONT_SIZE = 11  # 本文サイズはポイント指定。DPIに合わせてTkが調整する。
# 日本語の字形と半角文字の固定幅を両立する順。追加する場合は等幅を確認し、優先順に並べる。
WINDOWS_MONOSPACE_FONTS = (
    ("BIZ UDゴシック", "normal"),
    ("BIZ UDGothic", "normal"),
    ("ＭＳ ゴシック", "bold"),  # 旧来の書体は太字で線の細さを補う。
    ("MS Gothic", "bold"),
)
COLORS: dict[str, tuple[str, str]] = {
    "クリーム": ("#FFF6D8", "#FBE3A0"),
    "ピンク": ("#FFF0F2", "#F9D4DE"),
    "ブルー": ("#ECF5FF", "#C8E1FA"),
    "ミント": ("#ECFAEF", "#CDEBD7"),
    "ラベンダー": ("#F4F0FF", "#DDD5FA"),
    "若草": ("#E7F1CD", "#C8DC9E"),
    "抹茶": ("#A9B875", "#82944F"),
    "セージ": ("#C9DAC6", "#A6BDA2"),
    "青緑": ("#B5DFD8", "#8CC4B9"),
    "深緑": ("#254D37", "#557B62"),
    "チャコール": ("#303238", "#5C6069"),
    "紺": ("#273A59", "#536A8D"),
    "ボルドー": ("#5C2B3C", "#8A5265"),
    "濃紫": ("#473657", "#735F84"),
    "こげ茶": ("#4D382E", "#786054"),
}
RGB_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def memo_colors(color: str) -> tuple[str, str, str | None]:
    """Resolve the background, accent, and optional custom foreground."""
    bg, accent = COLORS.get(color, (color, None))
    rgb = bytes.fromhex(bg[1:])
    srgb = [channel / 255 for channel in rgb]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
              for value in srgb]
    luminance = sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    # Choose whichever of black and white gives higher contrast.
    endpoint = 255 if luminance < 0.179 else 0
    foreground = "#FFFFFF" if endpoint else "#000000"
    if accent is not None:
        return bg, accent, foreground if endpoint else None
    accent = "#" + "".join(f"{round(channel * 0.65 + endpoint * 0.35):02X}" for channel in rgb)
    return bg, accent, foreground


def set_windows_mouse_passthrough(tk_window: tk.Toplevel, enabled: bool) -> None:
    """Windows: mouse events pass through the entire sticky-note window.

    Uses the outermost Tk native window (the HWND that actually receives
    hit-testing). Preserve existing window styles, including Tk's colour-key
    transparency, and change only the passthrough bit; do not change opacity.
    Must be called from the Tk/GUI thread after the window has been mapped.
    """
    if sys.platform != "win32":
        raise RuntimeError("クリック透過はWindows専用です")

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_ancestor = user32.GetAncestor
    get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    get_ancestor.restype = wintypes.HWND
    native_hwnd = wintypes.HWND(tk_window.winfo_id())
    # GA_ROOT=2; Tk often exposes its child HWND through winfo_id().
    hwnd = get_ancestor(native_hwnd, 2) or native_hwnd

    pointer = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
    get_style = (user32.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8
                 else user32.GetWindowLongW)
    set_style = (user32.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8
                 else user32.SetWindowLongW)
    get_style.argtypes = (wintypes.HWND, ctypes.c_int)
    get_style.restype = pointer
    set_style.argtypes = (wintypes.HWND, ctypes.c_int, pointer)
    set_style.restype = pointer

    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    ctypes.set_last_error(0)
    before = get_style(hwnd, GWL_EXSTYLE)
    if before == 0 and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    # The underlying note can already be layered due to transparent corners.
    # Never drop that bit when returning to normal mouse operation.
    after = ((before | WS_EX_LAYERED | WS_EX_TRANSPARENT) if enabled
             else (before & ~WS_EX_TRANSPARENT))
    if before == after:
        return
    ctypes.set_last_error(0)
    previous = set_style(hwnd, GWL_EXSTYLE, after)
    if previous == 0 and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    # Flush the cached non-client/window style and recompute hit testing.
    set_pos = user32.SetWindowPos
    set_pos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int, wintypes.UINT)
    set_pos.restype = wintypes.BOOL
    flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
    if not set_pos(hwnd, None, 0, 0, 0, 0, flags):
        # Roll back: never leave a note stuck in a partly applied state.
        set_style(hwnd, GWL_EXSTYLE, before)
        set_pos(hwnd, None, 0, 0, 0, 0, flags)
        raise ctypes.WinError(ctypes.get_last_error())


def now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


DEVELOPMENT = not getattr(sys, "frozen", False)


def _development_label() -> str:
    return "[開発版] " if DEVELOPMENT else ""


def app_data_dir() -> Path:
    if DEVELOPMENT:
        return development_data_dir()
    return app_data_directory(development=False)


# Windows startup is opt-in and scoped to the signed-in user only.
# Keep this separate from VisibilitySettings.startup_mode (which controls
# which notes are visible when the application starts).
_AUTOSTART_REGISTRY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_AUTOSTART_VALUE_NAME = "MemoCha"


def _windows_registry():
    if sys.platform != "win32":
        raise OSError("PC起動時の自動起動はWindows専用です")
    import winreg
    return winreg


def autostart_enabled() -> bool:
    """Return whether the current user's Windows Run entry is registered."""
    if DEVELOPMENT:
        return False
    winreg = _windows_registry()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_REGISTRY_PATH,
                            0, winreg.KEY_READ) as key:
            try:
                command, _kind = winreg.QueryValueEx(key, _AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                return False
            return bool(command)
    except FileNotFoundError:
        return False


def _autostart_command() -> str:
    """Build a quoted command for the exact installed executable/script.

    A frozen executable runs directly; a Python source checkout runs with
    pythonw.exe, so signing in does not open a console window.
    """
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        if not executable.is_file():
            raise FileNotFoundError(f"起動用exeが見つかりません：{executable}")
        return subprocess.list2cmdline([str(executable)])

    launcher = Path(__file__).resolve().with_name("start_memocha.py")
    if not launcher.is_file():
        raise FileNotFoundError(f"MemoChaの起動ファイルが見つかりません：{launcher}")

    # Prefer the same Python environment used to run the application.
    interpreter = Path(sys.executable).with_name("pythonw.exe")
    if not interpreter.is_file():
        base = Path(getattr(sys, "_base_executable", sys.executable))
        interpreter = base.with_name("pythonw.exe")
    if not interpreter.is_file():
        raise FileNotFoundError("pythonw.exeが見つかりません。Pythonのインストールを確認してください。")
    # サインイン後のソース起動でも通常使用モードを明示する。
    return subprocess.list2cmdline([str(interpreter.resolve()), str(launcher), "--production"])


def set_autostart(enabled: bool) -> None:
    """Manage only MemoCha's HKCU Run value. Never touch other startup apps."""
    if DEVELOPMENT:
        raise PermissionError("開発版では Windows の自動起動設定を変更できません。")
    winreg = _windows_registry()
    if enabled:
        command = _autostart_command()
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _AUTOSTART_REGISTRY_PATH,
                                0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, command)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_REGISTRY_PATH,
                                0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, _AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass  # Already off; repeated saves are safe.
        except FileNotFoundError:
            pass


@dataclass
class Memo:
    id: str
    title: str
    body: str
    color: str
    x: int
    y: int
    width: int
    height: int
    pinned: bool
    visible: bool
    created_at: str
    updated_at: str
    pin_level: int = 0  # 0=OFF, 1=ON, 2=TOP
    font_mode: str = "auto"  # 付箋ごとのPC表示設定

    @classmethod
    def create(cls, title: str = "新しいメモ", body: str = "", index: int = 0) -> "Memo":
        stamp = now_text()
        return cls(
            id=uuid.uuid4().hex,
            title=title,
            body=body,
            color="クリーム",
            x=80 + 35 * (index % 9),
            y=100 + 35 * (index % 9),
            width=345,
            height=330,
            pinned=False,
            visible=True,
            created_at=stamp,
            updated_at=stamp,
            pin_level=0,
        )

    @classmethod
    def from_dict(cls, obj: object) -> "Memo":
        if not isinstance(obj, dict):
            raise ValueError("メモの形式が正しくありません")
        expected = {f.name for f in fields(cls)}
        if not (expected - {"pin_level", "font_mode"}).issubset(obj):
            raise ValueError("メモに必須項目がありません")
        values = {k: obj[k] for k in expected if k in obj}
        if type(obj.get("pinned")) is not bool or type(obj.get("visible")) is not bool:
            raise ValueError("メモの表示状態が不正です")
        values["pin_level"] = obj.get("pin_level", 1 if obj["pinned"] else 0)
        if not isinstance(values["id"], str) or not values["id"]:
            raise ValueError("メモIDが不正です")
        if not all(isinstance(values[k], str) for k in ("title", "body", "color", "created_at", "updated_at")):
            raise ValueError("メモの文字列データが不正です")
        if not all(type(values[k]) is int for k in ("x", "y", "width", "height")):
            raise ValueError("メモの位置・サイズが不正です")
        if type(values["pin_level"]) is not int or values["pin_level"] not in (0, 1, 2):
            raise ValueError("ピン状態が不正です")
        values["pinned"] = values["pin_level"] > 0
        # 従来の標準・等幅の保存値を引き継ぐ。項目がない付箋と未知の値は自動選択にする。
        if not any(values.get("font_mode") == mode for mode, _ in BODY_FONT_MODES):
            values["font_mode"] = "auto"
        if not all(type(values[k]) is bool for k in ("pinned", "visible")):
            raise ValueError("メモの表示状態が不正です")
        values["width"] = max(270, min(values["width"], 1500))
        values["height"] = max(245, min(values["height"], 1400))
        if values["color"] not in COLORS:
            color = values["color"]
            values["color"] = color.upper() if RGB_COLOR.fullmatch(color) else "クリーム"
        return cls(**values)


class MemoStorage:
    """Atomic JSON storage with a previous-version backup."""

    def __init__(self, file_path: Path | None = None):
        self.file_path = file_path or app_data_dir() / "memos.json"
        self.memos: list[Memo] = []

    def load(self) -> list[Memo]:
        if not self.file_path.exists():
            self.memos = []
            return self.memos
        with self.file_path.open("r", encoding="utf-8") as stream:
            obj = json.load(stream)
        if not isinstance(obj, dict) or obj.get("format_version") != 1 or not isinstance(obj.get("memos"), list):
            raise ValueError("メモデータのバージョンまたは形式が不明です")
        loaded = [Memo.from_dict(item) for item in obj["memos"]]
        if len({memo.id for memo in loaded}) != len(loaded):
            raise ValueError("メモIDが重複しています")
        self.memos = loaded
        return loaded

    def save(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format_version": 1, "memos": [asdict(memo) for memo in self.memos]}
        # Write a temporary file on the same filesystem, then replace atomically.
        fd, temp_path = tempfile.mkstemp(prefix="memos_", suffix=".tmp", dir=self.file_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            if self.file_path.exists():
                shutil.copy2(self.file_path, self.file_path.with_suffix(".json.bak"))
            os.replace(temp_path, self.file_path)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    def find(self, memo_id: str) -> Memo | None:
        return next((m for m in self.memos if m.id == memo_id), None)


# A stable, separate ID for remote notes means v0.2's memos.json schema does
# not need any new fields or a potentially inconsistent mapping sidecar.
BRIDGE_ID_NAMESPACE = uuid.UUID("86c2766f-658d-4a9f-893a-10c0965903e4")


def bridge_memo_id(key: str) -> str:
    """Return a deterministic local Memo ID for an external logical key."""
    if not isinstance(key, str) or not key:
        raise ValueError("付箋キーが不正です")
    return uuid.uuid5(BRIDGE_ID_NAMESPACE, key).hex


def apply_bridge_upsert(storage: MemoStorage, command: dict) -> tuple[Memo, bool]:
    """Persist an upsert before acknowledging the queued command.

    Creating and updating are idempotent for a given key. If saving fails,
    the in-memory update is rolled back and the pending command can be retried.
    """
    from memocha_bridge import validate_upsert
    request = validate_upsert({k: command[k] for k in ('key', 'title', 'body') if k in command} |
                              ({'color': command['color']} if 'color' in command else {}))
    if len(request['title']) > 100:
        raise ValueError('メモチャのタイトルは100文字以内にしてください')
    memo_id = bridge_memo_id(request['key'])
    memo = storage.find(memo_id)
    is_new = memo is None
    old = asdict(memo) if memo is not None else None
    if is_new:
        memo = Memo.create(request['title'], request['body'], index=len(storage.memos))
        memo.id = memo_id
        storage.memos.append(memo)
    else:
        memo.title = request['title']
        memo.body = request['body']
        memo.updated_at = now_text()
    if 'color' in request:
        memo.color = request['color']
    try:
        storage.save()
    except Exception:
        if is_new:
            storage.memos.remove(memo)
        else:
            for key, value in old.items():
                setattr(memo, key, value)
        raise
    return memo, is_new




class MemoTrash:
    """Persist deleted notes independently from the live format_version=1 data.

    Notes retain IDs, geometry, content, and color. The trash is durable across
    restarts; deleting never permanently purges a note without a second action.
    """

    def __init__(self, directory: Path):
        self.path = directory / "trash.json"

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
        if not isinstance(data, dict) or data.get("format_version") != 1 or not isinstance(data.get("items"), list):
            raise ValueError("ゴミ箱データの形式が正しくありません")
        items = data["items"]
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("deleted_at"), str):
                raise ValueError("ゴミ箱の削除日時が不正です")
            Memo.from_dict(item.get("memo"))
        return items

    def save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix="trash_", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
                json.dump({"format_version": 1, "items": items}, out, ensure_ascii=False, indent=2)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp_name, self.path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def add(self, memo: Memo) -> None:
        items = self.load()
        # An earlier interrupted save may have left the same ID in the trash.
        items = [item for item in items if item["memo"]["id"] != memo.id]
        items.append({"deleted_at": now_text(), "memo": asdict(memo)})
        self.save(items)

    def remove(self, memo_id: str) -> None:
        self.save([item for item in self.load() if item["memo"]["id"] != memo_id])

    def clear(self) -> int:
        """Permanently remove all items in one atomic, validated write."""
        items = self.load()
        if items:
            self.save([])
        return len(items)


class VisibilitySettings:
    """Separate state files keep the v0.2 memos.json format unchanged."""

    MODES = ('normal', 'last', 'all')

    def __init__(self, directory: Path):
        self.path = directory / 'visibility_settings.json'
        self.snapshot_path = directory / 'visibility_snapshot.json'
        self.startup_mode = 'normal'
        self.snapshot: dict[str, bool] | None = None
        self.overrides: set[str] = set()
        self.load()

    @staticmethod
    def _save_json(path: Path, obj: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='memocha_', suffix='.tmp', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as out:
                json.dump(obj, out, ensure_ascii=False, indent=2)
                out.write('\n')
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def load(self) -> None:
        if self.path.exists():
            try:
                obj = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(obj, dict) and obj.get('startup_mode') in self.MODES:
                    self.startup_mode = obj['startup_mode']
            except (ValueError, OSError, UnicodeError):
                pass  # invalid preference => safe normal start
        if self.snapshot_path.exists():
            try:
                obj = json.loads(self.snapshot_path.read_text(encoding='utf-8'))
                flags = obj.get('visible', {})
                changed = obj.get('overrides', [])
                if isinstance(flags, dict) and all(isinstance(k, str) and type(v) is bool
                                                   for k, v in flags.items()) and isinstance(changed, list):
                    self.snapshot = flags
                    self.overrides = {x for x in changed if isinstance(x, str)}
            except (ValueError, OSError, UnicodeError, AttributeError):
                pass

    def set_startup_mode(self, mode: str) -> None:
        if mode not in self.MODES:
            raise ValueError('起動時の表示設定が不正です')
        self._save_json(self.path, {'startup_mode': mode})
        self.startup_mode = mode

    def begin(self, memos: list[Memo]) -> None:
        if self.snapshot is not None:
            return
        snapshot = {m.id: m.visible for m in memos}
        self._save_json(self.snapshot_path, {'visible': snapshot, 'overrides': []})
        self.snapshot = snapshot
        self.overrides = set()

    def mark_override(self, memo_id: str) -> None:
        if self.snapshot is not None and memo_id in self.snapshot:
            changed = set(self.overrides) | {memo_id}
            self._save_json(self.snapshot_path,
                            {'visible': self.snapshot, 'overrides': sorted(changed)})
            self.overrides = changed

    def restore(self, memos: list[Memo]) -> dict[str, bool]:
        if self.snapshot is None:
            return {}
        return {m.id: self.snapshot[m.id] for m in memos
                if m.id in self.snapshot and m.id not in self.overrides}

    def clear(self) -> None:
        if self.snapshot_path.exists():
            self.snapshot_path.unlink()
        self.snapshot = None
        self.overrides.clear()


class MemoWindow(tk.Toplevel):
    """Borderless sticky note with in-note controls and a manual resize corner.

    No Windows title bar: the note itself is the window. A small grip on the
    note can be dragged, while the lower-right corner changes its size.
    """

    MIN_WIDTH = 270
    MIN_HEIGHT = 245
    PAD = 7
    SCROLLBAR_WIDTH = 12  # 96 DPIでの太さ。変更すると両方向に反映する。
    # Windows chroma-key is used only outside the rounded note shape.
    TRANSPARENT = "#FF00FE"
    ALTERNATE_TRANSPARENT = "#FF00FD"

    def _transparent_key(self, bg: str) -> str:
        return self.ALTERNATE_TRANSPARENT if bg == self.TRANSPARENT else self.TRANSPARENT

    def __init__(self, app: "MemoChaApp", memo: Memo):
        super().__init__(app)
        self.app = app
        self.memo = memo
        self._geometry_job: str | None = None
        self._title_trace: str | None = None
        self._initializing = True
        self._drag_origin: tuple[int, int, int, int] | None = None
        self._resize_origin: tuple[int, int, int, int] | None = None
        self._transparency_enabled = False
        self.context: NotePopupMenu | None = None

        self.withdraw()
        self.overrideredirect(True)
        self.title(f"{_development_label()}メモチャ | {memo.title}")
        self.geometry(self._safe_geometry())
        self.protocol("WM_DELETE_WINDOW", self._hide)
        self._make_borderless_surface()
        self._paint_pin()
        self._title_trace = self.title_var.trace_add("write", self._title_changed)
        self.body.bind("<<Modified>>", self._body_modified)
        self.body.edit_modified(False)
        self.bind("<Configure>", self._configured)
        self.bind("<Control-s>", self._force_save)
        self.body.bind("<Control-s>", self._force_save)
        self.bind("<Escape>", lambda _e: self._hide())
        self._initializing = False
        self.deiconify()
        self.update_idletasks()
        # New notes inherit the app-wide temporary mouse-passthrough mode.
        if self.app.mouse_passthrough:
            self.apply_mouse_passthrough(True)

    def destroy(self) -> None:
        # 変数監視はウィジェットの破棄だけでは解除されず、付箋への参照がTcl側に残る。
        if self._title_trace is not None:
            self.title_var.trace_remove("write", self._title_trace)
            self._title_trace = None
        if self._geometry_job is not None:
            self.after_cancel(self._geometry_job)
            self._geometry_job = None
        super().destroy()

    def apply_mouse_passthrough(self, enabled: bool) -> None:
        set_windows_mouse_passthrough(self, enabled)

    def _safe_geometry(self) -> str:
        # Saved geometry stays in 96-DPI logical units across upgrades/PCs.
        scale = self.app.dpi_scale
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(to_device(self.memo.width, scale), max(to_device(self.MIN_WIDTH, scale), screen_w - 20))
        h = min(to_device(self.memo.height, scale), max(to_device(self.MIN_HEIGHT, scale), screen_h - 75))
        x = min(max(to_device(self.memo.x, scale), 0), max(0, screen_w - to_device(110, scale)))
        y = min(max(to_device(self.memo.y, scale), 0), max(0, screen_h - to_device(75, scale)))
        return f"{w}x{h}+{x}+{y}"

    def _make_borderless_surface(self) -> None:
        bg, accent, _ = memo_colors(self.memo.color)
        transparent_key = self._transparent_key(bg)
        # On Windows, this makes the outside of the rounded corners invisible.
        # Other platforms still show a fully usable plain borderless note.
        try:
            if sys.platform == "win32":
                self.attributes("-transparentcolor", transparent_key)
                self.configure(bg=transparent_key)
                self._transparency_enabled = True
        except tk.TclError:
            pass
        canvas_bg = transparent_key if self._transparency_enabled else bg
        self.sheet = tk.Canvas(self, bg=canvas_bg, bd=0, highlightthickness=0)
        self.sheet.pack(fill="both", expand=True)
        self.sheet.bind("<Configure>", self._paint_sheet)
        self.sheet.bind("<Button-1>", self._start_drag)
        self.sheet.bind("<B1-Motion>", self._drag)
        self.sheet.bind("<ButtonRelease-1>", self._finish_drag)

        self.surface = tk.Frame(self.sheet, bg=bg, borderwidth=0)
        self._surface_id = self.sheet.create_window(self.PAD+3, self.PAD+3, anchor="nw", window=self.surface)
        self.header = tk.Frame(self.surface, bg=bg, padx=5, pady=2)
        self.development_label: tk.Label | None = None
        if DEVELOPMENT:
            self.development_label = tk.Label(self.header, text="開発版", bg=bg, font=(FONT_NAME, 9, "bold"))
            self.development_label.pack(side="left", padx=(3, 5))
        self.header.pack(fill="x", pady=(3, 3))
        # No separate title bar. The grip, title and subtle actions live INSIDE the sticky note.
        self.grip = tk.Label(self.header, text="⋮⋮", fg="#8A807B", bg=bg, font=(FONT_NAME, 13), cursor="fleur")
        self.grip.pack(side="left", padx=(0, 6))
        for widget in (self.header, self.grip):
            widget.bind("<Button-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._drag)
            widget.bind("<ButtonRelease-1>", self._finish_drag)
        self.title_var = tk.StringVar(value=self.memo.title)
        self.title_entry = tk.Entry(self.header, textvariable=self.title_var, relief="flat", borderwidth=0,
                                    bg=bg, fg="#333034", insertbackground="#333034",
                                    highlightthickness=0, font=(FONT_NAME, 11, "bold"))
        self.title_entry.pack(side="left", fill="x", expand=True)
        # 軽量な三段階ピン。ボタン操作時のみZオーダーを整える。
        pin_cell = to_device(28, self.app.dpi_scale)
        self.pin_button = tk.Canvas(self.header, width=pin_cell, height=pin_cell, bd=0,
                                    highlightthickness=0, cursor="hand2", bg=bg)
        self.pin_button.pack(side="right", padx=(4, 0))
        self.pin_button.bind("<Button-1>", lambda _event: self._toggle_pin())
        pin_size = to_device(24, self.app.dpi_scale)
        self._pin_images = [pin_photo(self, level, size=pin_size) for level in (0, 1, 2)]
        self._paint_pin()
        self.seam = tk.Frame(self.surface, bg=accent, height=1)
        self.seam.pack(fill="x", padx=6)

        self.body_frame = tk.Frame(self.surface, bg=bg, padx=6, pady=5)
        self.body_frame.pack(fill="both", expand=True)
        self.scroll = ttk.Scrollbar(self.body_frame, orient="vertical")
        self.hscroll = ttk.Scrollbar(self.body_frame, orient="horizontal")
        # 表示を切り替えるたびに本文を再折り返しすると、縦横の判定が振動する。
        # 両端に一定の余白を取り、スクロールバーの表示にかかわらず本文の寸法を保つ。
        gutter = to_device(self.SCROLLBAR_WIDTH, self.app.dpi_scale)
        self.body_frame.rowconfigure(0, weight=1)
        self.body_frame.rowconfigure(1, minsize=gutter)
        self.body_frame.columnconfigure(0, weight=1)
        self.body_frame.columnconfigure(1, minsize=gutter)
        self.body = tk.Text(self.body_frame, wrap="word", relief="flat", borderwidth=0,
                            bg=bg, fg="#24252B", font=(FONT_NAME, BODY_FONT_SIZE), insertbackground="#24252B",
                            padx=1, pady=4, width=1, height=6, undo=True,
                            highlightthickness=0, yscrollcommand=self._update_body_vscroll,
                            xscrollcommand=self.hscroll.set)
        self.body.grid(row=0, column=0, sticky="nsew")
        self.scroll.configure(command=self.body.yview)
        self.hscroll.configure(command=self.body.xview)
        self.body_display = RichTextDisplay(self.body)
        self.body.bind("<Configure>", self._update_body_hscroll)
        self._configure_body_font()
        self.body.insert("1.0", self.memo.body)

        # 最小限のリサイズグリップだけ残す。保存はこれまでどおり自動。
        self.footer = tk.Frame(self.surface, bg=bg, padx=2, pady=0)
        self.footer.pack(fill="x", pady=(0, 1))
        self.color_var = tk.StringVar(value=self.memo.color)
        self.size_grip = tk.Canvas(self.footer, width=17, height=16, bd=0, highlightthickness=0,
                                   bg=bg, cursor="bottom_right_corner")
        self.size_grip.pack(side="right", padx=(0, 1))
        for a in (5, 9, 13):
            self.size_grip.create_line(a, 15, 16, a-1, fill="#867D7A", width=1.3)
        self.size_grip.bind("<Button-1>", self._start_resize)
        self.size_grip.bind("<B1-Motion>", self._resize)
        self.size_grip.bind("<ButtonRelease-1>", self._finish_resize)
        # Right-click brings up a lightweight, custom note menu. No native Tk Menu.
        self._color_swatches = {}  # legacy attribute, not used to render the palette.
        for widget in (self.sheet, self.surface, self.grip, self.header,
                       self.title_entry, self.body, self.body_frame, self.footer):
            widget.bind("<Button-3>", self._show_context)
        self._paint_color_widgets()

    def _flat_button(self, parent: tk.Widget, text: str, command) -> tk.Button:
        bg, accent, foreground = memo_colors(self.memo.color)
        active_foreground = memo_colors(accent)[2] if foreground else "#383239"
        return tk.Button(parent, text=text, command=command, font=(FONT_NAME, 10),
                         fg=foreground or "#5A5054", bg=bg, activebackground=accent,
                         activeforeground=active_foreground,
                         bd=0, relief="flat", cursor="hand2",
                         padx=5, pady=2, highlightthickness=0)

    def _paint_sheet(self, event: tk.Event | None = None) -> None:
        if not self.winfo_exists():
            return
        w = self.sheet.winfo_width()
        h = self.sheet.winfo_height()
        if w < 40 or h < 40:
            return
        self.sheet.delete("card")
        bg, accent, _ = memo_colors(self.memo.color)
        r, k = 9, 2
        # Rounded rectangle made of four exact QUARTER circles, not full ovals.
        # The older full-oval overlap caused irregular edges on three corners.
        # Draw only when the widget is resized or its color changes.
        self.sheet.create_rectangle(k+r, k, w-k-r, h-k, fill=bg, outline='', tags='card')
        self.sheet.create_rectangle(k, k+r, w-k, h-k-r, fill=bg, outline='', tags='card')
        corners = (
            ((k, k, k+2*r, k+2*r), 90),
            ((w-k-2*r, k, w-k, k+2*r), 0),
            ((w-k-2*r, h-k-2*r, w-k, h-k), 270),
            ((k, h-k-2*r, k+2*r, h-k), 180),
        )
        for bbox, start in corners:
            self.sheet.create_arc(*bbox, start=start, extent=90, style='pieslice',
                                  fill=bg, outline='', tags='card')
        # The outline is drawn from the same geometry at every corner.
        self.sheet.create_line(k+r, k, w-k-r, k, fill=accent, width=1, tags='card')
        self.sheet.create_line(w-k, k+r, w-k, h-k-r, fill=accent, width=1, tags='card')
        self.sheet.create_line(k+r, h-k, w-k-r, h-k, fill=accent, width=1, tags='card')
        self.sheet.create_line(k, k+r, k, h-k-r, fill=accent, width=1, tags='card')
        for bbox, start in corners:
            self.sheet.create_arc(*bbox, start=start, extent=90, style='arc',
                                  outline=accent, width=1, tags='card')
        self.sheet.tag_lower("card")
        self.sheet.coords(self._surface_id, self.PAD+3, self.PAD+3)
        self.sheet.itemconfigure(self._surface_id, width=max(1,w-2*(self.PAD+3)), height=max(1,h-2*(self.PAD+3)))

    def _choose_color(self) -> None:
        color = self.color_var.get()
        if color not in COLORS:
            return
        self.memo.color = color
        self._paint_color_widgets()
        self.app.memo_changed(self.memo)

    def _paint_color_widgets(self) -> None:
        bg, accent, foreground = memo_colors(self.memo.color)
        canvas_bg = bg
        if self._transparency_enabled:
            canvas_bg = self._transparent_key(bg)
            if self.sheet.cget("bg") != canvas_bg:
                self.attributes("-transparentcolor", canvas_bg)
                self.configure(bg=canvas_bg)
        for widget in (self.surface, self.header, self.body_frame, self.body, self.footer,
                       self.grip, self.title_entry, self.size_grip):
            widget.configure(bg=bg)
        title_fg = foreground or "#333034"
        body_fg = foreground or "#24252B"
        self.title_entry.configure(fg=title_fg, insertbackground=title_fg)
        if self.development_label is not None:
            # ラベルもタイトルと同じ配色で、付箋の色を変更したときに更新する。
            self.development_label.configure(bg=bg, fg=title_fg)
        self.body.configure(fg=body_fg, insertbackground=body_fg)
        self._paint_body_scrollbars(foreground == "#FFFFFF")
        self._render_body()
        self.grip.configure(fg=foreground or "#8A807B")
        self.size_grip.itemconfigure("all", fill=foreground or "#867D7A")
        self.seam.configure(bg=accent)
        self._paint_pin()
        self.sheet.configure(bg=canvas_bg)
        self._paint_sheet()

    def apply_bridge_update(self) -> None:
        """Refresh visible widgets from the already saved memo without editing geometry."""
        self._initializing = True
        try:
            self.title_var.set(self.memo.title)
            self.title(f"{_development_label()}メモチャ | {self.memo.title}")
            if self.body.get("1.0", "end-1c") != self.memo.body:
                self.body.delete("1.0", tk.END)
                self.body.insert("1.0", self.memo.body)
                self.body.edit_modified(False)
            self.color_var.set(self.memo.color)
            self._paint_color_widgets()
            self._paint_pin()
        finally:
            self._initializing = False

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_origin = (event.x_root, event.y_root, self.winfo_x(), self.winfo_y())

    def _drag(self, event: tk.Event) -> None:
        if not self._drag_origin:
            return
        ax, ay, wx, wy = self._drag_origin
        x, y = wx + event.x_root - ax, wy + event.y_root - ay
        # Keep at least a portion of the note available on-screen.
        x = min(max(x, -self.winfo_width() + to_device(100, self.app.dpi_scale)),
                self.winfo_screenwidth() - to_device(100, self.app.dpi_scale))
        y = min(max(y, 0), self.winfo_screenheight() - to_device(75, self.app.dpi_scale))
        self.geometry(f"+{x}+{y}")

    def _finish_drag(self, _event: tk.Event) -> None:
        if self._drag_origin:
            self._drag_origin = None
            self.update_idletasks()
            self._remember_geometry()

    def _start_resize(self, event: tk.Event) -> None:
        self._resize_origin = (event.x_root, event.y_root, self.winfo_width(), self.winfo_height())

    def _resize(self, event: tk.Event) -> None:
        if not self._resize_origin:
            return
        ax, ay, w, h = self._resize_origin
        w = max(to_device(self.MIN_WIDTH, self.app.dpi_scale),
                min(to_device(1500, self.app.dpi_scale), w + event.x_root - ax))
        h = max(to_device(self.MIN_HEIGHT, self.app.dpi_scale),
                min(to_device(1400, self.app.dpi_scale), h + event.y_root - ay))
        self.geometry(f"{w}x{h}+{self.winfo_x()}+{self.winfo_y()}")

    def _finish_resize(self, _event: tk.Event) -> None:
        if self._resize_origin:
            self._resize_origin = None
            self.update_idletasks()
            self._remember_geometry()

    def _show_context(self, event: tk.Event) -> None:
        if self.context is not None and self.context.winfo_exists():
            self.context.close()
        self.context = NotePopupMenu(
            self, COLORS, self.memo.color, self._apply_menu_color,
            [
                ('管理画面を開く', '▤', self._open_manager),
                ('付箋を隠す', '◌', self._hide),
                ('---', '', lambda: None),
                ('ゴミ箱へ移動…', '▣', self._delete),
            ],
        )
        self.context.show(event.x_root, event.y_root)

    def _apply_menu_color(self, color: str) -> None:
        self.color_var.set(color)
        self._choose_color()

    def _open_manager(self) -> None:
        self.app.show_manager()

    def _delete(self) -> None:
        self.app.delete_memo(self.memo.id)

    def _title_changed(self, *_: object) -> None:
        if self._initializing:
            return
        title = self.title_var.get()[:100]
        if self.memo.title != title:
            self.memo.title = title
            self.title(f"{_development_label()}メモチャ | {title}")
            self.app.memo_changed(self.memo)

    def _body_modified(self, _event: object) -> None:
        if not self.body.edit_modified():
            return
        self.body.edit_modified(False)
        body = self.body.get("1.0", "end-1c")
        self._render_body()
        if self.memo.body != body:
            self.memo.body = body
            self.app.memo_changed(self.memo)

    def _configure_body_font(self) -> None:
        # 自動選択の等幅表示はコード部分だけに適用するので、本文全体の初期書体は標準にする。
        font = self._monospace_font() if self.memo.font_mode == "monospace" else (FONT_NAME, BODY_FONT_SIZE, "normal")
        self.body.configure(font=font)

    def _monospace_font(self) -> tuple[str, int, str]:
        if sys.platform == "win32":
            installed = {name.casefold(): name for name in tkfont.families(root=self)}
            for candidate, weight in WINDOWS_MONOSPACE_FONTS:
                if resolved := installed.get(candidate.casefold()):
                    return resolved, BODY_FONT_SIZE, weight
        # 日本語の候補がなければTkの固定幅書体を使う。
        family = tkfont.nametofont("TkFixedFont", root=self).actual("family")
        return family, BODY_FONT_SIZE, "bold" if sys.platform == "win32" else "normal"

    def _render_body(self) -> None:
        # タグだけを更新する。本文・変更時刻・同期対象のデータには触れない。
        self.body_display.apply(self._monospace_font if self.memo.font_mode == "auto" else None)
        self._update_body_hscroll()

    def _paint_body_scrollbars(self, dark: bool) -> None:
        # 視認性を調整するときは、明・暗それぞれの溝、つまみ、操作中の色を一緒に変更する。
        if dark:
            scheme, trough, thumb, active = "Dark", "#303640", "#AAB3C2", "#E5EAF1"
        else:
            scheme, trough, thumb, active = "Light", "#E8E9ED", "#646A76", "#414856"
        style = ttk.Style(self)
        size = to_device(self.SCROLLBAR_WIDTH, self.app.dpi_scale)
        for bar, orientation in ((self.scroll, "Vertical"), (self.hscroll, "Horizontal")):
            name = f"{scheme}.MemoCha.{orientation}.TScrollbar"
            if str(style.configure(name, "arrowsize")) != str(size):
                style.configure(name, background=thumb, troughcolor=trough, bordercolor=trough,
                                lightcolor=thumb, darkcolor=thumb, arrowcolor=trough,
                                arrowsize=size, borderwidth=0, relief="flat")
                style.map(name, background=[("pressed", active), ("active", active)])
            bar.configure(style=name)

    def _update_body_vscroll(self, first: str, last: str) -> None:
        self.scroll.set(first, last)
        overflow = float(first) > 0 or float(last) < 1
        shown = bool(self.scroll.winfo_manager())
        if overflow and not shown:
            gutter = to_device(self.SCROLLBAR_WIDTH, self.app.dpi_scale)
            self.scroll.place(relx=1, x=-gutter, width=gutter, relheight=1, height=-gutter)
        elif shown and not overflow:
            self.scroll.place_forget()

    def _update_body_hscroll(self, _event: tk.Event | None = None) -> None:
        # 表全体の実測幅で判定し、縦スクロールで表示行が変わっても点滅させない。
        if self.body.winfo_width() <= 1:
            return
        padding = self.body.winfo_pixels(self.body.cget("padx"))
        viewport = self.body.winfo_width() - 2 * padding
        overflow = self.body_display.table_width > max(0, viewport)
        shown = bool(self.hscroll.winfo_manager())
        if overflow and not shown:
            gutter = to_device(self.SCROLLBAR_WIDTH, self.app.dpi_scale)
            self.hscroll.place(rely=1, y=-gutter, height=gutter, relwidth=1, width=-gutter)
        elif shown and not overflow:
            self.hscroll.place_forget()

    def _paint_pin(self) -> None:
        if not hasattr(self, "pin_button"):
            return
        bg, _, _ = memo_colors(self.memo.color)
        self.pin_button.configure(bg=bg)
        self.pin_button.delete("all")
        # Rendered once per window. No redraw timer and no global topmost.
        center = to_device(14, self.app.dpi_scale)
        self.pin_button.create_image(center, center, image=self._pin_images[self.memo.pin_level])
        self.pin_button._tooltip_text = ("OFF", "ON", "TOP")[self.memo.pin_level]

    def _toggle_pin(self) -> None:
        self.memo.pin_level = (self.memo.pin_level + 1) % 3
        self.memo.pinned = self.memo.pin_level > 0
        self._paint_pin()
        self.app.memo_changed(self.memo)
        # Single Z-order adjustment; never a polling loop or -topmost.
        self.app.arrange_pins()

    def _configured(self, event: tk.Event) -> None:
        if self._initializing or event.widget is not self:
            return
        if self._geometry_job:
            self.after_cancel(self._geometry_job)
        self._geometry_job = self.after(350, self._remember_geometry)

    def _remember_geometry(self) -> None:
        self._geometry_job = None
        if not self.winfo_exists() or self.state() == "withdrawn":
            return
        new = tuple(to_logical(v, self.app.dpi_scale) for v in
                    (self.winfo_x(), self.winfo_y(), self.winfo_width(), self.winfo_height()))
        old = (self.memo.x, self.memo.y, self.memo.width, self.memo.height)
        if new != old and new[2] >= self.MIN_WIDTH and new[3] >= self.MIN_HEIGHT:
            self.memo.x, self.memo.y, self.memo.width, self.memo.height = new
            # 位置と大きさは PC 内だけの状態。本文のアップロードを要求しない。
            self.app.request_save(sync=False)

    def capture(self) -> None:
        if self._geometry_job:
            self.after_cancel(self._geometry_job)
            self._geometry_job = None
        if self.winfo_exists():
            self._remember_geometry()
            self.memo.body = self.body.get("1.0", "end-1c")
            self.memo.title = self.title_var.get()[:100]

    def _hide(self) -> None:
        self.app.hide_memo(self.memo.id)

    def _force_save(self, _event: object) -> str:
        self.capture()
        self.app.flush_save()
        return "break"


class MemoChaApp(tk.Tk):
    """Small control panel for managing the desktop sticky note windows."""

    def __init__(self, storage: MemoStorage | None = None, bridge_port: int | None = None):
        if DEVELOPMENT and bridge_port == PRODUCTION_BRIDGE_PORT:
            raise ValueError("8765 は通常使用モード専用です。")
        super().__init__()
        # 画面の瞬間表示（起動時のちらつき）を防ぐ。
        self.withdraw()
        if sys.platform == "win32":
            self.iconbitmap(default=str(APP_ICON))
        self.storage = storage or MemoStorage()
        self.trash = MemoTrash(self.storage.file_path.parent)
        self._trash_dialog: tk.Toplevel | None = None
        self._trash_refresh = None
        self.windows: dict[str, MemoWindow] = {}
        self._save_job: str | None = None
        self._save_needs_sync = False
        self.bridge_inbox = MemoChaInbox(self.storage.file_path.parent)
        self._bridge_server = None
        self._bridge_thread: threading.Thread | None = None
        self._bridge_job: str | None = None
        default_port = DEVELOPMENT_BRIDGE_PORT if DEVELOPMENT else PRODUCTION_BRIDGE_PORT
        self._bridge_port = default_port if bridge_port is None else bridge_port
        self._cloud_receiver: CloudReceiver | None = None
        self._sync_client: MemoSync | None = None
        self._sync_inbox: queue.Queue[RemoteEdit] = queue.Queue()
        self._sync_poll_job: str | None = None
        self._startup_lift_job: str | None = None
        self._startup_display_job: str | None = None
        self.visibility_settings = VisibilitySettings(self.storage.file_path.parent)
        self.title(f"{_development_label()}MemoCha | 管理  v{VERSION}")
        # Give high-DPI glyphs adequate space without enlarging saved note data.
        self.dpi_scale = display_scale(self)
        sc = self.dpi_scale
        self.geometry(f"{to_device(875, sc)}x{to_device(610, sc)}+{to_device(390, sc)}+{to_device(95, sc)}")
        self.minsize(to_device(785, sc), to_device(505, sc))
        self.configure(bg=UI_BG)
        # ×でアプリ終了ではなく管理画面だけを閉じる。
        self.protocol("WM_DELETE_WINDOW", self.hide_manager)
        self._tray_icon = None
        self._tray_thread: threading.Thread | None = None
        self._tray_stop_requested = threading.Event()
        self._tray_error: str | None = None
        self._tray_available = False
        # Intentionally session-only: on every launch notes are interactive.
        self.mouse_passthrough = False
        self._tray_commands: queue.Queue[str] = queue.Queue()
        self._tray_poll_job: str | None = None
        self._prepare_style()
        self._first_launch = not self.storage.file_path.exists()
        try:
            self.storage.load()
        except (ValueError, OSError, UnicodeError, json.JSONDecodeError) as exc:
            messagebox.showerror(
                "メモを読み込めません",
                "保存データの読み込みに失敗しました。既存ファイルは上書きしません。\n\n"
                f"ファイル：{self.storage.file_path}\n\n詳細：{exc}",
                parent=self,
            )
            self.destroy()
            return
        # On startup, the default is to restore the pre-bulk mixed visibility.
        # New notes and explicit per-note changes made during bulk mode are retained.
        try:
            self._apply_startup_visibility()
        except OSError as exc:
            messagebox.showwarning('表示状態の復元', f'表示状態を復元できませんでした。\n{exc}', parent=self)
        self._create_ui()
        if self._first_launch and not self.storage.memos:
            self.add_memo(
                title="メモチャへようこそ", body=(
                    "こんにちは！ メモチャです。\n\n"
                    "この付箋の本文をクリックして編集できます。\n"
                    "・付箋左上の『⋮⋮』をドラッグして移動\n"
                    "・右下の斜線をドラッグしてサイズ変更\n"
                    "・右クリック →『隠す』で一時的に非表示\n"
                    "・右クリック →『管理画面を開く』で付箋を管理します\n"
                    "・システムトレイからも管理画面を開けます\n\n"
                    "編集内容や位置は自動保存されます。\n\n"
                    "※ クラウド連携を利用するには別途中継サーバーの設定が必要です。"
                ),
            )
        else:
            self.refresh_list()
        # Synchronize first, then paint note windows; no initial flash of stale trash.
        # A short deadline preserves offline startup without blocking Tk.
        self._startup_display_done = False
        self._startup_started = time.monotonic()
        self._start_bridge()
        self._start_cloud_receiver()
        self._start_sync_client()
        self._sync_poll_job = self.after(250, self._poll_sync_edits)
        self._startup_display_job = self.after(100, self._await_startup_sync)
        self._start_tray()
        # 通常は管理画面を開かず、付箋だけを表示する。
        # トレイの起動に失敗した場合は、操作経路がなくならないよう管理画面を表示。
        if self._tray_available:
            self.withdraw()
        else:
            self.show_manager()

    def _await_startup_sync(self) -> None:
        self._startup_display_job = None
        if self._startup_display_done or not self.winfo_exists():
            return
        # Never touch remote state from Tk: the background worker owns HTTPS.
        client = self._sync_client
        ready = (client is None or client.initial_cycle_done.is_set() or
                 time.monotonic() - self._startup_started >= 4.0)
        if not ready:
            self._startup_display_job = self.after(100, self._await_startup_sync)
            return
        # The periodic queue poll has acknowledged any completed pull first.
        self._startup_display_done = True
        for memo in list(self.storage.memos):
            if memo.visible:
                self._show_window(memo)
        self.arrange_pins()

    def arrange_pins(self) -> None:
        """One-shot stacking, no periodic Z-order work and no topmost windows."""
        for level in (0, 1, 2):
            for memo in self.storage.memos:
                if memo.pin_level == level and memo.visible:
                    win = self.windows.get(memo.id)
                    if win is not None and win.winfo_exists():
                        win.lift()

    def show_manager(self) -> None:
        """Raise the manager above notes once when explicitly opened.

        An overrideredirect note has a different Windows stacking behavior
        from an ordinary root window. The short foreground elevation below
        is event driven; it does not leave the manager permanently topmost.
        """
        self.deiconify()
        self.update_idletasks()
        self.lift()
        if sys.platform == 'win32':
            try:
                # Tk itself owns the HWND and handles 64-bit pointers safely.
                # A brief raise is used only when "Open management" is invoked.
                self.attributes('-topmost', True)
                self.lift()
                self.attributes('-topmost', False)
            except tk.TclError:
                pass
        # Keep any open modal settings page in front of the manager.
        modal = self.grab_current()
        if isinstance(modal, ModernDialog) and modal.winfo_exists() and modal.state() == 'normal':
            try:
                modal.lift(self)
                modal.focus_force()
            except tk.TclError:
                pass
        else:
            self.lift()
            self.focus_force()

    def hide_manager(self) -> None:
        """管理画面のみ閉じる。付箋とローカル受信は動作を継続。"""
        if self._tray_available or any(m.visible for m in self.storage.memos):
            self.withdraw()
        else:
            # トレイ未導入の場合は、管理画面を閉じると戻れなくなるケースがある。
            # 安全のため管理画面を残しておく。
            self.show_manager()

    def _drain_tray_commands(self) -> None:
        if self._tray_poll_job is not None:
            self.after_cancel(self._tray_poll_job)
            self._tray_poll_job = None
        try:
            while True:
                command = self._tray_commands.get_nowait()
                if command == "open":
                    self.show_manager()
                elif command == "new":
                    self.add_memo()
                elif command == "toggle_passthrough":
                    self.toggle_mouse_passthrough()
                elif command == "tray_ready" and self._tray_icon is not None:
                    # ICO 変換は Tk スレッドで行う。終了済みの Tk を別スレッドの
                    # ガベージコレクションが回収するきっかけを作らない。
                    try:
                        self._tray_icon.visible = True
                    except Exception as exc:
                        self._tray_error = f"トレイ表示失敗: {type(exc).__name__}"
                        self._tray_available = False
                        self.show_manager()
                elif command == "quit":
                    self.close_app()
                    return
                elif command == "tray_failed":
                    self._tray_available = False
                    self.show_manager()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._tray_poll_job = self.after(100, self._drain_tray_commands)

    def toggle_mouse_passthrough(self) -> None:
        """Toggle click-through on all visible notes; tray stays interactive."""
        target = not self.mouse_passthrough
        changed: list[MemoWindow] = []
        try:
            for win in list(self.windows.values()):
                if win.winfo_exists():
                    win.apply_mouse_passthrough(target)
                    changed.append(win)
        except (OSError, RuntimeError) as exc:
            for win in reversed(changed):
                try:
                    if win.winfo_exists():
                        win.apply_mouse_passthrough(self.mouse_passthrough)
                except (OSError, RuntimeError):
                    pass
            messagebox.showerror("クリック透過", f"切り替えに失敗しました。\n{exc}", parent=self)
            return
        self.mouse_passthrough = target
        # pystray's checked state is queried again upon opening the menu.
        if self._tray_icon is not None:
            try:
                self._tray_icon.update_menu()
            except Exception:
                pass

    def _start_tray(self) -> None:
        """Windows通知領域へアイコンを出す。Tk操作は必ずメインスレッドへ。"""
        if sys.platform != "win32":
            self._tray_error = "通知領域はWindows版で有効です"
            return
        try:
            import pystray
            from PIL import Image
        except ImportError:
            self._tray_error = "pystray と Pillow が必要です"
            return
        try:
            with Image.open(APP_ICON) as icon:
                # pystray が別スレッドで使う前に、ICO から画素を読み込む。
                icon_image = icon.ico.getimage((32, 32)).copy()
            def open_callback(_icon, _item):
                self._tray_commands.put("open")
            def new_callback(_icon, _item):
                self._tray_commands.put("new")
            def toggle_passthrough_callback(_icon, _item):
                self._tray_commands.put("toggle_passthrough")
            def quit_callback(_icon, _item):
                self._tray_commands.put("quit")
            tray_icon = pystray.Icon(
                "MemoCha", icon_image, f"{_development_label()}メモチャ",
                menu=pystray.Menu(
                    pystray.MenuItem("管理画面を開く", open_callback, default=True),
                    pystray.MenuItem("新しい付箋", new_callback),
                    pystray.MenuItem(
                        "クリック透過（付箋を操作不可）",
                        toggle_passthrough_callback,
                        checked=lambda _item: self.mouse_passthrough,
                    ),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("終了", quit_callback),
                ),
            )
            self._tray_icon = tray_icon
            def tray_setup(icon) -> None:
                # 起動直後に終了しても、準備完了を待たずに残ったトレイを閉じる。
                if self._tray_stop_requested.is_set():
                    icon.stop()
                else:
                    self._tray_commands.put("tray_ready")
            # Windowsではpystray.run()を専用スレッドで実行できる。
            def tray_main() -> None:
                try:
                    tray_icon.run(setup=tray_setup)
                except Exception as exc:
                    self._tray_error = f"トレイ実行失敗: {type(exc).__name__}: {exc}"
                    self._tray_commands.put("tray_failed")
            self._tray_thread = threading.Thread(
                target=tray_main, name="MemoCha-system-tray", daemon=True)
            self._tray_thread.start()
            self._tray_available = True
            self._tray_poll_job = self.after(100, self._drain_tray_commands)
        except Exception as exc:
            self._tray_error = f"トレイ初期化失敗: {type(exc).__name__}: {exc}"
            self._tray_available = False
            self._tray_icon = None

    def _apply_startup_visibility(self) -> None:
        state = self.visibility_settings
        if state.startup_mode == 'all':
            for memo in self.storage.memos:
                memo.visible = True
            self.storage.save()
            state.clear()
        elif state.startup_mode == 'normal' and state.snapshot is not None:
            original = state.restore(self.storage.memos)
            for memo in self.storage.memos:
                if memo.id in original:
                    memo.visible = original[memo.id]
            self.storage.save()
            state.clear()
        # 'last' keeps the pending operation and its rollback button.

    def _start_sync_client(self) -> None:
        """Start outbound sync only when separately opted in."""
        if DEVELOPMENT:
            return
        try:
            options = load_sync_settings(self.bridge_inbox.directory)
            if options['enabled']:
                self._sync_client = MemoSync(self.bridge_inbox.directory, incoming=self._sync_inbox)
                self._sync_client.start()
        except (ValueError, OSError, CloudConfigError):
            self._sync_client = None

    def _poll_sync_edits(self) -> None:
        """Apply cloud edits on Tk main thread; never in a network worker."""
        self._sync_poll_job = None
        try:
            while True:
                edit = self._sync_inbox.get_nowait()
                try:
                    if edit.owner is not self._sync_client or edit.owner._stop.is_set():
                        edit.error = '同期設定の変更により取り込みを中止しました'
                        continue
                    if isinstance(edit, RemoteCreate):
                        # Flush any other notes currently being edited before
                        # saving a freshly imported cloud memo.
                        for open_win in list(self.windows.values()):
                            if open_win.winfo_exists():
                                open_win.capture()
                        apply_remote_create_to_storage(self.storage, self.bridge_inbox.directory, edit)
                        if edit.created:
                            memo = self.storage.find(edit.memo_id)
                            if self._startup_display_done and memo is not None and memo.visible:
                                self._show_window(memo)
                        self.refresh_list()
                        edit.accepted = True
                        continue
                    if isinstance(edit, RemoteTrash):
                        win = self.windows.get(edit.memo_id)
                        if win is not None and win.winfo_exists():
                            win.capture()
                        apply_remote_trash_to_storage(self.storage, self.trash, self.bridge_inbox.directory, edit)
                        self.windows.pop(edit.memo_id, None)
                        if win is not None and win.winfo_exists():
                            win.destroy()
                        self.refresh_list()
                        if self._trash_dialog is not None and self._trash_dialog.winfo_exists() and self._trash_refresh:
                            self._trash_refresh()
                        edit.accepted = True
                        continue
                    if isinstance(edit, RemoteRestore):
                        apply_remote_restore_to_storage(self.storage, self.trash, self.bridge_inbox.directory, edit)
                        memo = self.storage.find(edit.memo_id)
                        if self._startup_display_done and edit.restored and memo is not None and memo.visible:
                            self._show_window(memo)
                        self.refresh_list()
                        if self._trash_dialog is not None and self._trash_dialog.winfo_exists() and self._trash_refresh:
                            self._trash_refresh()
                        edit.accepted = True
                        continue
                    memo = self.storage.find(edit.memo_id)
                    win = self.windows.get(edit.memo_id)
                    if memo is None:
                        edit.error = 'PC側で付箋が削除されています'
                        continue
                    # Capture any edits still inside widgets before checking the
                    # known fingerprint. Do not overwrite unsaved typing.
                    if win is not None and win.winfo_exists():
                        win.capture()
                    # 受信に失敗しても未保存の編集を維持する。成功時も別の付箋の
                    # 編集が送信待ちなら、受信側の保存でその送信要求を取り消さない。
                    apply_remote_to_storage(self.storage, self.bridge_inbox.directory, edit)
                    if self._save_job is not None and not self._save_needs_sync:
                        self.after_cancel(self._save_job)
                        self._save_job = None
                    if win is not None and win.winfo_exists():
                        win.apply_bridge_update()
                    self.refresh_list()
                    if self._startup_display_done:
                        self.arrange_pins()
                    edit.accepted = True
                except (OSError, ValueError, RuntimeError, KeyError, TypeError, tk.TclError) as exc:
                    edit.error = f'{type(exc).__name__}: {str(exc)[:120]}'
                finally:
                    edit.done.set()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self._sync_poll_job = self.after(250, self._poll_sync_edits)

    def open_sync_settings(self, parent: tk.Misc | None = None) -> None:
        """PC ⇄ cloud synchronization, in a single well-labelled advanced view."""
        if DEVELOPMENT:
            messagebox.showinfo("MemoCha 開発版", "クラウド接続は無効です。", parent=parent or self)
            return
        previous = parent if isinstance(parent, ModernDialog) else None
        dialog = ModernDialog(self, 'データ同期',
                              'PCとスマホの付箋を安全にやり取りします', 650, 640,
                              return_to=previous)
        root = dialog.body
        try:
            settings = load_sync_settings(self.bridge_inbox.directory)
        except (OSError, ValueError, CloudConfigError) as exc:
            messagebox.showerror('データ同期', str(exc), parent=dialog)
            dialog.close()
            return
        enabled = tk.BooleanVar(value=settings['enabled'])
        receive_enabled = tk.BooleanVar(value=settings.get('receive_enabled', False))
        url = tk.StringVar(value=settings['server_url'])
        token = tk.StringVar(value=settings['token'])

        footer = dialog.footer()
        ui_action_button(footer, 'キャンセル', dialog.close).pack(side='right', padx=(8,0))
        def apply() -> None:
            try:
                save_sync_settings(self.bridge_inbox.directory, enabled=enabled.get(),
                                   server_url=url.get(), token=token.get(),
                                   receive_enabled=receive_enabled.get())
                if self._sync_client is not None:
                    self._sync_client.stop()
                    self._sync_client = None
                self._start_sync_client()
            except (OSError, ValueError, CloudConfigError) as exc:
                messagebox.showerror('データ同期', str(exc), parent=dialog)
                return
            dialog.close()
        ui_action_button(footer, '設定を保存', apply, primary=True).pack(side='right')

        switches = ui_section(root, '同期の方向', '必要な方向だけを有効にできます。変更は「設定を保存」で反映します。')
        switches.pack(fill='x', pady=(0,12))
        ToggleRow(switches,'PC → クラウドに送信',enabled,
                  'Windows版で作成・編集・削除した付箋を同期します。').pack(fill='x', pady=(3,9))
        ToggleRow(switches,'クラウド → PCで受信',receive_enabled,
                  'スマホ・ChatGPT側の変更や削除を受け取ります。').pack(fill='x')

        destination = ui_section(root, '接続先', '同期用WorkerのURLと認証キーを設定します。')
        destination.pack(fill='x', pady=(0,12))
        tk.Label(destination, text='Worker URL（/mcp は付けません）', bg=UI_CARD, fg=UI_MUTED,
                 font=(FONT_NAME,10)).pack(anchor='w')
        ui_field(destination,url).pack(fill='x', ipady=6, pady=(3,10))
        tk.Label(destination, text='同期専用キー（MEMOCHA_SYNC_TOKEN）',bg=UI_CARD,fg=UI_MUTED,
                 font=(FONT_NAME,10)).pack(anchor='w')
        ui_field(destination,token,secret=True).pack(fill='x',ipady=6,pady=(3,0))
        if self._sync_client is None:
            state = '同期は現在停止しています'
        elif self._sync_client.last_error:
            state = '同期エラー：' + self._sync_client.last_error
        else:
            state = (f'起動後の同期：送信 {self._sync_client.uploaded} 件 / '
                     f'受信 {self._sync_client.received} 件')
        tk.Label(root, text=state, bg=UI_BG, fg=UI_MUTED, font=(FONT_NAME,10),
                 wraplength=570,justify='left').pack(anchor='w')
        tk.Label(root, text='同時編集時は競合を検出し、自動上書きを避けます。',
                 bg=UI_BG,fg=UI_MUTED,font=(FONT_NAME,10)).pack(anchor='w',pady=(3,0))

    def _start_cloud_receiver(self) -> None:
        """Only start cloud polling when the user configured a secure relay."""
        if DEVELOPMENT:
            return
        try:
            config = load_cloud_config(self.bridge_inbox.directory)
            if config is not None:
                self._cloud_receiver = CloudReceiver(self.bridge_inbox, config)
                self._cloud_receiver.start()
        except CloudConfigError:
            # Invalid cloud configuration must not prevent local notes from opening.
            self._cloud_receiver = None

    def _start_bridge(self) -> None:
        """Start the loopback API on a daemon thread; never touch Tk from it."""
        try:
            token = load_or_create_token(self.bridge_inbox.directory)
            server = make_server(self.bridge_inbox, token, port=self._bridge_port)
            server.daemon_threads = True
            self._bridge_server = server
            self._bridge_thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.2},
                name="MemoCha-local-receiver", daemon=True,
            )
            self._bridge_thread.start()
            self.bridge_status.configure(text=f"連携待受中 : {server.server_port}")
        except (OSError, RuntimeError, ValueError) as exc:
            # The app still runs if the receiver port is in use or disabled.
            self.bridge_status.configure(text=f"連携受信不可（{type(exc).__name__}）")
        self._bridge_job = self.after(700, self._poll_bridge)

    def _poll_bridge(self) -> None:
        """Apply queued commands on Tk's main thread, not the HTTP worker."""
        self._bridge_job = None
        try:
            processed = self.bridge_inbox.process_pending(self._apply_bridge_command, limit=10)
            if processed:
                self.bridge_status.configure(text=f"連携反映済み : {processed}件")
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, tk.TclError) as exc:
            self.bridge_status.configure(text=f"連携エラー : {type(exc).__name__}")
        if self.winfo_exists():
            self._bridge_job = self.after(700, self._poll_bridge)

    def _apply_bridge_command(self, command: dict) -> None:
        # Capture pending keyboard edits before changing the storage model.
        for win in list(self.windows.values()):
            if win.winfo_exists():
                win.capture()
        memo, is_new = apply_bridge_upsert(self.storage, command)
        if is_new or memo.visible:
            win = self.windows.get(memo.id)
            if win is not None and win.winfo_exists():
                win.apply_bridge_update()
                win.lift()
            else:
                self._show_window(memo)
        # Existing hidden notes stay hidden: honor the user's visibility choice.
        self.refresh_list()
        if self.tree.exists(memo.id):
            self.tree.selection_set(memo.id)

    def _prepare_style(self) -> None:
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TButton", font=(FONT_NAME, 10), padding=(12, 8),
                        background=UI_CARD, foreground=UI_INK,
                        borderwidth=1, relief='flat')
        style.map('TButton', background=[('active',UI_SURFACE_ALT),('disabled',UI_SURFACE_ALT)],
                  foreground=[('disabled',UI_MUTED)])
        style.configure("TCheckbutton", font=(FONT_NAME, 10), background=UI_CARD, foreground=UI_INK)
        style.configure("Treeview", font=(FONT_NAME, 10), rowheight=34, background=UI_CARD, foreground=UI_INK, fieldbackground=UI_CARD, borderwidth=0)
        style.map("Treeview", background=[("selected", UI_SELECTION)], foreground=[("selected", UI_INK)])
        style.configure("Treeview.Heading", font=(FONT_NAME, 10, "bold"), background=UI_SURFACE_ALT, foreground=UI_INK, relief="flat")
        style.configure("TCombobox", font=(FONT_NAME, 10))
        style.configure("Accent.TButton", font=(FONT_NAME, 10, "bold"), foreground="#FFFFFF", background=UI_BLUE, borderwidth=0)
        style.map("Accent.TButton", background=[("active", UI_SURFACE_ALT)])

    def _create_ui(self) -> None:
        header = tk.Frame(self, bg=UI_NAVY, padx=20, pady=14)
        header.pack(fill="x")
        heading = tk.Label(header, text="MemoCha  /  管理", font=(FONT_NAME, 19, "bold"), fg="#FFFFFF", bg=UI_NAVY)
        try:
            from PIL import Image, ImageTk
        except ImportError:
            pass
        else:
            with Image.open(APP_ICON) as icon:
                size = 48 if self.dpi_scale >= 1.5 else 32
                self._header_icon = ImageTk.PhotoImage(icon.ico.getimage((size, size)), master=self)
            heading.configure(image=self._header_icon, compound="left", text="  MemoCha  /  管理")
        heading.pack(anchor="w")
        tk.Label(
            header, text="AI連携デスクトップメモ  |  ローカル受信で付箋を自動作成・更新", font=(FONT_NAME, 10),
            fg=UI_MUTED, bg=UI_NAVY,
        ).pack(anchor="w")
        main = tk.Frame(self, bg=UI_BG, padx=18, pady=15)
        main.pack(fill="both", expand=True)
        side = tk.Frame(main, bg=UI_BG, width=240)
        side.pack(side="left", fill="y", padx=(0, 16))
        side.pack_propagate(False)
        ttk.Button(side, text="＋ 新しい付箋", style="Accent.TButton", command=self.add_memo).pack(fill="x", pady=4)
        self.bulk_frame = tk.Frame(side, bg=UI_BG)
        self.bulk_frame.pack(fill="x", pady=(16, 4))
        self.all_show_button = ttk.Button(self.bulk_frame, text="すべて表示", command=self.show_all)
        self.all_hide_button = ttk.Button(self.bulk_frame, text="すべて隠す", command=self.hide_all)
        self.all_restore_button = ttk.Button(self.bulk_frame, text="元に戻す", command=self.restore_visibility)
        self.all_visibility_button = self.all_restore_button  # legacy attribute for external observers
        self._bulk_display_state = None
        ttk.Button(side, text="設定", command=self.open_settings).pack(fill="x", pady=(6, 4))

        right = tk.Frame(main, bg=UI_BG)
        right.pack(side="right", fill="both", expand=True)
        tk.Label(
            right, text="メモ一覧", font=(FONT_NAME, 13, "bold"),
            fg=UI_INK, bg=UI_BG,
        ).pack(anchor="w", pady=(0, 7))
        listing = tk.Frame(right, bg=UI_BG)
        listing.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(listing, columns=("title", "status", "updated"), show="headings", height=7, selectmode="browse")
        self.tree.heading("title", text="タイトル")
        self.tree.heading("status", text="状態")
        self.tree.heading("updated", text="更新日時")
        self.tree.column("title", minwidth=160, width=210, stretch=True)
        self.tree.column("status", minwidth=65, width=86, stretch=False, anchor="center")
        self.tree.column("updated", minwidth=95, width=124, stretch=False, anchor="center")
        self.tree.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Double-1>", lambda _: self.edit_selected())
        self.tree.bind("<Return>", lambda _: self.edit_selected())
        self.tree.bind("<<TreeviewSelect>>", lambda _: self._refresh_action_buttons())
        toolbar = tk.Frame(right, bg=UI_BG)
        toolbar.pack(fill="x", pady=(10, 0))
        self.visibility_button = ttk.Button(toolbar, text="表示", command=self.toggle_selected_visibility)
        self.visibility_button.pack(side="left", padx=(0, 5))
        self.edit_button = ttk.Button(toolbar, text="編集", command=self.edit_selected)
        self.edit_button.pack(side="left", padx=(0, 5))
        self.details_button = ttk.Button(toolbar, text="詳細設定", command=self.open_note_details)
        self.details_button.pack(side="left", padx=(0, 5))
        self.delete_button = ttk.Button(toolbar, text="削除", command=self.delete_selected)
        self.delete_button.pack(side="left")
        ttk.Button(toolbar, text="ゴミ箱", command=self.open_trash).pack(side="left", padx=(12, 0))
        self.count_label = tk.Label(right, text="", font=(FONT_NAME, 10), fg=UI_MUTED, bg=UI_BG)
        self.count_label.pack(anchor="w", pady=(9, 0))

        bottom = tk.Frame(self, bg=UI_CARD, padx=18, pady=9)
        bottom.pack(fill="x")
        self.save_status = tk.Label(
            bottom, text="保存先：" + str(self.storage.file_path.parent), font=(FONT_NAME, 10),
            fg=UI_MUTED, bg=UI_CARD, anchor="w",
        )
        self.save_status.pack(side="left", fill="x", expand=True)
        ttk.Button(bottom, text="保存先を開く", command=self.open_folder).pack(side="right")
        self.bridge_status = tk.Label(bottom, text="連携 : 初期化中", font=(FONT_NAME, 10),
                                      fg=UI_MUTED, bg=UI_CARD)
        self.bridge_status.pack(side="right", padx=(8, 12))

    def open_note_details(self) -> None:
        memo_id = self._selected_id()
        memo = self.storage.find(memo_id) if memo_id else None
        if memo is None:
            return
        dialog = ModernDialog(self, "付箋の詳細設定", "選択した付箋の本文表示を設定します。", 560, 350)
        choice = tk.StringVar(master=dialog, value=memo.font_mode)
        settings = ui_section(dialog.body, "本文フォント",
                              "自動選択では、メモの内容に応じて適切なフォントで表示します。")
        settings.pack(fill="x")
        for mode, label in BODY_FONT_MODES:
            ChoiceRow(settings, label, choice, mode).pack(fill="x", pady=1)

        def save_details() -> None:
            current = self.storage.find(memo.id)
            if current is None or self.set_note_font_mode(current, choice.get()):
                dialog.close()

        footer = dialog.footer()
        ui_action_button(footer, "キャンセル", dialog.close).pack(side="right", padx=(8, 0))
        ui_action_button(footer, "設定を保存", save_details, primary=True).pack(side="right")

    def set_note_font_mode(self, memo: Memo, mode: str) -> bool:
        previous = memo.font_mode
        if previous == mode:
            return True
        # PC側の表示設定だけを保存し、本文・更新日時・クラウド同期には触れない。
        memo.font_mode = mode
        if not self.save_local():
            memo.font_mode = previous
            return False
        win = self.windows.get(memo.id)
        if win is not None and win.winfo_exists():
            win._configure_body_font()
            win._render_body()
        return True

    def open_settings(self) -> None:
        """Main settings: frequent choices above, network details one level below."""
        dialog = ModernDialog(self, '設定', '表示と起動を調整します。高度な通信設定は下の項目へ。', 670, 670)
        body = dialog.body
        choice = tk.StringVar(value=self.visibility_settings.startup_mode)
        autostart_var = tk.BooleanVar(value=False)
        autostart_error = None
        if sys.platform == 'win32':
            try:
                autostart_var.set(not DEVELOPMENT and autostart_enabled())
            except OSError as exc:
                autostart_error = str(exc)

        footer = dialog.footer()
        ui_action_button(footer,'キャンセル',dialog.close).pack(side='right',padx=(8,0))
        def save_settings() -> None:
            try:
                self.visibility_settings.set_startup_mode(choice.get())
                if sys.platform == 'win32' and not DEVELOPMENT and autostart_error is None:
                    set_autostart(autostart_var.get())
            except (OSError,ValueError) as exc:
                messagebox.showerror('設定を保存できません', str(exc), parent=dialog)
                return
            dialog.close()
        ui_action_button(footer,'設定を保存',save_settings,primary=True).pack(side='right')

        startup = ui_section(body, '付箋の表示', 'アプリの起動時に表示する付箋を選択します。')
        startup.pack(fill='x',pady=(0,12))
        for label, mode in (
            ('前回の一括操作を解除して表示（推奨）', 'normal'),
            ('終了時に表示していた付箋だけを表示', 'last'),
            ('すべての付箋を表示', 'all'),
        ):
            ChoiceRow(startup,label,choice,mode).pack(fill='x',pady=1)

        system = ui_section(body,'Windowsでの起動')
        system.pack(fill='x',pady=(0,12))
        row = ToggleRow(system,'Windowsサインイン時に自動起動',autostart_var,
                        autostart_error or '自分のアカウントだけに適用されます。')
        row.pack(fill='x',pady=(5,1))
        if sys.platform != 'win32' or DEVELOPMENT or autostart_error is not None:
            row.disabled = True
            row.switch.configure(cursor='arrow')

        links = ui_section(body,'クラウド・連携','接続情報や詳細設定は必要なときだけ開けます。')
        links.pack(fill='x',pady=(0,9))
        first = tk.Frame(links,bg=UI_CARD)
        first.pack(fill='x',pady=(1,7))
        text = tk.Frame(first,bg=UI_CARD)
        text.pack(side='left',fill='x',expand=True)
        tk.Label(text,text='データ同期',bg=UI_CARD,fg=UI_INK,font=(FONT_NAME,10,'bold')).pack(anchor='w')
        tk.Label(text,text='PCとスマホの変更を送受信',bg=UI_CARD,fg=UI_MUTED,font=(FONT_NAME,10)).pack(anchor='w')
        ui_action_button(first,'設定を開く  ›',lambda:self.open_sync_settings(dialog)).pack(side='right')
        tk.Frame(links,bg=UI_BORDER,height=1).pack(fill='x',pady=(0,7))
        second = tk.Frame(links,bg=UI_CARD)
        second.pack(fill='x',pady=(1,2))
        text2 = tk.Frame(second,bg=UI_CARD)
        text2.pack(side='left',fill='x',expand=True)
        tk.Label(text2,text='外部メモ受信（詳細）',bg=UI_CARD,fg=UI_INK,font=(FONT_NAME,10,'bold')).pack(anchor='w')
        tk.Label(text2,text='別の連携経路からの受信設定',bg=UI_CARD,fg=UI_MUTED,font=(FONT_NAME,10)).pack(anchor='w')
        ui_action_button(second,'設定を開く  ›',lambda:self.open_receiver_settings(dialog)).pack(side='right')

    def open_receiver_settings(self, parent: tk.Misc | None = None) -> None:
        """Optional external receiver settings, kept separate from normal sync."""
        if DEVELOPMENT:
            messagebox.showinfo("MemoCha 開発版", "クラウド接続は無効です。", parent=parent or self)
            return
        previous = parent if isinstance(parent, ModernDialog) else None
        dialog = ModernDialog(self, '外部メモ受信',
                              '外部サービスからの受信が必要な場合のみ設定します', 650, 590,
                              return_to=previous)
        body = dialog.body
        try:
            config = load_cloud_settings(self.bridge_inbox.directory)
            load_error = None
        except CloudConfigError as exc:
            config = {'enabled':False,'server_url':'','receive_token':''}
            load_error = str(exc)
        enabled = tk.BooleanVar(value=config['enabled'])
        url_var = tk.StringVar(value=config['server_url'])
        token_var = tk.StringVar(value=config['receive_token'])
        status_var = tk.StringVar(value=load_error or '接続テストで状態を確認できます。')

        footer = dialog.footer()
        ui_action_button(footer,'キャンセル',dialog.close).pack(side='right',padx=(8,0))
        def save_receiver() -> None:
            try:
                save_cloud_settings(self.bridge_inbox.directory, enabled=enabled.get(),
                                    server_url=url_var.get(),receive_token=token_var.get())
                if self._cloud_receiver is not None:
                    self._cloud_receiver.stop()
                    self._cloud_receiver=None
                self._start_cloud_receiver()
            except (OSError,CloudConfigError) as exc:
                messagebox.showerror('外部メモ受信',str(exc),parent=dialog)
                return
            dialog.close()
        ui_action_button(footer,'設定を保存',save_receiver,primary=True).pack(side='right')

        switches=ui_section(body,'外部からの受信','標準のPC⇄スマホ同期とは別の受信経路です。')
        switches.pack(fill='x',pady=(0,12))
        ToggleRow(switches,'外部メモ受信を有効にする',enabled,
                  '利用しない場合はOFFのままで問題ありません。').pack(fill='x',pady=(3,1))

        settings=ui_section(body,'接続情報','通信先の情報を確認してから保存してください。')
        settings.pack(fill='x',pady=(0,12))
        tk.Label(settings,text='接続先URL（Cloudflare Worker）',bg=UI_CARD,fg=UI_MUTED,
                 font=(FONT_NAME,10)).pack(anchor='w')
        ui_field(settings,url_var).pack(fill='x',ipady=6,pady=(3,10))
        tk.Label(settings,text='受信用認証キー（MEMOCHA_CLIENT_TOKEN）',bg=UI_CARD,fg=UI_MUTED,
                 font=(FONT_NAME,10)).pack(anchor='w')
        ui_field(settings,token_var,secret=True).pack(fill='x',ipady=6,pady=(3,9))
        tk.Label(settings,text='認証キーはWindows側で暗号化して保存されます。',
                 bg=UI_CARD,fg=UI_MUTED,font=(FONT_NAME,10)).pack(anchor='w')

        checker=tk.Frame(body,bg=UI_BG)
        checker.pack(fill='x')
        tk.Label(checker,textvariable=status_var,bg=UI_BG,fg=UI_MUTED,
                 wraplength=430,justify='left',font=(FONT_NAME,10)).pack(side='left',fill='x',expand=True)

        def test_connection() -> None:
            try:
                from memocha_cloud import _validate_url, _validate_token
                test_config = {'server_url':_validate_url(url_var.get().strip()),
                               'receive_token':_validate_token(token_var.get())}
            except CloudConfigError as exc:
                messagebox.showerror('入力内容の確認',str(exc),parent=dialog)
                return
            test_button.configure(state='disabled')
            status_var.set('接続を確認しています…')
            result_queue: queue.Queue[tuple[bool,str]]=queue.Queue()
            def background() -> None:
                try:
                    receiver=CloudReceiver(self.bridge_inbox,test_config)
                    reply=receiver._request('GET','/v1/notes/pending?limit=1')
                    if not isinstance(reply.get('items'),list):
                        raise ValueError('応答形式が不正です')
                    result_queue.put((True,'接続成功：認証と受信APIを確認しました（読み取りのみ）。'))
                except Exception as exc:
                    from urllib.error import HTTPError
                    message=(f'HTTP {exc.code}' if isinstance(exc,HTTPError)
                             else type(exc).__name__)
                    result_queue.put((False,'接続に失敗しました：'+message))
            threading.Thread(target=background,daemon=True,name='MemoCha-cloud-test').start()
            def check_result() -> None:
                if not dialog.winfo_exists():return
                try:
                    _ok,message=result_queue.get_nowait()
                except queue.Empty:
                    dialog.after(100,check_result)
                    return
                status_var.set(message)
                test_button.configure(state='normal')
            dialog.after(100,check_result)
        test_button=ui_action_button(checker,'接続テスト',test_connection)
        test_button.pack(side='right',padx=(12,0))

    def _selected_id(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def refresh_list(self) -> None:
        if not hasattr(self, "tree"):
            return
        selection = self._selected_id()
        self.tree.delete(*self.tree.get_children())
        for memo in sorted(self.storage.memos, key=lambda m: (m.pin_level, m.updated_at), reverse=True):
            try:
                updated = datetime.fromisoformat(memo.updated_at).strftime("%m/%d %H:%M")
            except ValueError:
                updated = "—"
            status = "表示中" if memo.visible else "非表示"
            if memo.pin_level and memo.visible:
                status = "TOP" if memo.pin_level == 2 else "ピン留め"
            self.tree.insert("", "end", iid=memo.id, values=(memo.title or "（無題）", status, updated))
        if selection and self.tree.exists(selection):
            self.tree.selection_set(selection)
        count = len(self.storage.memos)
        shown = sum(m.visible for m in self.storage.memos)
        self.count_label.configure(text=f"{count} 件のメモ  |  {shown} 件を表示中")
        self._refresh_action_buttons()

    def _show_window(self, memo: Memo) -> None:
        win = self.windows.get(memo.id)
        if win is None or not win.winfo_exists():
            win = MemoWindow(self, memo)
            self.windows[memo.id] = win
        else:
            win.deiconify()
        win.lift()
        # A previously hidden Tk window may have been recreated by Windows;
        # refresh the native hit-test flag when it becomes visible again.
        if self.mouse_passthrough:
            try:
                win.apply_mouse_passthrough(True)
            except (OSError, RuntimeError) as exc:
                # Do not leave new notes clickable while menu says click-through.
                # Restore the globally safe, interactive state.
                for other in list(self.windows.values()):
                    if other.winfo_exists():
                        try:
                            other.apply_mouse_passthrough(False)
                        except (OSError, RuntimeError):
                            pass
                self.mouse_passthrough = False
                if self._tray_icon is not None:
                    try:
                        self._tray_icon.update_menu()
                    except Exception:
                        pass
                messagebox.showwarning("クリック透過", f"新しい付箋に適用できなかったため、クリック透過を解除しました。\n{exc}", parent=self)
        memo.visible = True

    def add_memo(self, title: str = "新しいメモ", body: str = "") -> None:
        memo = Memo.create(title=title, body=body, index=len(self.storage.memos))
        self.storage.memos.append(memo)
        self._show_window(memo)
        self.refresh_list()
        self.tree.selection_set(memo.id)
        self._refresh_action_buttons()
        self.request_save()

    def _refresh_action_buttons(self) -> None:
        """ボタンの文字と利用可否を、現在のメモの状態に一致させる。"""
        selected = self._selected_id()
        memo = self.storage.find(selected) if selected else None
        if memo is None:
            self.visibility_button.configure(text="表示", state="disabled")
            self.edit_button.configure(state="disabled")
            self.details_button.configure(state="disabled")
            self.delete_button.configure(state="disabled")
        else:
            self.visibility_button.configure(text="隠す" if memo.visible else "表示", state="normal")
            self.edit_button.configure(state="normal")
            self.details_button.configure(state="normal")
            self.delete_button.configure(state="normal")

        bulk_active = self.visibility_settings.snapshot is not None
        if bulk_active != self._bulk_display_state:
            for child in self.bulk_frame.winfo_children():
                child.pack_forget()
            if bulk_active:
                self.all_restore_button.pack(fill='x')
            else:
                self.all_show_button.pack(side='left', fill='x', expand=True)
                self.all_hide_button.pack(side='left', fill='x', expand=True)
            self._bulk_display_state = bulk_active
        if bulk_active:
            self.all_restore_button.configure(state='normal')
        else:
            state = 'normal' if self.storage.memos else 'disabled'
            self.all_show_button.configure(state=state)
            self.all_hide_button.configure(state=state)

    def toggle_selected_visibility(self) -> None:
        """選択中のメモを「表示」または「隠す」で切り替える。"""
        memo_id = self._selected_id()
        memo = self.storage.find(memo_id) if memo_id else None
        if memo is None:
            return
        self.visibility_settings.mark_override(memo.id)
        if memo.visible:
            self.hide_memo(memo.id)
        else:
            self.show_selected()

    def edit_selected(self) -> None:
        """非表示のメモも開いて、本文の編集位置にフォーカスする。"""
        memo_id = self._selected_id()
        memo = self.storage.find(memo_id) if memo_id else None
        if memo is None:
            return
        self.visibility_settings.mark_override(memo.id)
        self._show_window(memo)
        self.refresh_list()
        self.request_save()
        win = self.windows.get(memo.id)
        if win is not None and win.winfo_exists():
            win.lift()
            win.body.focus_set()

    def show_selected(self) -> None:
        """旧バージョンの操作と互換性を維持する表示操作。"""
        memo_id = self._selected_id()
        memo = self.storage.find(memo_id) if memo_id else None
        if memo:
            self.visibility_settings.mark_override(memo.id)
            self._show_window(memo)
            self.refresh_list()
            self.request_save()

    def hide_memo(self, memo_id: str) -> None:
        memo = self.storage.find(memo_id)
        if memo is None:
            return
        self.visibility_settings.mark_override(memo_id)
        win = self.windows.pop(memo_id, None)
        if win is not None and win.winfo_exists():
            win.capture()
            win.destroy()
        memo.visible = False
        self.refresh_list()
        self.request_save()
        if not self._tray_available and not any(m.visible for m in self.storage.memos):
            self.show_manager()  # トレイ未導入の環境でも操作経路を確保

    def hide_selected(self) -> None:
        memo_id = self._selected_id()
        if memo_id:
            self.hide_memo(memo_id)

    def toggle_all_visibility(self) -> None:
        """Compatibility alias; new UI uses two explicit actions."""
        if self.visibility_settings.snapshot is not None:
            self.restore_visibility()
        elif any(m.visible for m in self.storage.memos):
            self.hide_all()
        else:
            self.show_all()

    def show_all(self) -> None:
        if not self.storage.memos or self.visibility_settings.snapshot is not None:
            return
        try:
            self.visibility_settings.begin(self.storage.memos)
        except OSError as exc:
            messagebox.showerror('一括操作エラー', str(exc), parent=self)
            return
        for memo in self.storage.memos:
            self._show_window(memo)
        self.refresh_list()
        self.flush_save()

    def hide_all(self) -> None:
        if not self.storage.memos or self.visibility_settings.snapshot is not None:
            return
        try:
            self.visibility_settings.begin(self.storage.memos)
        except OSError as exc:
            messagebox.showerror('一括操作エラー', str(exc), parent=self)
            return
        for memo in self.storage.memos:
            win = self.windows.pop(memo.id, None)
            if win is not None and win.winfo_exists():
                win.capture()
                win.destroy()
            memo.visible = False
        self.refresh_list()
        self.flush_save()
        if not self._tray_available:
            self.show_manager()  # 全件非表示でも復元できるようにする

    def restore_visibility(self) -> None:
        """Restore snapshot flags except manually modified / newly created notes."""
        settings = self.visibility_settings
        if settings.snapshot is None:
            return
        changes = settings.restore(self.storage.memos)
        for memo in self.storage.memos:
            if memo.id in changes:
                desired = changes[memo.id]
                if desired:
                    self._show_window(memo)
                else:
                    win = self.windows.pop(memo.id, None)
                    if win is not None and win.winfo_exists():
                        win.capture()
                        win.destroy()
                    memo.visible = False
        # Save memo flags before deleting the backup snapshot.
        self.flush_save()
        try:
            settings.clear()
        except OSError as exc:
            messagebox.showerror('復元情報の保存エラー', str(exc), parent=self)
        self.refresh_list()

    def delete_selected(self) -> None:
        memo_id = self._selected_id()
        if memo_id:
            self.delete_memo(memo_id)

    def delete_memo(self, memo_id: str) -> None:
        """Soft-delete a memo, preserving geometry and content for restoration."""
        memo = self.storage.find(memo_id)
        if memo is None:
            return
        win = self.windows.get(memo.id)
        if win is not None and win.winfo_exists():
            win.capture()
        try:
            self.trash.add(memo)  # Persist recovery copy before removing live data.
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            messagebox.showerror("削除できません", f"ゴミ箱への保存に失敗しました。付箋は削除していません。\n{exc}", parent=self)
            return
        index = self.storage.memos.index(memo)
        self.storage.memos.remove(memo)
        try:
            self.storage.save()
        except (OSError, ValueError, TypeError) as exc:
            self.storage.memos.insert(index, memo)
            messagebox.showerror("削除できません", f"メモ一覧の保存に失敗しました。付箋は残しています。\n{exc}", parent=self)
            return
        self.visibility_settings.mark_override(memo.id)
        self.windows.pop(memo.id, None)
        if win is not None and win.winfo_exists():
            win.destroy()
        # Other MemoWindow instances are intentionally left untouched:
        # no re-creation, re-ordering, or geometry changes after deletion.
        self.refresh_list()
        if self._sync_client is not None:
            self._sync_client.request_sync()  # Send the tombstone promptly.
        # Keep an already-open trash list current without opening a new window.
        # Refresh only after both trash persistence and live-list save succeed.
        if self._trash_dialog is not None and self._trash_dialog.winfo_exists() and self._trash_refresh is not None:
            self._trash_refresh()
        if not self._tray_available and not any(m.visible for m in self.storage.memos):
            self.show_manager()

    def open_trash(self) -> None:
        """Open at most one trash dialog, with clear selection and restore actions."""
        existing = self._trash_dialog
        if existing is not None and existing.winfo_exists():
            if self._trash_refresh is not None:
                self._trash_refresh()
            existing.deiconify()
            existing.lift()
            existing.focus_force()
            return

        try:
            items = self.trash.load()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            messagebox.showerror("ゴミ箱を開けません", str(exc), parent=self)
            return

        dialog = tk.Toplevel(self)
        self._trash_dialog = dialog
        dialog.title("メモチャ | ゴミ箱")
        dialog.geometry("700x480")
        dialog.minsize(540, 290)
        dialog.transient(self)

        def close_dialog() -> None:
            self._trash_dialog = None
            self._trash_refresh = None
            dialog.destroy()

        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        def on_destroy(event) -> None:
            if event.widget is dialog:
                self._trash_dialog = None
                self._trash_refresh = None
        dialog.bind("<Destroy>", on_destroy)
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="ゴミ箱（削除した付箋はここから復元できます）").pack(anchor="w", pady=(0, 4))
        ttk.Label(panel, text="メモを選択して『選択したメモを復元』／ダブルクリックで復元できます。",
                  wraplength=640).pack(anchor="w", pady=(0, 8))
        tree = ttk.Treeview(panel, columns=("title", "deleted"), show="headings", selectmode="browse", height=5)
        tree.heading("title", text="タイトル")
        tree.heading("deleted", text="削除日時")
        tree.column("title", width=370)
        tree.column("deleted", width=180)
        # Keep all action buttons ABOVE the resizable list. On high-DPI/small
        # Windows desktops the Treeview can consume the available height,
        # otherwise leaving restore/purge buttons below the visible screen.
        status = ttk.Label(panel, text="")
        status.pack(anchor="w", pady=(7, 0))
        controls = ttk.Frame(panel)
        controls.pack(fill="x", pady=(8, 0))

        def selected() -> dict | None:
            selection = tree.selection()
            return next((item for item in items if item["memo"]["id"] == selection[0]), None) if selection else None

        def update_selection(_event=None) -> None:
            chosen = selected()
            enabled = "normal" if chosen else "disabled"
            restore_button.configure(state=enabled)
            purge_button.configure(state=enabled)
            purge_all_button.configure(state="normal" if items else "disabled")
            if chosen:
                status.configure(text=f"選択中：{chosen['memo']['title'] or '（無題）'}  →  上の『選択したメモを復元』を押してください。")
            else:
                status.configure(text=f"ゴミ箱内：{len(items)}件   |   一覧からメモを選択してください。" if items else "ゴミ箱は空です。")

        def refresh() -> None:
            # Reload in case another deletion happened while dialog was open.
            try:
                latest = self.trash.load()
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                messagebox.showerror("ゴミ箱の読み込みに失敗", str(exc), parent=dialog)
                return
            previous = tree.selection()
            items[:] = latest
            tree.delete(*tree.get_children())
            for item in reversed(items):
                memo_data = item["memo"]
                tree.insert("", "end", iid=memo_data["id"],
                            values=(memo_data["title"] or "（無題）", item["deleted_at"][:19].replace("T", " ")))
            if previous and tree.exists(previous[0]):
                tree.selection_set(previous[0])
            update_selection()

        def restore(_event=None) -> None:
            item = selected()
            if item is None:
                return
            restored = Memo.from_dict(item["memo"])
            if self.storage.find(restored.id):
                messagebox.showerror("復元できません", "同じIDの付箋が存在します。", parent=dialog)
                return
            self.storage.memos.append(restored)
            try:
                self.storage.save()
            except (OSError, ValueError, TypeError) as exc:
                self.storage.memos.remove(restored)
                messagebox.showerror("復元できません", str(exc), parent=dialog)
                return
            # If trash removal fails, live copy is already saved; duplicate IDs
            # prevent repeating restoration on the next attempt.
            try:
                self.trash.remove(restored.id)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                messagebox.showwarning("ゴミ箱の更新に失敗", str(exc), parent=dialog)
            if restored.visible:
                self._show_window(restored)
            self.refresh_list()
            refresh()

        def purge() -> None:
            item = selected()
            if item is None:
                return
            title = item["memo"]["title"] or "（無題）"
            if not messagebox.askyesno("完全削除", f"「{title}」を完全に削除しますか？\n\nこの操作は元に戻せません。",
                                       icon="warning", parent=dialog):
                return
            try:
                self.trash.remove(item["memo"]["id"])
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                messagebox.showerror("完全削除できません", str(exc), parent=dialog)
                return
            refresh()

        def purge_all() -> None:
            # Reload for the actual count so stale GUI state cannot silently
            # change which items the user is about to remove.
            try:
                current = self.trash.load()
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                messagebox.showerror("ゴミ箱の読み込みに失敗", str(exc), parent=dialog)
                return
            if not current:
                refresh()
                return
            if not messagebox.askyesno(
                "ゴミ箱を空にする",
                f"ゴミ箱内の{len(current)}件をすべて完全削除しますか？\n\nこの操作は取り消せません。",
                icon="warning", parent=dialog,
            ):
                return
            try:
                self.trash.clear()
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                messagebox.showerror("一括完全削除できません", str(exc), parent=dialog)
                return
            refresh()

        restore_button = ttk.Button(controls, text="選択したメモを復元", command=restore, state="disabled")
        restore_button.pack(side="left")
        purge_button = ttk.Button(controls, text="完全削除…", command=purge, state="disabled")
        purge_button.pack(side="left", padx=(8, 0))
        purge_all_button = ttk.Button(controls, text="すべて完全削除…", command=purge_all, state="disabled")
        purge_all_button.pack(side="left", padx=(8, 0))
        ttk.Button(controls, text="閉じる", command=close_dialog).pack(side="right")
        tree.bind("<<TreeviewSelect>>", update_selection)
        tree.bind("<Double-1>", restore)
        tree.pack(fill="both", expand=True, pady=(10, 0))
        self._trash_refresh = refresh
        refresh()
        dialog.lift()

    def memo_changed(self, memo: Memo, update_time: bool = True) -> None:
        if update_time:
            memo.updated_at = now_text()
        self.refresh_list()
        self.request_save()

    def request_save(self, *, sync: bool = True) -> None:
        if self._save_job:
            self.after_cancel(self._save_job)
        # 位置変更が後から来ても、先に予約した本文の送信要求を失わない。
        self._save_needs_sync |= sync
        self._save_job = self.after(750, lambda: self.flush_save(sync=self._save_needs_sync))

    def flush_save(self, *, sync: bool = True) -> None:
        if self._save_job:
            self.after_cancel(self._save_job)
            self._save_job = None
        self._save_needs_sync = False
        if self.save_local() and sync and self._sync_client is not None:
            self._sync_client.request_sync()

    def save_local(self) -> bool:
        try:
            self.storage.save()
        except (OSError, TypeError, ValueError) as exc:
            messagebox.showerror("保存に失敗しました", f"メモを保存できませんでした。\n\n{exc}", parent=self)
            return False
        return True

    def open_folder(self) -> None:
        path = self.storage.file_path.parent
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                messagebox.showinfo("保存フォルダー", str(path), parent=self)
        except OSError as exc:
            messagebox.showerror("フォルダーを開けません", str(exc), parent=self)

    def close_app(self) -> None:
        # Capture content and positions without changing each memo's visible flag.
        for win in list(self.windows.values()):
            if win.winfo_exists():
                win.capture()
        if self._save_job:
            self.after_cancel(self._save_job)
            self._save_job = None
        try:
            self.storage.save()
        except OSError as exc:
            if not messagebox.askyesno(
                "保存エラー", f"保存に失敗しました。終了すると変更が失われます。\n\n{exc}\n\n終了しますか？", parent=self,
            ):
                return
        # Save is complete. Attempt one last cloud synchronization while Tk
        # can still acknowledge pending remote edits. Never assume it worked.
        if self._sync_client is not None:
            generation = self._sync_client.request_sync()
            deadline = time.monotonic() + 4.0
            while not self._sync_client.cycle_finished(generation) and time.monotonic() < deadline:
                self.update()  # Process inbound Tk ACKs; network stays in worker.
                time.sleep(0.05)
            if (not self._sync_client.cycle_finished(generation) or
                    self._sync_client.last_error):
                if not messagebox.askyesno(
                    'クラウド同期が未完了',
                    'クラウドへの最終同期を確認できませんでした。\n'
                    '変更内容はPCに保存され、次回起動時に再送を試みます。\n\n'
                    '同期を待たずに終了しますか？', parent=self,
                ):
                    return
        if self._sync_poll_job:
            self.after_cancel(self._sync_poll_job)
            self._sync_poll_job = None
        if self._bridge_job:
            self.after_cancel(self._bridge_job)
            self._bridge_job = None
        if self._startup_display_job:
            self.after_cancel(self._startup_display_job)
            self._startup_display_job = None
        if self._startup_lift_job:
            self.after_cancel(self._startup_lift_job)
            self._startup_lift_job = None
        if self._tray_poll_job:
            self.after_cancel(self._tray_poll_job)
            self._tray_poll_job = None
        self._tray_stop_requested.set()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
            self._tray_icon = None
        if self._tray_thread is not None:
            self._tray_thread.join(timeout=1)
            self._tray_thread = None
        if self._cloud_receiver is not None:
            self._cloud_receiver.stop()
            self._cloud_receiver = None
        if self._sync_client is not None:
            self._sync_client.stop()
            self._sync_client = None
        if self._bridge_server is not None:
            self._bridge_server.shutdown()
            self._bridge_server.server_close()
            self._bridge_server = None
        self.destroy()


def main() -> None:
    if DEVELOPMENT:
        app_data_dir()
        sys.addaudithook(block_development_network)
    # MUST run before the first Tk window; Windows otherwise bitmap-upscales
    # the whole app (blurry text at 125%/150%/200%). No UI polling needed.
    enable_system_dpi_awareness()
    app = MemoChaApp()
    if app.winfo_exists():
        app.mainloop()


def launch(argv: list[str] | None = None) -> None:
    global DEVELOPMENT
    # 配布EXEの既定動作は従来どおり。ソースを通常使用するときだけ明示指定する。
    DEVELOPMENT = not getattr(sys, "frozen", False)
    if DEVELOPMENT:
        parser = argparse.ArgumentParser(description="MemoCha デスクトップ付箋", allow_abbrev=False)
        parser.add_argument("--production", action="store_true",
                            help="従来の保存先と連携設定を使う通常使用モードで起動する")
        DEVELOPMENT = not parser.parse_args(argv).production
    main()


if __name__ == "__main__":
    launch()
