"""Фон вікна: кольори, легкі візерунки і справжнє розмиття того, що під вікном.

Фон малюється один раз на розмір вікна (кеш), тому не навантажує систему.
Справжнє розмиття: macOS — NSVisualEffectView, Windows 11 — Acrylic (DWM).
"""
from __future__ import annotations

import ctypes
import os
import sys
from typing import Dict, List, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient

from .paths import user_dir

# назва, верх, низ, плями [(x, y, радіус, колір, альфа)]
PRESETS: Dict[str, Tuple[str, str, str, List[Tuple[float, float, float, str, int]]]] = {
    "graphite": ("Графіт", "#121418", "#08090B",
                 [(0.10, 0.02, 0.85, "#7C8799", 34), (1.0, 0.6, 0.75, "#4D5666", 30), (0.3, 1.0, 0.8, "#8C95A6", 18)]),
    "midnight": ("Північ (синій)", "#0B1020", "#05070E",
                 [(0.10, 0.02, 0.85, "#3B5BFF", 70), (1.0, 0.55, 0.75, "#1FB5FF", 34), (0.25, 1.0, 0.8, "#5A3BFF", 28)]),
    "aurora": ("Аврора (фіолетовий)", "#0D1018", "#07080C",
               [(0.10, 0.02, 0.85, "#4157FF", 70), (1.0, 0.55, 0.75, "#12C6B0", 38), (0.25, 1.0, 0.8, "#A84BFF", 34)]),
    "emerald": ("Смарагд", "#07130F", "#030907",
                [(0.10, 0.02, 0.85, "#14C78A", 52), (1.0, 0.55, 0.75, "#0E7C66", 40), (0.25, 1.0, 0.8, "#3BD1C4", 24)]),
    "sunset": ("Захід (теплий)", "#150D0A", "#0A0605",
               [(0.10, 0.02, 0.85, "#FF7A3D", 46), (1.0, 0.55, 0.75, "#FF3D6E", 30), (0.25, 1.0, 0.8, "#FFC46B", 22)]),
    "oled": ("Чорний", "#000000", "#000000", []),
}
PATTERNS = [("blobs", "Плями"), ("dots", "Крапки"), ("lines", "Лінії"), ("grid", "Сітка"), ("none", "Без візерунка")]


def _custom_preset(hex_color: str):
    c = QColor(hex_color)
    if not c.isValid():
        c = QColor("#1B2333")
    top = c.darker(160).name()
    bottom = c.darker(320).name()
    blob = c.lighter(150).name()
    return ("Свій", top, bottom, [(0.10, 0.02, 0.85, blob, 60), (1.0, 0.55, 0.75, c.name(), 40),
                                 (0.25, 1.0, 0.8, blob, 24)])


def make_background(w: int, h: int, dpr: float, preset: str, custom: str, pattern: str) -> QPixmap:
    w, h = max(1, w), max(1, h)
    _name, top, bottom, blobs = PRESETS.get(preset) or _custom_preset(custom)
    pm = QPixmap(int(w * dpr), int(h * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, 0, h)
    g.setColorAt(0.0, QColor(top))
    g.setColorAt(1.0, QColor(bottom))
    p.fillRect(QRectF(0, 0, w, h), g)
    if pattern == "blobs":
        for cx, cy, r, col, a in blobs:
            rg = QRadialGradient(cx * w, cy * h, r * max(w, h) * 0.6)
            c0, c1 = QColor(col), QColor(col)
            c0.setAlpha(a)
            c1.setAlpha(0)
            rg.setColorAt(0.0, c0)
            rg.setColorAt(1.0, c1)
            p.fillRect(QRectF(0, 0, w, h), rg)
    elif pattern == "dots":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 20))
        step = 18
        for y in range(step // 2, h, step):
            for x in range(step // 2, w, step):
                p.drawEllipse(QPointF(x, y), 1.1, 1.1)
    elif pattern == "lines":
        p.setPen(QPen(QColor(255, 255, 255, 13), 1))
        step = 22
        for x in range(-h, w, step):
            p.drawLine(QPointF(x, h), QPointF(x + h, 0))
    elif pattern == "grid":
        p.setPen(QPen(QColor(255, 255, 255, 12), 1))
        step = 28
        for x in range(0, w, step):
            p.drawLine(QPointF(x + 0.5, 0), QPointF(x + 0.5, h))
        for y in range(0, h, step):
            p.drawLine(QPointF(0, y + 0.5), QPointF(w, y + 0.5))
    p.end()
    return pm


# ------------------------------------------------------------------ захист від аварій
_MARK = "backdrop_pending"


def backdrop_crashed_last_time() -> bool:
    return os.path.exists(os.path.join(user_dir(), _MARK))


def mark_backdrop(pending: bool) -> None:
    path = os.path.join(user_dir(), _MARK)
    try:
        if pending:
            open(path, "w").close()
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def backdrop_supported() -> bool:
    if sys.platform == "darwin":
        return True
    if sys.platform == "win32":
        return sys.getwindowsversion().build >= 22621    # Windows 11 22H2+
    return False


# ------------------------------------------------------------------ справжнє розмиття
def apply_backdrop(widget) -> bool:
    """Вмикає системне розмиття під вікном. Віджет має бути показаний і мати
    WA_TranslucentBackground. Повертає True, якщо вдалося."""
    try:
        if sys.platform == "darwin":
            return _apply_mac(widget)
        if sys.platform == "win32":
            return _apply_win(widget)
    except Exception:
        return False
    return False


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def _apply_mac(widget) -> bool:
    ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")
    objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    msg_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

    def send(obj, sel, *args, restype=ctypes.c_void_p, argtypes=()):
        fn = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(msg_addr)
        return fn(obj, objc.sel_registerName(sel.encode()), *args)

    view = ctypes.c_void_p(int(widget.winId()))
    win = send(view, "window")
    if not win:
        return False
    content = send(win, "contentView")
    sup = send(content, "superview") if content else None
    cls = objc.objc_getClass(b"NSVisualEffectView")
    if not (content and sup and cls):
        return False
    rect = _CGRect(_CGPoint(0, 0), _CGSize(float(widget.width()), float(widget.height())))
    eff = send(send(cls, "alloc"), "initWithFrame:", rect, argtypes=[_CGRect])
    if not eff:
        return False
    send(eff, "setAutoresizingMask:", 18, argtypes=[ctypes.c_ulong])     # ширина|висота
    send(eff, "setBlendingMode:", 0, argtypes=[ctypes.c_long])           # behindWindow
    send(eff, "setMaterial:", 13, argtypes=[ctypes.c_long])              # HUD (темний)
    send(eff, "setState:", 1, argtypes=[ctypes.c_long])                  # завжди активне
    nsstr = send(objc.objc_getClass(b"NSString"), "stringWithUTF8String:", b"NSAppearanceNameDarkAqua",
                 argtypes=[ctypes.c_char_p])
    appearance = send(objc.objc_getClass(b"NSAppearance"), "appearanceNamed:", nsstr, argtypes=[ctypes.c_void_p])
    if appearance:
        send(eff, "setAppearance:", appearance, argtypes=[ctypes.c_void_p])
    send(sup, "addSubview:positioned:relativeTo:", eff, -1, content,
         argtypes=[ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p])          # під вмістом Qt
    send(win, "setOpaque:", False, argtypes=[ctypes.c_bool])
    clear = send(objc.objc_getClass(b"NSColor"), "clearColor")
    send(win, "setBackgroundColor:", clear, argtypes=[ctypes.c_void_p])
    return True


def _apply_win(widget) -> bool:
    if not backdrop_supported():
        return False

    class MARGINS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]

    dwm = ctypes.windll.dwmapi
    hwnd = ctypes.c_void_p(int(widget.winId()))
    dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(-1, -1, -1, -1)))
    dark = ctypes.c_int(1)
    dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))      # темна тема рамки
    acrylic = ctypes.c_int(3)
    hr = dwm.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(acrylic), ctypes.sizeof(acrylic))  # Acrylic
    return hr == 0
