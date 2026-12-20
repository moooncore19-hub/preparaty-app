"""Фоновий потік: індексація, знімок екрана, пошук, ШІ-здогадка."""
from __future__ import annotations

import os
import threading
import time
import traceback
from typing import Dict, List, Optional

import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from . import ai, ocr
from .questions import QuestionBank, has_mcq, load_bank, numbered_lines, question_lines, text_key
from .aiguard import AIGuard, NOVEL_FRAC, UNCHANGED_FRAC, diff_frac, is_blank, signature

SMALL_CHANGE_RESCAN = 5.0
from .capture import Capturer
from .db import Database
from .idle import seconds_since_input
from .matcher import QUERY_MAX_SIDE, Matcher
from .paths import bundled_data_dir, index_cache_path

AI_SKIP_TEXT = {"idle": "ШІ на паузі: немає активності", "seen": ""}


class Engine(QObject):
    status = Signal(str, str)            # текст, рівень: info|busy|ok|warn|error
    indexed = Signal(int, int)           # зображень, препаратів
    result = Signal(dict)
    ai_result = Signal(dict)
    ai_error = Signal(int, str)          # frame_id, текст
    usage = Signal(int, float)           # запитів за сесію, вартість за сесію ($)
    q_ready = Signal(int, int, str)      # питань, підпитань, стан OCR
    q_result = Signal(dict)
    q_ai_result = Signal(dict)
    q_ai_error = Signal(int, str)

    def __init__(self) -> None:
        super().__init__()
        self.db: Optional[Database] = None
        self.matcher = Matcher()
        self.capturer = Capturer("auto")
        self.guard = AIGuard()
        self._last_sig: Optional[np.ndarray] = None    # останній оброблений кадр
        self._last_match_t = 0.0
        self._frame = 0
        self._catalog = ""
        self.bank: Optional[QuestionBank] = None
        self._q_catalog = ""
        self._q_last_sig: Optional[np.ndarray] = None
        self._q_last_t = 0.0
        self._q_cache: Dict[str, Dict] = {}
        self._q_sent: set = set()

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

    @Slot()
    def load_questions(self) -> None:
        try:
            self.bank = load_bank(bundled_data_dir())
            if self.bank is None:
                self.q_ready.emit(0, 0, "Файл питань не знайдено")
                return
            self._q_catalog = self.bank.catalog()
            self.q_ready.emit(len(self.bank.questions), self.bank.n_subs, ocr.status_text())
        except Exception as e:
            traceback.print_exc()
            self.q_ready.emit(0, 0, f"Помилка бази питань: {e}")

    def _grab(self, job: Dict):
        self.capturer.method = job.get("capture", "auto")
        shot = self.capturer.grab(job["rect"])
        img = shot.image
        rx, ry = job["rect"][0], job["rect"][1]
        for (x, y, w, h) in job.get("masks", []):
            x, y = int((x - rx) * shot.scale), int((y - ry) * shot.scale)
            w, h = int(w * shot.scale), int(h * shot.scale)
            img[max(0, y):max(0, y + h), max(0, x):max(0, x + w)] = 0
        return shot, img

    # ------------------------------------------------------------ питання
    @Slot(dict)
    def scan_questions(self, job: Dict) -> None:
        if self.bank is None:
            self.q_result.emit({"skipped": True, "reason": "not_ready"})
            return
        try:
            auto = bool(job.get("auto"))
            t0 = time.perf_counter()
            shot, img = self._grab(job)
            sig = signature(img)
            frac = diff_frac(sig, self._q_last_sig)
            unchanged = frac < UNCHANGED_FRAC or (
                auto and frac < NOVEL_FRAC
                and time.monotonic() - self._q_last_t < float(job.get("small_rescan_sec", SMALL_CHANGE_RESCAN)))
            if auto and unchanged:
                self.q_result.emit({"skipped": True, "reason": "unchanged"})
                return
            self._q_last_sig = sig
            self._q_last_t = time.monotonic()
            self._frame += 1
            frame = self._frame
            texts: List[str] = []
            ocr_ok = ocr.usable()
            ocr_err = ""
            if ocr_ok:
                try:
                    texts = [t for t, _ in ocr.recognize(img)]
                except Exception as e:
                    traceback.print_exc()
                    ocr_ok, ocr_err = False, str(e)
            matches = self.bank.match(texts) if texts else []
            res = {"frame": frame, "matches": matches, "time": time.perf_counter() - t0, "auto": auto,
                   "ocr": ocr_ok, "ocr_error": ocr_err, "n_lines": len(texts), "ai_pending": False}
            ai_ok = bool(job.get("ai_enabled") and job.get("api_key"))
            covered = set()
            for m in matches:
                covered |= set(range(m["line"], m["line"] + m["span"]))
            qlines = [i for i in question_lines(texts) if i not in covered]
            mcq = has_mcq(texts)
            want = False
            if not ocr_ok:
                want = not auto or (job.get("ai_in_auto") and not is_blank(img) and frac >= NOVEL_FRAC)
            elif auto:
                want = bool(job.get("ai_in_auto")) and bool(qlines or mcq)
            else:
                nlines = [i for i in numbered_lines(texts) if i not in covered]
                want = bool(qlines or mcq or nlines or not matches)
            if want and not ai_ok:
                res["ai_hint"] = bool(qlines or mcq or not matches)
                want = False
            if want and auto:
                idle_limit = float(job.get("idle_pause_min", 10)) * 60.0
                if idle_limit > 0 and seconds_since_input() > idle_limit:
                    res["ai_note"] = AI_SKIP_TEXT["idle"]
                    want = False
            cached = None
            if want:
                known = [m["qid"] for m in matches]
                if ocr_ok and texts:
                    key = "t:" + text_key(texts)
                    payload = {"text": "\n".join(texts)}
                else:
                    key = "i:" + sig.tobytes().hex()[:64]
                    payload = {"img": img.copy()}
                if key in self._q_cache:
                    cached = dict(self._q_cache[key], frame=frame, cached=True, time=0.0)
                    res["ai_pending"] = True
                elif key in self._q_sent and auto:
                    pass                                      # уже питали — відповідь ще в дорозі
                else:
                    self._q_sent.add(key)
                    self.guard.session_calls += 1
                    res["ai_pending"] = True
                    threading.Thread(target=self._run_q_ai, daemon=True,
                                     args=(frame, key, payload, known, job["api_key"], job["model"])).start()
            self.q_result.emit(res)
            if cached:
                self.q_ai_result.emit(cached)
        except Exception as e:
            traceback.print_exc()
            self.q_result.emit({"skipped": True, "reason": "error", "error": str(e)})

    def _run_q_ai(self, frame: int, key: str, payload: Dict, known: List[str], api_key: str, model: str) -> None:
        try:
            r = ai.answer_questions(api_key, model, self._q_catalog, text=payload.get("text"),
                                    img_bgr=payload.get("img"), known=known)
            self.guard.add_cost(r.get("cost", 0.0))
            self._q_cache[key] = {"items": r["items"], "mode": r.get("mode")}
            if len(self._q_cache) > 200:
                self._q_cache.pop(next(iter(self._q_cache)))
            r["frame"] = frame
            self.q_ai_result.emit(r)
        except Exception as e:
            self._q_sent.discard(key)
            self.q_ai_error.emit(frame, str(e))
        finally:
            self.usage.emit(self.guard.session_calls, self.guard.session_cost)

    # ------------------------------------------------------------ сканування
    @Slot(dict)
    def scan(self, job: Dict) -> None:
        """job: rect, masks, auto, quality, min_inliers, capture, ai_enabled, ai_in_auto,
        api_key, model, idle_pause_min."""
        if self.db is None or not self.matcher.ready:
            self.result.emit({"skipped": True, "reason": "not_ready"})
            return
        try:
            auto = bool(job.get("auto"))
            t0 = time.perf_counter()
            shot, img = self._grab(job)

            sig = signature(img)
            frac_last = diff_frac(sig, self._last_sig)
            # дрібні зміни (відео-плитки Zoom, курсор, годинник) перезапускають пошук не частіше
            # ніж раз на small_rescan_sec с (налаштовується; 0 — на кожному такті)
            unchanged = frac_last < UNCHANGED_FRAC or (
                auto and frac_last < NOVEL_FRAC
                and time.monotonic() - self._last_match_t < float(job.get("small_rescan_sec", SMALL_CHANGE_RESCAN)))
            if auto and unchanged:
                self.result.emit({"skipped": True, "reason": "unchanged"})
                return

            ai_ok = bool(job.get("ai_enabled") and job.get("api_key"))

            self._last_sig = sig
            self._last_match_t = time.monotonic()
            self._frame += 1
            max_side = QUERY_MAX_SIDE if job.get("quality", "high") == "high" else 2000
            matches, _st = self.matcher.find(img, max_side=max_side,
                                             min_inliers=int(job.get("min_inliers", 10)))
            out: List[Dict] = []
            for m in matches:
                for eid in self.db.image_to_entries.get(m.image_id, []):
                    out.append({"entry_id": eid, "image": m.image_id, "confidence": m.confidence,
                                "inliers": m.inliers, "box": m.box})
            res = {"frame": self._frame, "matches": out, "time": time.perf_counter() - t0,
                   "method": shot.method, "auto": auto, "ai_pending": False}
            cached = None
            if not out:
                if job.get("ai_enabled") and not job.get("api_key"):
                    res["ai_hint"] = True
                elif ai_ok:
                    cached = self._decide_ai(res, img, sig, job, ai_ok=ai_ok)
            self.result.emit(res)
            if cached:
                self.ai_result.emit(cached)   # після result, щоб інтерфейс уже знав номер кадру
        except Exception as e:
            traceback.print_exc()
            self.result.emit({"skipped": True, "reason": "error", "error": str(e)})

    def _decide_ai(self, res: Dict, img: np.ndarray, sig: np.ndarray, job: Dict,
                   ai_ok: bool) -> Optional[Dict]:
        """Запускає запит до ШІ, якщо він потрібен і дозволений. Повертає відповідь із кешу (без запиту)."""
        if not ai_ok:
            return None
        frame = res["frame"]
        auto = bool(job.get("auto"))
        if is_blank(img):
            return None
        cached = self.guard.cached(sig)
        if cached is not None:
            r = dict(cached)
            r.update(frame=frame, cached=True, time=0.0)
            res["ai_pending"] = True
            return r
        if auto:
            if not job.get("ai_in_auto"):
                return None
            idle_limit = float(job.get("idle_pause_min", 10)) * 60.0
            ok, why = self.guard.auto_decision(sig, seconds_since_input(), idle_limit)
            if not ok:
                if AI_SKIP_TEXT.get(why):
                    res["ai_note"] = AI_SKIP_TEXT[why]
                return None
        self.guard.mark_sent(sig)
        res["ai_pending"] = True
        threading.Thread(target=self._run_ai, daemon=True,
                         args=(frame, img.copy(), sig, job["api_key"], job["model"],
                               bool(job.get("ai_deep", True)))).start()
        return None

    def _run_ai(self, frame: int, img: np.ndarray, sig: np.ndarray, key: str, model: str,
                deep: bool = True) -> None:
        try:
            r = ai.guess(img, key, model, self._catalog, deep=deep)
            self.guard.add_cost(r.get("cost", 0.0))
            self.guard.store(sig, {"items": r.get("items", [])})
            r["frame"] = frame
            self.ai_result.emit(r)
        except Exception as e:
            self.ai_error.emit(frame, str(e))
        finally:
            self.usage.emit(self.guard.session_calls, self.guard.session_cost)
