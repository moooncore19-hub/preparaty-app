"""Стеження за екраном в авто-режимі.

Екран перевіряється часто (двічі на секунду) і порівнюється з кадром, який сканували востаннє,
точно — по пікселях. Змінився хоч один піксель — буде нове сканування:

  * одразу, щойно зображення заспокоїлось (перегорнули сторінку, перемкнули слайд, з'явився рядок);
  * якщо екран рухається безперервно (відео, камери в Zoom) — раз на «інтервал»;
  * дрібниця, яка блимає на одному місці й нічого не змінює в результаті (курсор введення, годинник,
    індикатор), після першої ж перевірки запам'ятовується і більше сканування не запускає.

Жодних платних запитів цей модуль не робить — він лише вирішує, чи шукати заново (це безкоштовно).
"""
from __future__ import annotations

import time
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

CELL = 16                 # клітинка сітки змін, px
SPOT_CELLS = 40           # зміна не більша за стільки клітинок — «дрібна» (курсор, годинник, значок)
SETTLE_WAIT = 0.12        # с: пауза перед повторним знімком — перевірка, що зображення вже не рухається
TINY_GAP = 2.0            # с: дрібні зміни запускають сканування не частіше (запобіжник для процесора)
MOTION_MEM = 3.0          # с: скільки пам'ятаємо, де на екрані безперервний рух (відео)
MOVING_MIN = 12           # рух у не більше ніж стількох клітинках — дрібниця (курсор, значок), на нього не чекаємо
PERSIST = 4.0             # с: рух, що триває довше, вважаємо «відео» (а не прокручуванням чи анімацією)
SAME_RUNS = 3             # стільки сканувань поспіль без нового результату — далі теж не частіше TINY_GAP

Rect = Tuple[int, int, int, int]
Grab = Callable[[], Tuple[np.ndarray, List[Rect]]]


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


def _grow(g: np.ndarray, k: int = 3) -> np.ndarray:
    return cv2.dilate(g.astype(np.uint8), np.ones((k, k), np.uint8)) > 0


def _boxes(g: np.ndarray) -> np.ndarray:
    """Кожну зв'язну пляму доповнює до прямокутника (вікно з відео — прямокутник, а рухається в ньому
    не кожен піксель)."""
    n, _lab, stats, _c = cv2.connectedComponentsWithStats(g.astype(np.uint8), connectivity=8)
    out = np.zeros(g.shape, bool)
    for i in range(1, n):
        x, y, w, h = (int(v) for v in stats[i, :4])
        out[y:y + h, x:x + w] = True
    return out


class Watch:
    """Стан стеження для однієї вкладки."""

    def __init__(self) -> None:
        self.ref: Optional[np.ndarray] = None      # кадр, який сканували востаннє
        self.ref_masks: List[Rect] = []
        self.ref_t = 0.0
        self.ignore: Optional[np.ndarray] = None   # клітинки з «блиманням», що нічого не змінює
        self.motion_t: Optional[np.ndarray] = None  # коли в клітинці востаннє бачили рух
        self.motion_0: Optional[np.ndarray] = None  # … і коли цей рух почався
        self.last_key: object = None               # підсумок останнього сканування
        self.same_runs = 0                         # скільки сканувань поспіль нічого нового не дали
        self._trigger: Optional[np.ndarray] = None  # дрібна зміна, через яку запущено поточне сканування
        self._by_change = False
        self.force_at: Optional[float] = None      # коли пересканувати, навіть якщо екран не зміниться
        self.why = ""

    def reset(self) -> None:
        self.__init__()

    def _fresh(self, g: np.ndarray) -> np.ndarray:
        """Зміни поза вже відомим «блиманням»."""
        if self.ignore is not None and self.ignore.shape == g.shape:
            return g & ~self.ignore
        return g

    def decide(self, img: np.ndarray, masks: List[Rect], interval: float, regrab: Grab,
               now: Optional[float] = None) -> Tuple[bool, np.ndarray, List[Rect]]:
        """Чи сканувати зараз. Повертає (так/ні, кадр для сканування, його маски); причина — у self.why."""
        now = time.monotonic() if now is None else now
        interval = max(0.5, float(interval))
        self._trigger = None
        self._by_change = False
        if self.force_at is not None and now >= self.force_at and self.ref is not None:
            self.force_at = None                    # відкладена перевірка (ШІ був на паузі)
            self.why = "retry"
            return True, img, masks
        if self.ref is not None and self.ref.shape == img.shape and cv2.norm(img, self.ref, cv2.NORM_INF) == 0:
            self.why = "same"                       # найчастіший випадок — екран не змінився; перевіряється миттєво
            return False, img, masks
        g = change_grid(img, self.ref, list(masks) + self.ref_masks) if self.ref is not None else None
        if g is None:
            self.why = "first"
            return True, img, masks
        if not g.any():
            self.why = "same"
            return False, img, masks
        if not self._fresh(g).any():
            self.why = "noise"
            return False, img, masks
        if int(g.sum()) <= SPOT_CELLS and now - self.ref_t < TINY_GAP:
            self.why = "tiny_wait"
            return False, img, masks
        # щось змінилося — дивимось, чи зображення ще рухається (середина прокручування, відео)
        time.sleep(SETTLE_WAIT)
        img2, masks2 = regrab()
        moving = change_grid(img2, img, list(masks) + list(masks2))
        total = change_grid(img2, self.ref, list(masks2) + self.ref_masks)
        if moving is None or total is None:
            self.why = "first"
            return True, img2, masks2
        fresh = self._fresh(total)
        if not fresh.any():
            self.why = "same" if not total.any() else "noise"
            return False, img2, masks2
        if moving.any():
            # Рух триває. Місця, де рухається безперервно вже не першу секунду (відео, камери Zoom),
            # пошук не запускають — для них є «інтервал». Якщо ж рухається щось іще (прокручування,
            # анімація) — чекаємо, поки зупиниться; а все, що змінилося поза відео і вже стоїть, — скануємо.
            if self.motion_t is None or self.motion_t.shape != moving.shape:
                self.motion_t = np.full(moving.shape, -1e9)
                self.motion_0 = np.full(moving.shape, -1e9)
            lost = (now - self.motion_t) > MOTION_MEM          # рух тут давно зупинився — відлік заново
            self.motion_0[moving & lost] = now
            self.motion_t[moving] = now
            video = ((now - self.motion_t) <= MOTION_MEM) & ((self.motion_t - self.motion_0) >= PERSIST)
            region = _boxes(_grow(video, 5)) if video.any() else video
            # курсор введення, що блимнув саме зараз, чи маленький індикатор — не «рух»: не чекаємо на них
            other = self._fresh(moving & ~region)
            if int(other.sum()) > MOVING_MIN and now - self.ref_t < interval:
                self.why = "moving"
                return False, img2, masks2
            fresh = fresh & ~region
            if other.any():
                fresh = fresh & ~_grow(other)
                if not fresh.any():                  # змінилося лише те, що блимає просто зараз
                    self.why = "tiny_wait"
                    return False, img2, masks2
        n = int(fresh.sum())
        due = now - self.ref_t >= interval
        if n == 0:                                   # змінюється лише «відео»
            if not due:
                self.why = "moving"
                return False, img2, masks2
            self.why = "interval"
            return True, img2, masks2
        gap = TINY_GAP if (n <= SPOT_CELLS or self.same_runs >= SAME_RUNS) else 0.0
        if now - self.ref_t < gap and not due:
            self.why = "tiny_wait" if n <= SPOT_CELLS else "calm"
            return False, img2, masks2
        self.why = "changed"
        self._by_change = True
        if n <= SPOT_CELLS:
            self._trigger = fresh
        return True, img2, masks2

    def commit(self, img: np.ndarray, masks: List[Rect], key: object, now: Optional[float] = None) -> None:
        """Після сканування: запам'ятати кадр і підсумок (key — що знайдено)."""
        same = self.last_key is not None and key == self.last_key
        if same:
            if self._trigger is not None:
                # дрібна зміна нічого не дала — це «блимання»; на тому самому місці більше не реагуємо
                add = _grow(self._trigger)
                self.ignore = add if (self.ignore is None or self.ignore.shape != add.shape) else (self.ignore | add)
            if self._by_change:
                self.same_runs += 1
        else:
            self.ignore = None                      # екран справді інший — старі «плями» вже не діють
            self.same_runs = 0
        self._trigger = None
        self._by_change = False
        self.last_key = key
        self.ref, self.ref_masks = img, list(masks)
        self.ref_t = time.monotonic() if now is None else now
