"""Фоновий потік: індексація, знімок екрана, пошук, ШІ-здогадка."""
from __future__ import annotations

import hashlib
import os
import re
import sys
import threading
from collections import deque
import time
import traceback
from typing import Dict, List, Optional

import cv2
import numpy as np
from PySide6.QtCore import QObject, Signal, Slot

from . import ai, ocr
from .questions import QuestionBank, load_bank, text_key, lead_number
from .aiguard import AIGuard, is_blank, signature
from .capture import Capturer
from .db import Database
from .idle import seconds_since_input
from .matcher import QUERY_MAX_SIDE, Matcher
from .paths import bundled_data_dir, index_cache_path, user_dir
from .version import __version__
from .watch import Watch, change_grid

AI_SKIP_TEXT = {"idle": "ШІ на паузі: немає активності", "seen": ""}
Q_AI_BURST = 5            # «Питання», авто: стільки запитів до ШІ можна зробити одразу один за одним…
Q_AI_REFILL = 6.0         # … а далі — не частіше одного на стільки секунд (запобіжник для витрат)


def _os_name() -> str:
    try:
        import platform
        if sys.platform == "darwin":
            return f"macOS {platform.mac_ver()[0]} {platform.machine()}"
        return platform.platform()
    except Exception:
        return sys.platform


def _has_content(img: np.ndarray) -> bool:
    """Чи є на знімку хоч щось, крім рівного фону (текст на білому аркуші — теж «щось»)."""
    g = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (480, 300), interpolation=cv2.INTER_AREA)
    return float((cv2.absdiff(g, np.full_like(g, int(np.median(g)))) > 20).mean()) > 0.0005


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
    q_asked = Signal(int)                # кадр, для якого ШІ відповідає на почуте питання
    q_check = Signal(bool, str)          # перевірка розпізнавання тексту: вдалося, пояснення

    def __init__(self) -> None:
        super().__init__()
        self.db: Optional[Database] = None
        self.matcher = Matcher()
        self.capturer = Capturer("auto")
        self.guard = AIGuard()
        self._w = Watch()                             # стеження за екраном: вкладка «Препарати»
        self._qw = Watch()                            # … і вкладка «Питання»
        self._frame = 0
        self._catalog = ""
        self.bank: Optional[QuestionBank] = None
        self._q_cache: Dict[str, Dict] = {}          # ключ → відповідь ШІ
        self._q_inflight: Dict[str, int] = {}        # ключ → кадр, якому показати відповідь
        self._q_img_keys: deque = deque(maxlen=40)   # (відбиток екрана, ключ) — коли текст не читається
        self._q_lock = threading.Lock()
        self._q_ocr_proven = False                   # розпізнавання вже знаходило питання з бази
        self._q_err_until = 0.0                      # авто: пауза після помилки ШІ
        self._q_tokens = float(Q_AI_BURST)           # авто: скільки запитів до ШІ можна зробити поспіль
        self._q_tok_t = time.monotonic()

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
            self._w.reset()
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
            self.q_ready.emit(len(self.bank.questions), self.bank.n_subs, ocr.status_text())
            # прогрів розпізнавання в окремому потоці: перше сканування не «висить», а база
            # препаратів тим часом завантажується як звичайно
            sample = os.path.join(bundled_data_dir(), "ui", "ocr_test.png")
            threading.Thread(target=ocr.warm_up, args=(sample,), daemon=True, name="ocr-warmup").start()
        except Exception as e:
            traceback.print_exc()
            self.q_ready.emit(0, 0, f"Помилка бази питань: {e}")

    @Slot()
    def check_ocr(self) -> None:
        """Перевірка розпізнавання на вбудованому зразку (кнопка в налаштуваннях)."""
        try:
            st = ocr.status()
            if not st.get("backend"):
                self.q_check.emit(False, ocr.status_text())
                return
            p = os.path.join(bundled_data_dir(), "ui", "ocr_test.png")
            img = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
            t0 = time.perf_counter()
            lines = [t for t, _ in ocr.recognize(img)]
            dt = time.perf_counter() - t0
            ok = bool(self.bank) and any(m["qid"] == "1-13.2" for m in self.bank.match(lines))
            read = " / ".join(lines)[:170] or "нічого"
            if ok:
                self.q_check.emit(True, f"Працює ({dt:.1f} с). Прочитано: «{read}»")
            else:
                self.q_check.emit(False, f"Питання зі зразка не впізнано. Прочитано: «{read}»")
        except Exception as e:
            traceback.print_exc()
            self.q_check.emit(False, f"Помилка розпізнавання: {type(e).__name__}: {e}")

    def _grab(self, job: Dict, neutral: bool = False):
        """Знімок екрана із зафарбованим власним вікном. neutral=True — зафарбовуємо кольором фону
        екрана, а не чорним: великий чорний прямокутник заважає розпізнаванню тексту поруч.
        Повертає (знімок, зображення, прямокутники власного вікна в пікселях зображення)."""
        self.capturer.method = job.get("capture", "auto")
        shot = self.capturer.grab(job["rect"])
        img = shot.image
        fill = 0
        if neutral and job.get("masks"):
            fill = np.median(img[::16, ::16].reshape(-1, img.shape[2]), axis=0).astype(img.dtype)
        rx, ry = job["rect"][0], job["rect"][1]
        pm = []
        H, W = img.shape[:2]
        for (x, y, w, h) in job.get("masks", []):
            # із запасом у кілька пікселів: рамка й тінь вікна — теж «своє», а не зміна на екрані
            x0, y0 = int((x - rx) * shot.scale) - 4, int((y - ry) * shot.scale) - 4
            x1, y1 = int((x - rx + w) * shot.scale) + 4, int((y - ry + h) * shot.scale) + 4
            x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
            if x1 > x0 and y1 > y0:
                img[y0:y1, x0:x1] = fill
                pm.append((x0, y0, x1 - x0, y1 - y0))
        return shot, img, pm

    def _poll(self, w: Watch, job: Dict, neutral: bool):
        """Авто-режим: знімок і порівняння з попереднім. Змінився хоч один піксель — повертає
        (знімок, зображення, маски), інакше None."""
        shot, img, pm = self._grab(job, neutral=neutral)
        return (shot, img, pm) if w.decide(img, pm) else None

    def _q_token(self) -> bool:
        """Авто-режим: чи можна зараз зробити ще один запит до ШІ (кілька поспіль, далі — з паузою)."""
        now = time.monotonic()
        self._q_tokens = min(float(Q_AI_BURST), self._q_tokens + (now - self._q_tok_t) / Q_AI_REFILL)
        self._q_tok_t = now
        if self._q_tokens >= 1.0:
            self._q_tokens -= 1.0
            return True
        return False

    # ------------------------------------------------------------ питання
    @Slot(dict)
    def scan_questions(self, job: Dict) -> None:
        if self.bank is None:
            self.q_result.emit({"skipped": True, "reason": "not_ready"})
            return
        scanned = None
        try:
            auto = bool(job.get("auto"))
            t0 = time.perf_counter()
            if auto:
                got = self._poll(self._qw, job, neutral=True)
                if got is None:
                    self.q_result.emit({"skipped": True, "reason": "unchanged", "why": self._qw.why})
                    return
                shot, img, pm = got
                t0 = time.perf_counter()
            else:
                shot, img, pm = self._grab(job, neutral=True)
            g = change_grid(img, self._qw.ref, pm + self._qw.ref_masks) if self._qw.ref is not None else None
            same_screen = g is not None and int(g.sum()) <= 6        # не змінилося нічого, крім курсора введення
            if not auto and job.get("page_if_same") and same_screen:
                # той самий екран, відповідь довша за вікно — вікно покаже наступну частину
                self.q_result.emit({"skipped": True, "reason": "same_screen"})
                return
            scanned = (img, pm)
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
            r0 = self.bank.resolve(texts) if texts else {"found": [], "rest": []}
            found, rest = r0["found"], r0["rest"]      # усе з бази і питання, яких у базі немає
            matches = [m for m in found if not m.get("hidden")]
            res = {"frame": frame, "matches": matches, "time": time.perf_counter() - t0, "auto": auto,
                   "same_screen": same_screen, "why": self._qw.why if auto else "manual",
                   "ocr": ocr_ok, "ocr_error": ocr_err, "n_lines": len(texts), "ai_pending": False}
            ai_ok = bool(job.get("ai_enabled") and job.get("api_key"))
            # «чистий» збіг — формулювання прочитано майже дослівно (а не вгадано за номером і схожими
            # літерами в спотвореному тексті): лише такий доводить, що розпізнаному тексту можна вірити
            strong = bool(ocr.status().get("cyrillic")) and any(m["score"] >= 0.9 for m in found)
            if strong:
                self._q_ocr_proven = True          # вбудоване розпізнавання на цьому комп'ютері читає добре
            # Спершу — база: її відповіді показуються одразу. ШІ потрібен, лише коли на екрані є ще щось:
            #   «text»  — самі лише питання, яких немає в базі (решта екрана — тільки контекст): коли на цьому ж
            #             екрані є чисто прочитані питання з бази (в авто-режимі — коли розпізнавання вже
            #             довело, що читає правильно);
            #   «image» — знімок: коли тексту немає або йому немає довіри — тоді ШІ дослівно виписує
            #             питання, а з базою їх зіставляє програма.
            want, mode = False, "text"
            trusted = ocr_ok and bool(texts) and (strong or (auto and self._q_ocr_proven and ocr.cyr_share(texts) >= 0.5))
            if matches and not rest:
                want = False                       # усе, що на екрані, є в базі
            elif not trusted:
                mode = "image"
                want = _has_content(img)
            else:
                want = bool(rest) or not auto
            if want and not ai_ok:
                if not auto or (job.get("ai_in_auto") and (mode == "image" or rest)):
                    res["ai_hint"] = True
                want = False
            # may_send — чи можна робити НОВИЙ (платний) запит; готову відповідь із кешу показуємо завжди
            may_send = True
            if want and auto:
                idle_limit = float(job.get("idle_pause_min", 10)) * 60.0
                if not job.get("ai_in_auto"):
                    may_send = False
                elif idle_limit > 0 and seconds_since_input() > idle_limit:
                    res["ai_note"] = AI_SKIP_TEXT["idle"]
                    may_send = False
                elif time.monotonic() < self._q_err_until:
                    may_send = False                          # щойно була помилка ШІ — не спамимо запитами
                    self._qw.force_at = self._q_err_until + 0.5   # … але цей екран потім перевіримо ще раз
            cached = None
            send = False
            key = ""
            payload: Dict = {}
            if want:
                if mode == "text":
                    key = "t:" + text_key(rest or texts)
                    payload = {"text": "\n".join(texts), "rest": rest, "lines": texts,
                               "known": [self.bank.by_id[m["qid"]].text for m in found]}
                else:
                    raw, have_raw = texts, bool(texts)
                    if not raw and not ocr_err and ocr.status().get("backend"):
                        try:      # розпізнавання без кирилиці: текст непридатний для пошуку, але за ним
                            raw = [t for t, _ in ocr.recognize(img)]      # видно, чи змінився екран
                            have_raw = True
                        except Exception:
                            raw = []
                    key = self._q_img_key(img, raw, have_raw, frame, auto)
                    payload = {"img": img.copy()}
                    if not key:
                        want = False            # авто: на екрані немає тексту — питати ШІ нема про що
            if want:
                with self._q_lock:
                    if key in self._q_cache:
                        cached = dict(self._q_cache[key], frame=frame, cached=True, time=0.0)
                    elif key in self._q_inflight:
                        self._q_inflight[key] = frame         # запит уже в дорозі — покажемо цьому кадру
                    elif not may_send:
                        want = False
                    elif auto and not self._q_token():
                        # авто: кілька нових екранів поспіль ШІ вже прочитав — коротка пауза (витрати);
                        # цей екран перевіримо ще раз за кілька секунд, навіть якщо він не зміниться
                        want = False
                        res["ai_note"] = "ШІ: коротка пауза між запитами…"
                        self._qw.force_at = time.monotonic() + Q_AI_REFILL * (1.0 - self._q_tokens) + 0.2
                    else:
                        self._q_inflight[key] = frame
                        send = True
                        res.pop("ai_note", None)
            if want:
                res.pop("ai_note", None)
            res["ai_pending"] = want
            res["ai_mode"] = mode
            self._diag_scan(res, texts, found, mode if want else "-", ocr_err)
            self._qw.commit(img, pm)
            scanned = None
            # спершу результат сканування, потім (у фоні) запит до ШІ — щоб відповідь ШІ ніколи
            # не прийшла у вікно раніше за результат, якого вона стосується
            self.q_result.emit(res)
            if cached:
                self.q_ai_result.emit(cached)
            if want and send:
                self.guard.session_calls += 1
                threading.Thread(target=self._run_q_ai, daemon=True,
                                 args=(frame, key, mode, payload, job["api_key"], job["model"])).start()
        except Exception as e:
            traceback.print_exc()
            if scanned is not None:                 # щоб той самий кадр не сканувався (з помилкою) знову й знову
                self._qw.commit(scanned[0], scanned[1])
            self.q_result.emit({"skipped": True, "reason": "error", "error": str(e)})

    @Slot(dict)
    def ask_text(self, job: Dict) -> None:
        """Питання, почуте голосом, якого немає в базі: відповідає ШІ (з тим самим кешем)."""
        self._frame += 1
        frame, text = self._frame, str(job["text"])
        key = "v:" + text_key([text])
        self.q_asked.emit(frame)
        with self._q_lock:
            cached = dict(self._q_cache[key], frame=frame, cached=True, time=0.0) if key in self._q_cache else None
            busy = key in self._q_inflight
            if cached is None:
                self._q_inflight[key] = frame
        if cached is not None:
            self.q_ai_result.emit(cached)
        elif not busy:
            self.guard.session_calls += 1
            threading.Thread(target=self._run_q_ai, daemon=True,
                             args=(frame, key, "text", {"text": text, "rest": [text], "lines": []},
                                   job["api_key"], job["model"])).start()

    def _q_img_key(self, img: np.ndarray, raw_lines: List[str], have_raw: bool, frame: int, auto: bool) -> str:
        """Ключ кешу, коли питання читає ШІ зі знімка: однаковий ключ — той самий екран, запит не повторюємо.
        Якщо розпізнавання дає хоч якийсь текст (без кирилиці — «кракозябри») — ключем є рядки цього
        тексту: вони змінюються разом з питанням і не залежать від камер Zoom чи годинника.
        В авто-режимі без жодного тексту на екрані повертає "" (нема чого читати).
        Якщо розпізнавання немає зовсім — ключем є дрібний відбиток екрана."""
        norm = [re.sub(r"[\W\d_]+", "", t).lower() for t in raw_lines]
        long = [n for n, t in zip(norm, raw_lines) if len(t.split()) >= 4 and len(n) >= 12]
        pick = long or ([n for n in norm if len(n) >= 6] if auto else [])
        if pick:
            return "g:" + hashlib.sha1("\n".join(pick).encode("utf-8")).hexdigest()
        if auto and have_raw:
            return ""
        fine = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (256, 160), interpolation=cv2.INTER_AREA)
        limit = 0.02 if auto else 0.003       # авто: рух у маленькому вікні відео — ще не новий екран
        best, best_d = None, 1.0
        for f0, k0 in self._q_img_keys:
            d = float((cv2.absdiff(fine, f0) > 10).mean())
            if d < limit and d < best_d:
                best, best_d = k0, d
        if best is not None:
            return best
        key = f"i:{frame}"
        self._q_img_keys.append((fine, key))
        return key

    def _run_q_ai(self, frame: int, key: str, mode: str, payload: Dict, api_key: str, model: str) -> None:
        """Фоновий запит до ШІ. Результат — список записів у порядку, як на екрані:
        {"kind":"db","qid":…} (питання з бази, знайдене програмою в тексті, який прочитав ШІ) або
        {"kind":"ai","question":…,"choice":…,"answer":…} (питання не з бази — відповідь ШІ)."""
        try:
            entries: List[Dict] = []
            dt, read_items = 0.0, []
            if mode == "text" and payload.get("rest"):
                rest = payload["rest"]
                r = ai.answer_questions(api_key, model, rest, context=payload.get("lines"))
                self.guard.add_cost(r.get("cost", 0.0))
                dt += r.get("time", 0.0)
                entries = [dict(rec, kind="ai", question=rec.get("question") or q)
                           for q, rec in zip(rest, r["items"]) if rec]
            elif mode == "text":
                r = ai.answer_from_text(api_key, model, payload["text"], payload.get("known"))
                self.guard.add_cost(r.get("cost", 0.0))
                dt += r.get("time", 0.0)
                entries = [dict(it, kind="ai") for it in r["items"]]
            else:
                r = ai.read_screen(api_key, model, payload["img"])
                self.guard.add_cost(r.get("cost", 0.0))
                dt += r.get("time", 0.0)
                read_items = r["items"]
                lines = [it["text"] for it in read_items]
                found = self.bank.resolve(lines)["found"] if (lines and self.bank) else []
                at: Dict[int, Dict] = {}
                skip = set()
                for m in found:
                    span = range(m["line"], m["line"] + m["span"])
                    if not m.get("hidden"):
                        at[m["line"]] = m
                    skip |= set(span)
                slots: List[Dict] = []
                ask: List[int] = []
                nums = [lead_number(x) for x in lines]
                title = ""                                        # заголовок питання не з бази (для підпунктів)
                for i, it in enumerate(read_items):
                    if i in at:
                        slots.append({"kind": "db", "qid": at[i]["qid"]})
                    elif i in skip:
                        continue                                  # заголовок питання або продовження рядка
                    elif it.get("choice"):
                        slots.append({"kind": "ai", "question": it["text"], "choice": it["choice"],
                                      "answer": it.get("why", "")})
                    else:
                        n, nx = nums[i], (nums[i + 1] if i + 1 < len(nums) else None)
                        if (n and "." not in n and i == len(read_items) - 1
                                and sum(1 for x in nums[:i] if x and "." in x) >= 2):
                            continue                              # заголовок наступного питання на краю екрана
                        if n and "." not in n and nx and nx.startswith(n + "."):
                            title = it["text"]                    # «51. …», а далі «51.1 …» — це заголовок,
                            continue                              # відповідати треба на підпункти
                        mine = title if (title and n and "." in n
                                         and n.split(".")[0] == lead_number(title)) else ""
                        ask.append(len(slots))
                        slots.append({"kind": "ai", "question": it["text"], "choice": None, "answer": "",
                                      "title": mine})
                if ask:
                    # знайдене в базі показуємо одразу, не чекаючи відповіді ШІ на решту
                    ready = [dict(e) for e in slots if e["kind"] == "db" or e.get("choice")]
                    if ready:
                        with self._q_lock:
                            now_frame = self._q_inflight.get(key, frame)
                        self.q_ai_result.emit({"entries": ready, "mode": mode, "time": dt, "frame": now_frame,
                                               "partial": True})
                    r2 = ai.answer_questions(api_key, model, [slots[k]["question"] for k in ask[:8]],
                                             context=lines if len(lines) > 1 else None)
                    self.guard.add_cost(r2.get("cost", 0.0))
                    self.guard.session_calls += 1
                    dt += r2.get("time", 0.0)
                    for k, rec in zip(ask, r2["items"]):
                        if rec:
                            slots[k]["answer"] = rec.get("answer", "")
                            slots[k]["choice"] = rec.get("choice")
                entries = [e for e in slots if e["kind"] == "db" or e.get("answer") or e.get("choice")]
            out = {"entries": entries, "mode": mode, "time": dt}
            with self._q_lock:
                self._q_cache[key] = dict(out)
                if len(self._q_cache) > 200:
                    self._q_cache.pop(next(iter(self._q_cache)))
                frame = self._q_inflight.pop(key, frame)
            self._diag_ai(mode, read_items, entries, dt)
            self.q_ai_result.emit(dict(out, frame=frame))
        except Exception as e:
            with self._q_lock:
                frame = self._q_inflight.pop(key, frame)
            self._q_err_until = time.monotonic() + 60.0
            self._diag_ai(mode, [], [], 0.0, error=str(e))
            self.q_ai_error.emit(frame, str(e))
        finally:
            self.usage.emit(self.guard.session_calls, self.guard.session_cost)

    # ------------------------------------------------------------ діагностика
    # Останнє сканування вкладки «Питання» записується у файл на цьому комп'ютері (нікуди не
    # надсилається): що прочитало розпізнавання, що знайдено в базі, що відповів ШІ.
    def _diag_path(self) -> str:
        return os.path.join(user_dir(), "last_scan.txt")

    def _diag_scan(self, res: Dict, texts: List[str], found: List[Dict], mode: str, ocr_err: str) -> None:
        try:
            st = ocr.status()
            out = [f"Препарати {__version__} · {time.strftime('%Y-%m-%d %H:%M:%S')} · {_os_name()}",
                   f"Розпізнавання: {st.get('backend')} · кирилиця: {st.get('cyrillic')} · "
                   f"використано мови: {st.get('used') or '-'} · перевірка на зразку: {st.get('probe') or '-'}",
                   f"Мови системи: {', '.join(st.get('langs') or []) or '-'}",
                   f"Помилка розпізнавання: {ocr_err or st.get('error') or '-'}",
                   f"Рядків: {len(texts)} · час: {res.get('time', 0):.2f} с · авто: {res.get('auto')} "
                   f"(причина сканування: {res.get('why')}) · "
                   f"текст уже підтверджувався: {self._q_ocr_proven} · ШІ: {mode if res.get('ai_pending') else 'не потрібен / вимкнено'}",
                   "", "Знайдено в базі:"]
            out += [f"  {m['qid']}  (рядок {m['line']}, збіг {m['score']}"
                    f"{', заголовок' if m.get('hidden') else ''})" for m in found] or ["  нічого"]
            out += ["", "Прочитаний текст:"] + [f"  {i:3d}| {t}" for i, t in enumerate(texts[:200])]
            with open(self._diag_path(), "w", encoding="utf-8") as f:
                f.write("\n".join(out) + "\n")
        except Exception:
            pass

    def _diag_ai(self, mode: str, read_items: List[Dict], entries: List[Dict], dt: float, error: str = "") -> None:
        try:
            out = ["", f"ШІ ({mode}) · {dt:.1f} с" + (f" · ПОМИЛКА: {error}" if error else "")]
            if read_items:
                out += ["ШІ прочитав з екрана:"] + [f"  {i:3d}| {it['text']}" for i, it in enumerate(read_items)]
            out += ["Підсумок:"] + [
                (f"  з бази {e['qid']}" if e["kind"] == "db" else f"  відповідь ШІ: {e.get('question', '')[:90]}")
                for e in entries] if entries else ["Підсумок: питань немає"]
            with open(self._diag_path(), "a", encoding="utf-8") as f:
                f.write("\n".join(out) + "\n")
        except Exception:
            pass

    # ------------------------------------------------------------ сканування
    @Slot(dict)
    def scan(self, job: Dict) -> None:
        """job: rect, masks, auto, quality, min_inliers, capture, ai_enabled, ai_in_auto,
        api_key, model, idle_pause_min."""
        if self.db is None or not self.matcher.ready:
            self.result.emit({"skipped": True, "reason": "not_ready"})
            return
        scanned = None
        try:
            auto = bool(job.get("auto"))
            t0 = time.perf_counter()
            if auto:
                # раз на «інтервал»: змінився хоч один піксель — шукаємо заново
                got = self._poll(self._w, job, neutral=False)
                if got is None:
                    self.result.emit({"skipped": True, "reason": "unchanged", "why": self._w.why})
                    return
                shot, img, pm = got
                t0 = time.perf_counter()
            else:
                shot, img, pm = self._grab(job)
            scanned = (img, pm)
            sig = signature(img)

            ai_ok = bool(job.get("ai_enabled") and job.get("api_key"))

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
                   "method": shot.method, "auto": auto, "ai_pending": False,
                   "why": self._w.why if auto else "manual"}
            self._w.commit(img, pm)
            scanned = None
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
            if scanned is not None:
                self._w.commit(scanned[0], scanned[1])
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
