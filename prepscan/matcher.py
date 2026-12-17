"""Рушій розпізнавання: шукає зображення з бази на знімку екрана.

Метод: SIFT-ознаки + FLANN-пошук по всій базі одразу + геометрична перевірка
(RANSAC, перенесення/масштаб). Працює з кількома препаратами на одному екрані,
стійкий до масштабу, обрізання, стиснення JPEG та зміни яскравості.
"""
from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from concurrent.futures import ThreadPoolExecutor

INDEX_VERSION = 3
REF_MAX_SIDE = 800          # розмір еталонних зображень для індексу
REF_FEATURES = 700          # ключових точок на еталон
COARSE_LEVELS = [(260, 200)]  # (розмір, точок) — додаткові ознаки для дрібних зображень
QUERY_MAX_SIDE = 3200       # скріншот зменшується до цього розміру (висока точність)
RATIO = 0.8                 # тест Лоу (з найближчим сусідом з ІНШОГО зображення)
MIN_VOTES = 6
MIN_INLIERS = 10


_POOL_SIZE = max(1, min(8, (os.cpu_count() or 2)))
_POOL: Optional[ThreadPoolExecutor] = None


def _pool() -> ThreadPoolExecutor:
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(_POOL_SIZE, thread_name_prefix="knn")
    return _POOL


@dataclass
class Match:
    image_id: str
    inliers: int
    votes: int
    confidence: float                       # 0..1
    box: Tuple[int, int, int, int]          # x, y, w, h у координатах скріншота
    scale: float


@dataclass
class _Index:
    ids: List[str]
    sizes: np.ndarray            # (M, 2) w, h еталонів після зменшення
    pts: np.ndarray              # (N, 2) координати точок
    desc: np.ndarray             # (N, 128) float32
    owner: np.ndarray            # (N,) int32 індекс зображення
    signature: str = ""


def _sift(nfeatures: int = 0):
    return cv2.SIFT_create(nfeatures=nfeatures)


def _load_gray(path: str) -> Optional[np.ndarray]:
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    return img


def _resize_max(img: np.ndarray, max_side: int) -> Tuple[np.ndarray, float]:
    h, w = img.shape[:2]
    s = min(1.0, max_side / float(max(h, w)))
    if s < 1.0:
        img = cv2.resize(img, (int(round(w * s)), int(round(h * s))), interpolation=cv2.INTER_AREA)
    return img, s


def _signature(items: Sequence[Tuple[str, str]]) -> str:
    h = hashlib.sha1()
    h.update(str(INDEX_VERSION).encode())
    for iid, path in items:
        h.update(iid.encode())
        try:
            with open(path, "rb") as f:
                h.update(hashlib.sha1(f.read()).digest())
        except OSError:
            h.update(b"missing")
    return h.hexdigest()


class Matcher:
    def __init__(self) -> None:
        self._idx: Optional[_Index] = None
        self._flann = None
        self._sift_q = _sift(0)

    # ------------------------------------------------------------------ індекс
    @property
    def ready(self) -> bool:
        return self._idx is not None and len(self._idx.ids) > 0

    def build(self, items: Sequence[Tuple[str, str]], cache_path: Optional[str] = None,
              progress=None, bundled_path: Optional[str] = None) -> None:
        """items: [(image_id, шлях_до_файлу)]. Кешує індекс у .npz.
        bundled_path — готовий індекс, вбудований у застосунок (перевіряється підписом)."""
        sig = _signature(items)
        if self._try_load(cache_path, sig):
            return
        if self._try_load(bundled_path, sig):
            if cache_path:              # незжатий кеш відкривається швидше
                try:
                    self.save(cache_path)
                except Exception:
                    pass
            return
        sift = _sift(REF_FEATURES)
        ids: List[str] = []
        sizes, pts, desc, owner = [], [], [], []
        for k, (iid, path) in enumerate(items):
            if progress:
                progress(k, len(items))
            g = _load_gray(path)
            if g is None:
                continue
            g, _ = _resize_max(g, REF_MAX_SIDE)
            kps, d = sift.detectAndCompute(g, None)
            if d is None or len(kps) < 8:
                continue
            p = np.array([kp.pt for kp in kps], np.float32)
            d = d.astype(np.float32)
            # додаткові «грубі» ознаки із зменшеної копії — для дрібних зображень на екрані
            for side, nf in COARSE_LEVELS:
                gs, f = _resize_max(g, side)
                if f >= 0.99:
                    continue
                k2, d2 = _sift(nf).detectAndCompute(gs, None)
                if d2 is not None and len(k2):
                    p = np.vstack([p, np.array([kp.pt for kp in k2], np.float32) / f])
                    d = np.vstack([d, d2.astype(np.float32)])
            j = len(ids)
            ids.append(iid)
            sizes.append((g.shape[1], g.shape[0]))
            pts.append(p)
            desc.append(d)
            owner.append(np.full(len(p), j, np.int32))
        if progress:
            progress(len(items), len(items))
        idx = _Index(ids, np.array(sizes, np.int32).reshape(-1, 2),
                     np.concatenate(pts) if pts else np.zeros((0, 2), np.float32),
                     np.concatenate(desc) if desc else np.zeros((0, 128), np.float32),
                     np.concatenate(owner) if owner else np.zeros((0,), np.int32), sig)
        self._set_index(idx)
        if cache_path:
            try:
                self.save(cache_path)
            except Exception:
                pass

    def _try_load(self, path: Optional[str], sig: str) -> bool:
        if not path or not os.path.exists(path):
            return False
        try:
            z = np.load(path, allow_pickle=False)
            if str(z["signature"]) != sig:
                return False
            self._set_index(_Index([str(x) for x in z["ids"]], z["sizes"], z["pts"],
                                   z["desc"].astype(np.float32), z["owner"], sig))
            return True
        except Exception:
            return False

    def save(self, path: str, compressed: bool = False) -> None:
        idx = self._idx
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp.npz"
        (np.savez_compressed if compressed else np.savez)(
            tmp, ids=np.array(idx.ids), sizes=idx.sizes, pts=idx.pts,
            desc=np.clip(np.rint(idx.desc), 0, 255).astype(np.uint8), owner=idx.owner,
            signature=np.array(idx.signature))
        os.replace(tmp, path)

    def _set_index(self, idx: _Index) -> None:
        self._idx = idx
        # cv2.flann.Index відпускає GIL під час пошуку -> можна шукати паралельно шматками
        self._flann = cv2.flann.Index(np.ascontiguousarray(idx.desc, np.float32),
                                      dict(algorithm=1, trees=4))

    def _knn(self, q: np.ndarray, k: int = 5) -> Tuple[np.ndarray, np.ndarray]:
        """Повертає (індекси, квадрати відстаней) форми (N, k)."""
        params = dict(checks=48)
        n = len(q)
        workers = _POOL_SIZE if n >= 4000 else 1
        if workers <= 1:
            return self._flann.knnSearch(q, k, params=params)
        parts = np.array_split(q, workers)
        res = list(_pool().map(lambda c: self._flann.knnSearch(c, k, params=params), parts))
        return np.vstack([r[0] for r in res]), np.vstack([r[1] for r in res])

    # ------------------------------------------------------------------ пошук
    def find(self, screen_bgr: np.ndarray, mask_rects: Sequence[Tuple[int, int, int, int]] = (),
             max_side: int = QUERY_MAX_SIDE, min_inliers: int = MIN_INLIERS) -> Tuple[List[Match], Dict]:
        """Повертає знайдені збіги (найкращі першими) та статистику."""
        t0 = time.perf_counter()
        stats: Dict = {}
        if not self.ready:
            return [], stats
        gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY) if screen_bgr.ndim == 3 else screen_bgr
        for (x, y, w, h) in mask_rects:
            gray[max(0, y):max(0, y + h), max(0, x):max(0, x + w)] = 0
        small, s = _resize_max(gray, max_side)
        kps, d = self._sift_q.detectAndCompute(small, None)
        stats["keypoints"] = 0 if kps is None else len(kps)
        if d is None or len(kps) < 8:
            stats["time"] = time.perf_counter() - t0
            return [], stats
        qpts = np.array([kp.pt for kp in kps], np.float32) / s
        nn_idx, nn_d = self._knn(np.ascontiguousarray(d, np.float32), 5)
        idx = self._idx
        owner = idx.owner
        valid = nn_idx[:, 0] >= 0
        nn_idx, nn_d = nn_idx[valid], nn_d[valid]
        qids = np.nonzero(valid)[0]
        own = owner[np.clip(nn_idx, 0, len(owner) - 1)]
        o1 = own[:, 0]
        other = (own != o1[:, None]) & (nn_idx >= 0)
        has_other = other.any(axis=1)
        first_other = np.argmax(other, axis=1)
        d2 = nn_d[np.arange(len(nn_d)), first_other]
        # тест Лоу на квадратах відстаней: d1 < RATIO^2 * d2 (сусід з ІНШОГО зображення)
        keep = ~has_other | (nn_d[:, 0] < (RATIO * RATIO) * d2)
        cand: Dict[int, List[Tuple[int, int]]] = {}
        for qi, ti, oj in zip(qids[keep].tolist(), nn_idx[keep, 0].tolist(), o1[keep].tolist()):
            cand.setdefault(oj, []).append((qi, ti))
        ranked = sorted(cand.items(), key=lambda kv: -len(kv[1]))[:12]
        results: List[Match] = []
        for j, pairs in ranked:
            if len(pairs) < MIN_VOTES:
                break
            # один ключ скріншота -> одна точка еталона
            seen_q, seen_t, clean = set(), set(), []
            for qi, ti in pairs:
                if qi in seen_q or ti in seen_t:
                    continue
                seen_q.add(qi); seen_t.add(ti); clean.append((qi, ti))
            if len(clean) < MIN_VOTES:
                continue
            src = idx.pts[[t for _, t in clean]]
            dst = qpts[[q for q, _ in clean]]
            M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC,
                                                 ransacReprojThreshold=6.0 / s,
                                                 maxIters=2000, confidence=0.995)
            if M is None or inl is None:
                continue
            n_in = int(inl.sum())
            if n_in < min_inliers:
                continue
            scale = float(np.hypot(M[0, 0], M[1, 0]))
            angle = abs(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
            if not (0.08 <= scale <= 12.0) or angle > 20:
                continue
            w, h = idx.sizes[j]
            corners = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
            pc = corners @ M[:, :2].T + M[:, 2]
            x0, y0 = pc.min(0)
            x1, y1 = pc.max(0)
            box = (int(x0), int(y0), int(x1 - x0), int(y1 - y0))
            # точки-інлаєри мають покривати помітну частину еталона (захист від випадкових збігів)
            ip = src[inl.ravel().astype(bool)]
            spread = (np.ptp(ip[:, 0]) * np.ptp(ip[:, 1])) / float(max(1, w * h))
            if spread < 0.01 and n_in < 3 * min_inliers:
                continue
            conf = float(min(0.99, 1.0 - 0.2 * np.exp(-(n_in - min_inliers) / 10.0)))
            results.append(Match(idx.ids[j], n_in, len(clean), conf, box, scale))
        results = _suppress_overlaps(results)
        stats["time"] = time.perf_counter() - t0
        return results, stats


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    u = aw * ah + bw * bh - inter
    return inter / u if u > 0 else 0.0


def _suppress_overlaps(ms: List[Match]) -> List[Match]:
    """Якщо два еталони знайдено в тому самому місці — лишаємо сильніший,
    але дуже близькі за силою (≥85%) теж лишаємо як альтернативу."""
    ms = sorted(ms, key=lambda m: -m.inliers)
    keep: List[Match] = []
    for m in ms:
        clash = [k for k in keep if _iou(k.box, m.box) > 0.5]
        if clash and m.inliers < 0.85 * clash[0].inliers:
            continue
        keep.append(m)
    return keep
