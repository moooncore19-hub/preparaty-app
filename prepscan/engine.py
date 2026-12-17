"""Фоновий потік: індексація, знімок екрана, пошук, ШІ-здогадка."""
from __future__ import annotations

import os
import threading
import time
import traceback
from typing import Dict, List, Optional

import cv2
import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from . import ai
from .capture import Capturer
from .db import Database
from .matcher import QUERY_MAX_SIDE, Matcher
from .paths import bundled_data_dir, index_cache_path

AI_AUTO_COOLDOWN = 12.0   # сек між запитами до ШІ в авто-режимі


class Engine(QObject):
    status = Signal(str, str)            # текст, рівень: info|busy|ok|warn|error
    indexed = Signal(int, int)           # зображень, препаратів
    result = Signal(dict)
    ai_result = Signal(dict)
    ai_error = Signal(int, str)          # frame_id, текст

    def __init__(self) -> None:
        super().__init__()
        self.db: Optional[Database] = None
        self.matcher = Matcher()
        self.capturer = Capturer("auto")
        self._last_sig: Optional[np.ndarray] = None
        self._frame = 0
        self._ai_busy = threading.Event()
        self._catalog = ""
        self._ai_last = 0.0

    # ------------------------------------------------------------ база
    @Slot(str)
    def load_db(self, folder: str) -> None:
        try:
            self.status.emit("Завантаження бази…", "busy")
            db = Database(folder)
            items = db.index_items()
            last = [0.0]

            def prog(k: int, n: int) -> None:
                now = time.monotonic()
                if now - last[0] > 0.25 or k == n:
                    last[0] = now
                    self.status.emit(f"Індексація бази (лише перший раз)… {int(100 * k / max(1, n))}%", "busy")

            bundled = os.path.join(folder, "index.npz") if folder == bundled_data_dir() else None
            self.matcher.build(items, cache_path=index_cache_path(), progress=prog,
                               bundled_path=bundled)
            self.db = db
            self._catalog = ai.build_catalog(db.entries)
            self._last_sig = None
            self.indexed.emit(len(items), len(db.entries))
        except Exception as e:
            traceback.print_exc()
            self.status.emit(f"Помилка бази: {e}", "error")

    # ------------------------------------------------------------ сканування
    @Slot(dict)
    def scan(self, job: Dict) -> None:
        """job: rect, masks(логічні), auto, quality, min_inliers, capture,
        ai_enabled, ai_in_auto, api_key, model."""
        if self.db is None or not self.matcher.ready:
            self.result.emit({"skipped": True, "reason": "not_ready"})
            return
        try:
            self.capturer.method = job.get("capture", "auto")
            t0 = time.perf_counter()
            shot = self.capturer.grab(job["rect"])
            t_cap = time.perf_counter() - t0
            img = shot.image
            rx, ry = job["rect"][0], job["rect"][1]
            masks = []
            for (x, y, w, h) in job.get("masks", []):
                masks.append((int((x - rx) * shot.scale), int((y - ry) * shot.scale),
                              int(w * shot.scale), int(h * shot.scale)))
            for (x, y, w, h) in masks:
                img[max(0, y):max(0, y + h), max(0, x):max(0, x + w)] = 0

            # пропуск незмінного кадру в авто-режимі
            sig = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (96, 60),
                             interpolation=cv2.INTER_AREA).astype(np.int16)
            changed = self._last_sig is None or float(np.abs(sig - self._last_sig).mean()) > 1.5
            self._last_sig = sig
            if job.get("auto") and not changed:
                self.result.emit({"skipped": True, "reason": "unchanged"})
                return

            self._frame += 1
            frame = self._frame
            max_side = QUERY_MAX_SIDE if job.get("quality", "high") == "high" else 2000
            matches, st = self.matcher.find(img, max_side=max_side,
                                            min_inliers=int(job.get("min_inliers", 10)))
            out: List[Dict] = []
            for m in matches:
                for eid in self.db.image_to_entries.get(m.image_id, []):
                    out.append({"entry_id": eid, "image": m.image_id, "confidence": m.confidence,
                                "inliers": m.inliers, "box": m.box})
            res = {"frame": frame, "matches": out, "time": time.perf_counter() - t0,
                   "capture_time": t_cap, "method": shot.method, "auto": bool(job.get("auto")),
                   "ai_pending": False}
            want_ai = (not out and job.get("ai_enabled") and job.get("api_key")
                       and (not job.get("auto") or job.get("ai_in_auto")))
            if want_ai and job.get("auto") and (self._ai_busy.is_set()
                                                or time.monotonic() - self._ai_last < AI_AUTO_COOLDOWN):
                want_ai = False
                self._last_sig = None   # повторимо цей кадр на наступному такті
            if want_ai:
                self._ai_last = time.monotonic()
                res["ai_pending"] = True
                self._ai_busy.set()
                threading.Thread(target=self._run_ai, daemon=True,
                                 args=(frame, img.copy(), job["api_key"], job["model"])).start()
            elif not out and job.get("ai_enabled") and not job.get("api_key"):
                res["ai_hint"] = True
            self.result.emit(res)
        except Exception as e:
            traceback.print_exc()
            self.result.emit({"skipped": True, "reason": "error", "error": str(e)})

    def _run_ai(self, frame: int, img: np.ndarray, key: str, model: str) -> None:
        try:
            r = ai.guess(img, key, model, self._catalog)
            r["frame"] = frame
            self.ai_result.emit(r)
        except Exception as e:
            self.ai_error.emit(frame, str(e))
        finally:
            self._ai_busy.clear()
