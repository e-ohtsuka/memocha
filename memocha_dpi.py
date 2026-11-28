"""Windows DPI setup and cross-device logical geometry helpers for MemoCha.

Memo coordinates in memos.json remain at 96-DPI logical units. This avoids
rescaling a user's existing note layout on upgrade and preserves it between
100%, 125%, 150% and 200% Windows displays. Windows process DPI awareness is
set before creating a Tk root; the display scale is read only after root init.
"""
from __future__ import annotations

import sys

BASE_TK_SCALING = 96.0 / 72.0


def enable_system_dpi_awareness() -> bool:
    """Ask Windows to use native DPI glyph rendering (one-time; never poll).

    Return True when the active process is DPI-aware. Existing awareness from
    a PyInstaller/EXE manifest is respected; E_ACCESSDENIED means the setting
    was already made, not that it should be overridden.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        shcore = ctypes.WinDLL("shcore")
        current = ctypes.c_int(-1)
        get_awareness = shcore.GetProcessDpiAwareness
        get_awareness.argtypes = (wintypes.HANDLE, ctypes.POINTER(ctypes.c_int))
        get_awareness.restype = ctypes.c_long
        if get_awareness(None, ctypes.byref(current)) == 0 and current.value >= 1:
            return True
        set_awareness = shcore.SetProcessDpiAwareness
        set_awareness.argtypes = (ctypes.c_int,)
        set_awareness.restype = ctypes.c_long
        result = set_awareness(1)  # PROCESS_SYSTEM_DPI_AWARE
        if result == 0:
            return True
        return get_awareness(None, ctypes.byref(current)) == 0 and current.value >= 1
    except (OSError, AttributeError, ValueError):
        # Older Windows API: set DPI awareness if the process is still unaware.
        try:
            import ctypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SetProcessDPIAware.restype = ctypes.c_int
            return bool(user32.SetProcessDPIAware())
        except (OSError, AttributeError, ValueError):
            return False


def display_scale(root) -> float:
    """Physical pixels per legacy 96-DPI logical pixel, as reported by Tk.

    Tk coordinates are pixel coordinates once a process is DPI-aware. The
    96-DPI baseline lets already-saved note positions remain compatible.
    """
    if sys.platform != "win32":
        return 1.0
    try:
        factor = float(root.tk.call("tk", "scaling")) / BASE_TK_SCALING
        if 0.75 <= factor <= 4.0:
            return factor
    except (TypeError, ValueError, AttributeError):
        pass
    return 1.0


def to_device(value: int, scale: float) -> int:
    return round(value * scale)


def to_logical(value: int, scale: float) -> int:
    return round(value / scale)
