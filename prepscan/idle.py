"""Скільки секунд користувач нічого не робив (клавіатура/миша)."""
from __future__ import annotations

import ctypes
import sys

_cg = None


def seconds_since_input() -> float:
    global _cg
    try:
        if sys.platform == "darwin":
            if _cg is None:
                _cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
                _cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
                _cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
            # kCGEventSourceStateCombinedSessionState = 0, kCGAnyInputEventType = ~0
            return float(_cg.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF))
        if sys.platform == "win32":
            from ctypes import wintypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

            li = LASTINPUTINFO()
            li.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
                now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
                return max(0.0, ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0)
    except Exception:
        pass
    return 0.0
