"""Глобальна гаряча клавіша для macOS через Carbon RegisterEventHotKey.

Працює, навіть коли програма не в фокусі, і НЕ потребує дозволу «Універсальний доступ».
Клавіша задається апаратним кодом (keycode), тому не залежить від розкладки (укр/англ).
"""
from __future__ import annotations

import ctypes
import sys
from typing import Callable, Dict, Optional

# Модифікатори Carbon
CMD, SHIFT, OPT, CTRL = 0x0100, 0x0200, 0x0800, 0x1000
MOD_SYMBOLS = [(CTRL, "⌃"), (OPT, "⌥"), (SHIFT, "⇧"), (CMD, "⌘")]

# Апаратні коди клавіш macOS (ANSI) -> підпис
KEY_NAMES: Dict[int, str] = {
    0: "A", 11: "B", 8: "C", 2: "D", 14: "E", 3: "F", 5: "G", 4: "H", 34: "I", 38: "J",
    40: "K", 37: "L", 46: "M", 45: "N", 31: "O", 35: "P", 12: "Q", 15: "R", 1: "S",
    17: "T", 32: "U", 9: "V", 13: "W", 7: "X", 16: "Y", 6: "Z",
    29: "0", 18: "1", 19: "2", 20: "3", 21: "4", 23: "5", 22: "6", 26: "7", 28: "8", 25: "9",
    122: "F1", 120: "F2", 99: "F3", 118: "F4", 96: "F5", 97: "F6", 98: "F7", 100: "F8",
    101: "F9", 109: "F10", 103: "F11", 111: "F12", 105: "F13", 107: "F14", 113: "F15",
    106: "F16", 64: "F17", 79: "F18", 80: "F19", 90: "F20",
    49: "Пробіл", 36: "↩", 48: "⇥", 53: "Esc", 51: "⌫", 117: "⌦",
    123: "←", 124: "→", 125: "↓", 126: "↑", 115: "Home", 119: "End", 116: "PgUp", 121: "PgDn",
    27: "-", 24: "=", 33: "[", 30: "]", 41: ";", 39: "'", 43: ",", 47: ".", 44: "/", 42: "\\", 50: "`",
}
IS_WIN = sys.platform == "win32"

# Віртуальні коди клавіш Windows (VK_*) -> підпис
WIN_KEY_NAMES: Dict[int, str] = {}
WIN_KEY_NAMES.update({c: chr(c) for c in range(0x41, 0x5B)})          # A–Z
WIN_KEY_NAMES.update({c: chr(c) for c in range(0x30, 0x3A)})          # 0–9
WIN_KEY_NAMES.update({0x70 + i: f"F{i + 1}" for i in range(24)})      # F1–F24
WIN_KEY_NAMES.update({0x20: "Space", 0x0D: "Enter", 0x09: "Tab", 0x1B: "Esc", 0x08: "Backspace",
                      0x2E: "Delete", 0x2D: "Insert", 0x24: "Home", 0x23: "End", 0x21: "PgUp",
                      0x22: "PgDn", 0x25: "←", 0x27: "→", 0x26: "↑", 0x28: "↓", 0xBD: "-", 0xBB: "=",
                      0xDB: "[", 0xDD: "]", 0xBA: ";", 0xDE: "'", 0xBC: ",", 0xBE: ".", 0xBF: "/",
                      0xDC: "\\", 0xC0: "`", 0x2C: "PrtSc", 0x13: "Pause"})
WIN_MOD_NAMES = [(CTRL, "Ctrl"), (OPT, "Alt"), (SHIFT, "Shift"), (CMD, "Win")]

if IS_WIN:
    F_KEYS = set(range(0x70, 0x88))
    DEFAULT_HOTKEY = {"keycode": 0x53, "mods": CTRL | OPT}  # Ctrl+Alt+S
    DEFAULT_VOICE_HOTKEY = {"keycode": 0x44, "mods": CTRL | OPT}  # Ctrl+Alt+D
else:
    F_KEYS = {k for k, v in KEY_NAMES.items() if v.startswith("F") and v[1:].isdigit()}
    DEFAULT_HOTKEY = {"keycode": 1, "mods": CTRL | OPT}  # ⌃⌥S
    DEFAULT_VOICE_HOTKEY = {"keycode": 2, "mods": CTRL | OPT}  # ⌃⌥D


def hotkey_text(hk: Dict) -> str:
    mods = int(hk.get("mods", 0))
    code = int(hk.get("keycode", -1))
    if IS_WIN:
        parts = [name for bit, name in WIN_MOD_NAMES if mods & bit]
        parts.append(WIN_KEY_NAMES.get(code, "…" if code < 0 else f"#{code}"))
        return "+".join(parts)
    s = "".join(sym for bit, sym in MOD_SYMBOLS if mods & bit)
    return s + KEY_NAMES.get(code, "…" if code < 0 else f"#{code}")


def valid_hotkey(hk: Dict) -> bool:
    mods, code = int(hk.get("mods", 0)), int(hk.get("keycode", -1))
    if code in F_KEYS:
        return True
    if IS_WIN:
        return bool(mods & (CTRL | OPT | CMD))
    return bool(mods & (CMD | CTRL))


HOTKEY_RULE = "Потрібен Ctrl, Alt або Win (або F-клавіша)" if IS_WIN else "Потрібен ⌘ або ⌃ (або F-клавіша)"


def qt_mods_to_carbon(qt_mods) -> int:
    """Qt на macOS: ControlModifier = ⌘, MetaModifier = ⌃."""
    from PySide6.QtCore import Qt
    m = 0
    if qt_mods & Qt.KeyboardModifier.ControlModifier:
        m |= CMD if sys.platform == "darwin" else CTRL
    if qt_mods & Qt.KeyboardModifier.MetaModifier:
        m |= CTRL if sys.platform == "darwin" else CMD
    if qt_mods & Qt.KeyboardModifier.AltModifier:
        m |= OPT
    if qt_mods & Qt.KeyboardModifier.ShiftModifier:
        m |= SHIFT
    return m


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class _MacHotkey:
    """Carbon (macOS). callback викликається в головному потоці."""

    _next_id = 1

    def __init__(self, callback: Callable[[], None]) -> None:
        self.callback = callback
        self.hid = _MacHotkey._next_id             # у програмі кілька комбінацій — розрізняємо їх за номером
        _MacHotkey._next_id += 1
        self._ref = ctypes.c_void_p()
        self._handler_ref = ctypes.c_void_p()
        self._cb = None
        self._carbon = None
        self.available = False
        if sys.platform != "darwin":
            return
        try:
            c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
            c.GetApplicationEventTarget.restype = ctypes.c_void_p
            c.GetApplicationEventTarget.argtypes = []
            c.InstallEventHandler.restype = ctypes.c_int32
            c.InstallEventHandler.argtypes = [ctypes.c_void_p, _HANDLER, ctypes.c_ulong,
                                              ctypes.POINTER(_EventTypeSpec), ctypes.c_void_p,
                                              ctypes.POINTER(ctypes.c_void_p)]
            c.RegisterEventHotKey.restype = ctypes.c_int32
            c.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _EventHotKeyID,
                                              ctypes.c_void_p, ctypes.c_uint32,
                                              ctypes.POINTER(ctypes.c_void_p)]
            c.UnregisterEventHotKey.restype = ctypes.c_int32
            c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
            c.GetEventParameter.restype = ctypes.c_int32
            c.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                            ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
            self._carbon = c

            def _on_event(_call_ref, event, _user):
                # подію отримують обробники всіх комбінацій: чужу передаємо далі, інакше одна
                # гаряча клавіша «з'їдала» б натискання іншої
                got = _EventHotKeyID()
                err = c.GetEventParameter(event, int.from_bytes(b"----", "big"), int.from_bytes(b"hkid", "big"),
                                          None, ctypes.sizeof(got), None, ctypes.byref(got))
                if (got.id if err == 0 else 1) != self.hid:
                    return -9874                   # eventNotHandledErr
                try:
                    self.callback()
                except Exception:
                    pass
                return 0

            self._cb = _HANDLER(_on_event)
            spec = _EventTypeSpec(int.from_bytes(b"keyb", "big"), 5)  # kEventHotKeyPressed
            err = c.InstallEventHandler(c.GetApplicationEventTarget(), self._cb, 1,
                                        ctypes.byref(spec), None, ctypes.byref(self._handler_ref))
            self.available = err == 0
        except Exception:
            self.available = False

    def register(self, hk: Dict) -> bool:
        self.unregister()
        if not self.available:
            return False
        hid = _EventHotKeyID(int.from_bytes(b"PRSC", "big"), self.hid)
        err = self._carbon.RegisterEventHotKey(int(hk["keycode"]), int(hk["mods"]), hid,
                                               self._carbon.GetApplicationEventTarget(), 0,
                                               ctypes.byref(self._ref))
        return err == 0

    def unregister(self) -> None:
        if self._carbon is not None and self._ref:
            try:
                self._carbon.UnregisterEventHotKey(self._ref)
            except Exception:
                pass
            self._ref = ctypes.c_void_p()


class GlobalHotkey:
    """Глобальна гаряча клавіша для поточної ОС."""

    def __init__(self, callback: Callable[[], None]) -> None:
        if IS_WIN:
            from .platform_win import WinHotkey
            self._impl = WinHotkey(callback)
        else:
            self._impl = _MacHotkey(callback)

    @property
    def available(self) -> bool:
        return bool(self._impl.available)

    def register(self, hk: Dict) -> bool:
        if IS_WIN:
            from .platform_win import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN
            m = int(hk.get("mods", 0))
            mw = ((MOD_CONTROL if m & CTRL else 0) | (MOD_ALT if m & OPT else 0)
                  | (MOD_SHIFT if m & SHIFT else 0) | (MOD_WIN if m & CMD else 0))
            return self._impl.register(hk, mw)
        return self._impl.register(hk)

    def unregister(self) -> None:
        self._impl.unregister()
