"""Захист від зайвих (платних) запитів до ШІ.

Правила:
  * кеш: якщо такий самий екран уже відправлявся — показуємо збережену відповідь, без запиту;
  * авто-режим: запит лише для екрана, що суттєво відрізняється від усіх, які вже
    відправлялися; при бездіяльності користувача — пауза;
  * порожній/одноколірний екран не відправляється ніколи.
"""
from __future__ import annotations

from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

import cv2
import numpy as np

SIG_W, SIG_H = 64, 40
CELL_DELTA = 12                 # зміна кольору клітинки (макс. по каналах), що вважається «змінилася»
SAME_FRAC = 0.04                # < 4% клітинок змінилося -> той самий екран (кеш)
NOVEL_FRAC = 0.06               # авто: новий екран для ШІ, якщо змінилося >= 6% клітинок
                                #   (нове фото навіть 400×300 на екрані 1440×900 дає ~9%,
                                #    відео-плитки Zoom / годинник / курсор — < 3%)
UNCHANGED_FRAC = 0.003          # авто: кадр не змінився взагалі (пропуск навіть пошуку)
CACHE_SIZE = 40


def signature(img_bgr: np.ndarray) -> np.ndarray:
    """Кольоровий «відбиток» екрана 64×40 (колір важливий: H&E-препарати схожі за яскравістю)."""
    if img_bgr.ndim == 2:
        img_bgr = cv2.cvtColor(img_bgr, cv2.COLOR_GRAY2BGR)
    return cv2.resize(img_bgr, (SIG_W, SIG_H), interpolation=cv2.INTER_AREA)


def diff_frac(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> float:
    """Частка клітинок, що помітно змінилися."""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    d = cv2.absdiff(a, b)
    if d.ndim == 3:
        d = d.max(axis=2)
    return float((d > CELL_DELTA).mean())


def is_blank(img_bgr: np.ndarray) -> bool:
    small = cv2.resize(img_bgr, (128, 80), interpolation=cv2.INTER_AREA)
    return float(small.std()) < 6.0


class AIGuard:
    def __init__(self) -> None:
        self._cache: Deque[Tuple[np.ndarray, Dict]] = deque(maxlen=CACHE_SIZE)
        self._sent: Deque[np.ndarray] = deque(maxlen=CACHE_SIZE)
        self.session_calls = 0
        self.session_cost = 0.0

    # -------------------------------------------------------------- кеш
    def cached(self, sig: np.ndarray) -> Optional[Dict]:
        best, best_d = None, 1.0
        for s, res in self._cache:
            d = diff_frac(sig, s)
            if d < best_d:
                best, best_d = res, d
        return best if best_d < SAME_FRAC else None

    def store(self, sig: np.ndarray, result: Dict) -> None:
        self._cache.append((sig, result))

    # -------------------------------------------------------------- рішення
    def auto_decision(self, sig: np.ndarray, idle_s: float, idle_limit_s: float) -> Tuple[bool, str]:
        """(можна, причина-якщо-ні) для авто-режиму."""
        if idle_limit_s > 0 and idle_s >= idle_limit_s:
            return False, "idle"
        if any(diff_frac(sig, s) < NOVEL_FRAC for s in self._sent):
            return False, "seen"
        return True, ""

    def mark_sent(self, sig: np.ndarray) -> None:
        self._sent.append(sig)
        self.session_calls += 1

    def add_cost(self, usd: float) -> None:
        self.session_cost += float(usd or 0.0)
