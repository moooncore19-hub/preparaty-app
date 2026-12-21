"""Стеження за екраном в авто-режимі: раз на «інтервал» робиться знімок, і якщо відносно попереднього
сканування змінився хоч один піксель (поза власним вікном програми) — екран сканується."""
from __future__ import annotations

import time
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

CELL = 16                 # клітинка сітки змін, px

Rect = Tuple[int, int, int, int]


def change_grid(a: np.ndarray, b: np.ndarray, masks: Sequence[Rect] = ()) -> Optional[np.ndarray]:
    """Сітка клітинок CELL×CELL: True — у клітинці змінився хоч один піксель (хоч на одиницю в одному
    каналі). masks — прямокутники (x, y, w, h), які не порівнюються (власне вікно програми).
    None — кадри різного розміру (інший екран)."""
    if a is None or b is None or a.shape != b.shape:
        return None
    d = cv2.absdiff(a, b)
    if d.ndim == 3:
        ch = cv2.split(d)
        m = ch[0]
        for c in ch[1:]:
            m = cv2.max(m, c)
    else:
        m = d
    h, w = m.shape[:2]
    for (x, y, mw, mh) in masks:
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(w, int(x + mw)), min(h, int(y + mh))
        if x1 > x0 and y1 > y0:
            m[y0:y1, x0:x1] = 0
    gh, gw = -(-h // CELL), -(-w // CELL)
    if cv2.countNonZero(m) == 0:
        return np.zeros((gh, gw), bool)
    _, m = cv2.threshold(m, 0, 255, cv2.THRESH_BINARY)
    if gh * CELL != h or gw * CELL != w:
        m = cv2.copyMakeBorder(m, 0, gh * CELL - h, 0, gw * CELL - w, cv2.BORDER_CONSTANT, value=0)
    # середнє по клітинці: один змінений піксель із 256 дає 255/256 → округлюється до 1, тобто не губиться
    return cv2.resize(m, (gw, gh), interpolation=cv2.INTER_AREA) > 0


class Watch:
    """Стан стеження для однієї вкладки."""

    def __init__(self) -> None:
        self.ref: Optional[np.ndarray] = None      # кадр, який сканували востаннє
        self.ref_masks: List[Rect] = []
        self.force_at: Optional[float] = None      # коли пересканувати, навіть якщо екран не зміниться
        self.why = ""

    def reset(self) -> None:
        self.__init__()

    def decide(self, img: np.ndarray, masks: List[Rect], now: Optional[float] = None) -> bool:
        """Чи сканувати цей кадр; причина — у self.why."""
        now = time.monotonic() if now is None else now
        if self.ref is None or self.ref.shape != img.shape:
            self.why = "first"
            return True
        if self.force_at is not None and now >= self.force_at:
            self.force_at = None                    # відкладена перевірка (ШІ був на паузі)
            self.why = "retry"
            return True
        g = change_grid(img, self.ref, list(masks) + self.ref_masks)
        self.why = "changed" if g is None or g.any() else "same"
        return self.why == "changed"

    def commit(self, img: np.ndarray, masks: List[Rect]) -> None:
        """Запам'ятати кадр, який щойно сканували."""
        self.ref, self.ref_masks = img, list(masks)
