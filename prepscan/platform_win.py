"""Windows: монітори, курсор, межі вікна, глобальна гаряча клавіша.

Усі координати — фізичні пікселі (процес Qt 6 працює в режимі Per-Monitor DPI Aware),
у тій самій системі, що й mss.
"""
from __future__ import annotations

import ctypes
import sys
import threading
from typing import Callable, Dict, List, Optional, Tuple

if sys.platform == "win32":
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    _user32.MonitorFromPoint.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                     wintypes.UINT, wintypes.UINT]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000

Rect = Tuple[int, int, int, int]


def monitors() -> List[Rect]:
    """Монітори в порядку Windows (як їх нумерує mss)."""
    try:
        import mss
        cls = getattr(mss, "MSS", None) or mss.mss
        with cls() as s:
            return [(m["left"], m["top"], m["width"], m["height"]) for m in s.monitors[1:]]
    except Exception:
        return []


def all_monitors() -> Optional[Rect]:
    try:
        import mss
        cls = getattr(mss, "MSS", None) or mss.mss
        with cls() as s:
            m = s.monitors[0]
            return (m["left"], m["top"], m["width"], m["height"])
    except Exception:
        return None


def cursor_monitor() -> Optional[Rect]:
    if sys.platform != "win32":
        return None
    pt = wintypes.POINT()
    if not _user32.GetCursorPos(ctypes.byref(pt)):
        return None
    hmon = _user32.MonitorFromPoint(pt, 2)  # MONITOR_DEFAULTTONEAREST
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def window_rect(hwnd: int) -> Optional[Rect]:
    if sys.platform != "win32" or not hwnd:
        return None
    r = wintypes.RECT()
    if not _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
        return None
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def set_app_id(app_id: str) -> None:
    """Щоб Windows показувала на панелі задач іконку програми, а не Python."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        pass


class WinHotkey:
    """Глобальна комбінація через RegisterHotKey в окремому потоці з власним циклом повідомлень.

    callback викликається з цього потоку — передавайте сюди emit сигналу Qt.
    """

    def __init__(self, callback: Callable[[], None]) -> None:
        self.callback = callback
        self.available = sys.platform == "win32"
        self._thread: Optional[threading.Thread] = None
        self._tid = 0

    def register(self, hk: Dict, mods_win: int) -> bool:
        self.unregister()
        if not self.available:
            return False
        ready = threading.Event()
        result = {"ok": False}

        def run() -> None:
            msg = wintypes.MSG()
            _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # створює чергу повідомлень
            self._tid = _kernel32.GetCurrentThreadId()
            ok = bool(_user32.RegisterHotKey(None, 1, mods_win | MOD_NOREPEAT, int(hk["keycode"])))
            result["ok"] = ok
            ready.set()
            if not ok:
                return
            try:
                while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY:
                        try:
                            self.callback()
                        except Exception:
                            pass
            finally:
                _user32.UnregisterHotKey(None, 1)

        self._thread = threading.Thread(target=run, daemon=True, name="hotkey")
        self._thread.start()
        ready.wait(3)
        if not result["ok"]:
            self._thread = None
            self._tid = 0
        return result["ok"]

    def unregister(self) -> None:
        if self._thread is not None and self._tid:
            _user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._thread.join(2)
        self._thread = None
        self._tid = 0
