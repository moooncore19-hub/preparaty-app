"""Знімок екрана (macOS).

Основний спосіб — mss (швидко, ~30–80 мс). Якщо mss недоступний або повертає
порожню (одноколірну) картинку — системна утиліта `screencapture` (працює на
всіх версіях macOS, ~0.3 с).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np


@dataclass
class Shot:
    image: np.ndarray                    # BGR, фізичні пікселі
    rect: Tuple[int, int, int, int]      # x, y, w, h у глобальних логічних координатах (пункти)
    scale: float                         # пікселів на пункт (2.0 для Retina)
    method: str


def _mss_cls():
    import mss  # noqa
    return getattr(mss, "MSS", None) or mss.mss


_tls = threading.local()


def _grab_mss(rect: Tuple[int, int, int, int]) -> Optional[np.ndarray]:
    """Знімок через mss. Об'єкт mss тримаємо відкритим (свій у кожному потоці): в авто-режимі екран
    перевіряється двічі на секунду, і щоразу відкривати його заново — зайва робота."""
    x, y, w, h = rect
    box = {"left": int(x), "top": int(y), "width": int(w), "height": int(h)}
    for attempt in (0, 1):
        sct = getattr(_tls, "sct", None)
        if sct is None:
            sct = _tls.sct = _mss_cls()()
        try:
            raw = sct.grab(box)
            img = np.frombuffer(raw.bgra, dtype=np.uint8).reshape(raw.height, raw.width, 4)
            return cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        except Exception:
            # змінилися монітори / роздільність — відкриваємо заново і пробуємо ще раз
            try:
                sct.close()
            except Exception:
                pass
            _tls.sct = None
            if attempt:
                raise
    return None


def _grab_screencapture(rect: Tuple[int, int, int, int]) -> Optional[np.ndarray]:
    x, y, w, h = rect
    fd, path = tempfile.mkstemp(suffix=".png", prefix="prep_shot_")
    os.close(fd)
    try:
        subprocess.run(["/usr/sbin/screencapture", "-x", "-t", "png",
                        "-R", f"{int(x)},{int(y)},{int(w)},{int(h)}", path],
                       check=True, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return cv2.imread(path, cv2.IMREAD_COLOR)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _looks_empty(img: Optional[np.ndarray]) -> bool:
    if img is None or img.size == 0:
        return True
    small = cv2.resize(img, (64, 40), interpolation=cv2.INTER_AREA)
    return float(small.std()) < 2.0


class Capturer:
    """method: 'auto' | 'mss' | 'screencapture'."""

    def __init__(self, method: str = "auto") -> None:
        self.method = method
        self._mss_broken = False

    def grab(self, rect: Tuple[int, int, int, int]) -> Shot:
        img = None
        used = ""
        want_mss = self.method == "mss" or (self.method == "auto" and not self._mss_broken)
        fallback_ok = sys.platform == "darwin"     # на Windows mss — єдиний і надійний спосіб
        if want_mss:
            try:
                img = _grab_mss(rect)
                used = "mss"
                if self.method == "auto" and fallback_ok and _looks_empty(img):
                    self._mss_broken = True
                    img = None
            except Exception:
                if self.method == "auto" and fallback_ok:
                    self._mss_broken = True
                img = None
        if img is None and self.method != "mss" and sys.platform == "darwin":
            img = _grab_screencapture(rect)
            used = "screencapture"
        if img is None:
            raise RuntimeError("Не вдалося зробити знімок екрана." + (
                " Перевірте дозвіл «Запис екрана» у Системних параметрах → Приватність і безпека."
                if sys.platform == "darwin" else ""))
        scale = img.shape[1] / float(max(1, rect[2]))
        return Shot(img, rect, scale, used)


# ---------------------------------------------------------------- дозволи macOS
_CG = None


def _cg():
    global _CG
    if _CG is None:
        _CG = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    return _CG


def has_screen_permission() -> bool:
    if sys.platform != "darwin":
        return True
    try:
        f = _cg().CGPreflightScreenCaptureAccess
        f.restype = ctypes.c_bool
        return bool(f())
    except Exception:
        return True


def request_screen_permission() -> None:
    if sys.platform != "darwin":
        return
    try:
        f = _cg().CGRequestScreenCaptureAccess
        f.restype = ctypes.c_bool
        f()
    except Exception:
        pass


def open_privacy_settings() -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"])


BUNDLE_ID = "ua.prepscanner.app"


def reset_screen_permission() -> bool:
    """Скидає запис TCC «Запис екрана» для цієї програми (лише для зібраного .app)."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return False
    try:
        r = subprocess.run(["/usr/bin/tccutil", "reset", "ScreenCapture", BUNDLE_ID],
                           capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False
