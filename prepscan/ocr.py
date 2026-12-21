"""Розпізнавання тексту з екрана вбудованими засобами системи.

macOS  — Vision (VNRecognizeTextRequest): українська/російська, працює офлайн.
Windows — Windows.Media.Ocr: українського пакета немає, тому беремо російський (кирилиця),
          якщо він встановлений; інакше — лише латиниця (тоді питання читає ШІ зі знімка).
Інше   — tesseract, якщо встановлений (для розробки).
Повертає рядки згори донизу: [(текст, (x, y, w, h))] у пікселях знімка.
"""
from __future__ import annotations

import os
import unicodedata
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import List, Optional, Tuple

import cv2
import numpy as np

Line = Tuple[str, Tuple[int, int, int, int]]
_lock = threading.Lock()
_state = {"checked": False, "backend": None, "langs": [], "cyrillic": False, "error": "",
          "used": "", "probe": ""}


# ------------------------------------------------------------------ спільне
def _group_lines(words: List[Line]) -> List[Line]:
    """Склеює фрагменти одного рядка і повертає рядки в порядку читання: блок за блоком
    (абзац/колонка — рядки одного кегля один під одним), блоки — згори донизу, зліва направо.
    Завдяки цьому рядки сусідньої колонки (чат Zoom, список учасників) не вклинюються між
    рядками одного питання."""
    if not words:
        return []
    # 1) фрагменти (слова або шматки рядків) → рядки: спершу смуги за вертикаллю, потім розбиття
    #    смуги на окремі рядки там, де між сусідніми фрагментами великий проміжок (інша колонка)
    frags = [(t.strip(), x, y, max(1, w), max(1, h)) for t, (x, y, w, h) in words if t and t.strip()]
    if not frags:
        return []
    frags.sort(key=lambda f: f[2] + f[4] / 2)
    bands: List[list] = []           # [сума cy, кількість, макс. висота, [фрагменти]]
    for f in frags:
        cy, h = f[2] + f[4] / 2, f[4]
        for bnd in reversed(bands[-3:]):
            if abs(cy - bnd[0] / bnd[1]) < 0.5 * max(h, bnd[2]):
                bnd[0] += cy
                bnd[1] += 1
                bnd[2] = max(bnd[2], h)
                bnd[3].append(f)
                break
        else:
            bands.append([cy, 1, h, [f]])
    rows: List[list] = []            # [x0, y0, x1, y1, [(x, текст)]]
    for bnd in bands:
        fs = sorted(bnd[3], key=lambda f: f[1])
        hs = sorted(f[4] for f in fs)
        hmed = hs[len(hs) // 2]
        cur = None
        for t, x, y, w, h in fs:
            if cur is not None and x - cur[2] < 2.5 * max(hmed, min(h, cur[3] - cur[1])):
                cur[1], cur[2], cur[3] = min(cur[1], y), max(cur[2], x + w), max(cur[3], y + h)
                cur[4].append((x, t))
            else:
                cur = [x, y, x + w, y + h, [(x, t)]]
                rows.append(cur)
    if not rows:
        return []
    rows.sort(key=lambda r: (r[1], r[0]))
    # 2) рядки → блоки (об'єднання сусідніх по вертикалі рядків, що перекриваються по горизонталі)
    n = len(rows)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        xi0, yi0, xi1, yi1 = rows[i][:4]
        hi = yi1 - yi0
        for j in range(i + 1, n):
            xj0, yj0, xj1, yj1 = rows[j][:4]
            hj = yj1 - yj0
            hh = max(hi, hj)
            if yj0 - yi1 > 1.0 * hh:
                if yj0 - yi1 > 3.0 * hi:
                    break                      # далі рядки ще нижче (відсортовано за y)
                continue
            if min(hi, hj) < 0.6 * hh:
                continue                       # інший кегль — інший блок (заголовок / текст)
            over = min(xi1, xj1) - max(xi0, xj0)
            if over > 0.3 * min(xi1 - xi0, xj1 - xj0) or (abs(xi0 - xj0) < 1.5 * hh and over > 0):
                parent[find(j)] = find(i)
    blocks: dict = {}
    for i in range(n):
        blocks.setdefault(find(i), []).append(rows[i])
    order = sorted(blocks.values(), key=lambda b: (min(r[1] for r in b), min(r[0] for r in b)))
    out: List[Line] = []
    for blk in order:
        for r in sorted(blk, key=lambda r: (r[1], r[0])):
            text = " ".join(t for _, t in sorted(r[4], key=lambda q: q[0]))
            out.append((text, (int(r[0]), int(r[1]), int(r[2] - r[0]), int(r[3] - r[1]))))
    return out


# ------------------------------------------------------------------ macOS Vision
def _mac_langs() -> List[str]:
    import Vision  # type: ignore
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)          # accurate
    try:
        res = req.supportedRecognitionLanguagesAndReturnError_(None)
        langs = list(res[0] if isinstance(res, tuple) else res)
    except Exception:
        langs = list(Vision.VNRecognizeTextRequest.supportedRecognitionLanguagesForTextRecognitionLevel_revision_error_(
            0, Vision.VNRecognizeTextRequestRevision2, None)[0])
    return [str(x) for x in langs]


def _lang_base(tag: str) -> str:
    return str(tag).lower().replace("_", "-").split("-")[0]


def _mac_lang_sets() -> List[Optional[List[str]]]:
    """Варіанти списку мов для Vision, від найкращого. Назви мов беремо зі списку системи за
    початком («uk…», «ru…»), а не за точним збігом: у різних версіях macOS вони записані по-різному.
    Якщо система української/російської у списку не показала — все одно пробуємо їх попросити;
    останній варіант (None) — автоматичне визначення мови."""
    avail = list(_state["langs"])
    listed = [next((a for a in avail if _lang_base(a) == b), None) for b in ("uk", "ru", "en")]
    first = [x or d for x, d in zip(listed, ("uk-UA", "ru-RU", "en-US"))]
    sets: List[Optional[List[str]]] = [first]
    only = [x for x in listed if x]
    if only and only != first:
        sets.append(only)
    sets.append(None)
    return sets


def _mac_ocr(img: np.ndarray) -> List[Line]:
    import objc  # type: ignore
    import Vision  # type: ignore
    from Foundation import NSData  # type: ignore
    h, w = img.shape[:2]
    words: List[Line] = []
    # сканування йде у фоновому потоці: без власного пулу тимчасові об'єкти (знімок у пам'яті)
    # накопичувались би з кожним скануванням
    with objc.autorelease_pool():
        ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise RuntimeError("не вдалося підготувати знімок")
        raw = buf.tobytes()
        data = NSData.dataWithBytes_length_(raw, len(raw))
        sets = _mac_lang_sets()
        start = int(_state.get("mac_set", 0))
        last_err = "помилка розпізнавання"
        req = None
        for k in range(start, len(sets)):
            langs = sets[k]
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
            req = Vision.VNRecognizeTextRequest.alloc().init()
            req.setRecognitionLevel_(0)                      # VNRequestTextRecognitionLevelAccurate
            req.setUsesLanguageCorrection_(True)
            try:
                if langs is None:
                    req.setAutomaticallyDetectsLanguage_(True)
                else:
                    req.setRecognitionLanguages_(langs)
                try:
                    req.setMinimumTextHeight_(0.004)         # дрібний текст (чат, субтитри) теж читаємо
                except Exception:
                    pass
                res = handler.performRequests_error_([req], None)
                done = res[0] if isinstance(res, tuple) else res
                if done:
                    _state["mac_set"] = k                    # цей набір мов система приймає
                    _state["used"] = ", ".join(langs) if langs else "автовизначення"
                    break
                err = res[1] if isinstance(res, tuple) and len(res) > 1 else None
                last_err = str(err.localizedDescription()) if err is not None else last_err
            except Exception as e:                            # noqa: BLE001
                last_err = f"{type(e).__name__}: {e}"
            req = None
            del handler
        if req is None:
            raise RuntimeError(f"Vision: {last_err}")
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            text = str(cands[0].string())
            bb = obs.boundingBox()                       # нормалізовано, початок — знизу зліва
            x, y = bb.origin.x * w, (1.0 - bb.origin.y - bb.size.height) * h
            words.append((text, (int(x), int(y), int(bb.size.width * w), int(bb.size.height * h))))
        del req, data
    return _group_lines(words)


# ------------------------------------------------------------------ Windows OCR
_win_engine = None


_win_tls = threading.local()


def _win_init() -> None:
    """COM для цього потоку (один раз на потік); якщо потік уже ініціалізований інакше — не чіпаємо."""
    if getattr(_win_tls, "done", False):
        return
    _win_tls.done = True
    try:
        import winrt.runtime as rt  # type: ignore
        rt.init_apartment(rt.MTA)
    except Exception:
        pass


_CYR_TAGS = ("uk", "ru", "be", "bg", "sr-cyrl", "mk", "kk")


def _win_create():
    global _win_engine
    _win_init()
    from winrt.windows.media.ocr import OcrEngine  # type: ignore
    from winrt.windows.globalization import Language  # type: ignore
    avail = [str(l.language_tag) for l in OcrEngine.available_recognizer_languages]
    _state["langs"] = avail
    # спершу українська/російська, далі — будь-який встановлений пакет з кирилицею
    tags = ["uk", "uk-UA", "ru", "ru-RU"] + [t for t in avail if t.lower().startswith(_CYR_TAGS)]
    for tag in tags:
        try:
            lang = Language(tag)
            if not OcrEngine.is_language_supported(lang):
                continue
            eng = OcrEngine.try_create_from_language(lang)
        except Exception:
            continue
        if eng is not None:
            _win_engine = eng
            _state["cyrillic"] = True
            return eng
    _win_engine = OcrEngine.try_create_from_user_profile_languages()
    _state["cyrillic"] = False
    return _win_engine


def _win_ocr(img: np.ndarray) -> List[Line]:
    import asyncio
    _win_init()
    from winrt.windows.media.ocr import OcrEngine  # type: ignore
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap  # type: ignore
    from winrt.windows.storage.streams import DataWriter  # type: ignore
    eng = _win_engine or _win_create()
    if eng is None:
        raise RuntimeError("Windows OCR недоступний")
    h, w = img.shape[:2]
    lim = int(OcrEngine.max_image_dimension or 2600)
    # Windows OCR погано читає дрібний екранний шрифт (екрани зі 100–125% масштабом):
    # збільшуємо знімок приблизно до 4K — помітно менше помилок у літерах
    s = min(2.0, max(1.0, 3800.0 / float(max(h, w))))
    s = min(s, lim / float(max(h, w)))
    if abs(s - 1.0) < 0.05:
        small = img
    else:
        small = cv2.resize(img, (int(w * s), int(h * s)),
                           interpolation=cv2.INTER_CUBIC if s > 1.0 else cv2.INTER_AREA)
        s = small.shape[1] / float(w)
    bgra = np.ascontiguousarray(cv2.cvtColor(small, cv2.COLOR_BGR2BGRA))
    dw = DataWriter()
    dw.write_bytes(bgra.tobytes())
    buf = dw.detach_buffer()
    try:
        bmp = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, bgra.shape[1], bgra.shape[0],
                                                     BitmapAlphaMode.PREMULTIPLIED)
    except TypeError:                # інша версія winrt: варіант без режиму альфа-каналу
        bmp = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, bgra.shape[1], bgra.shape[0])

    op = eng.recognize_async(bmp)
    res = None
    getter = getattr(op, "get", None)
    if callable(getter):                 # нові версії winrt: просте блокувальне очікування
        try:
            res = getter()
        except Exception:
            res = None
            op = eng.recognize_async(bmp)
    if res is None:
        async def run():
            return await op

        res = asyncio.run(run())
    # беремо окремі слова: рядки складаємо самі, бо система іноді зшиває в один рядок текст
    # із сусідніх колонок (питання + чат поруч)
    words: List[Line] = []
    for line in res.lines:
        for wd in line.words:
            r = wd.bounding_rect
            words.append((str(wd.text), (int(r.x / s), int(r.y / s), int(r.width / s), int(r.height / s))))
    return _group_lines(words)


def install_cyrillic_windows() -> str:
    """Запускає (з правами адміністратора) встановлення російського пакета розпізнавання тексту."""
    import base64
    inner = ("$ErrorActionPreference='Continue'; "
             "Add-WindowsCapability -Online -Name 'Language.OCR~~~ru-RU~0.0.1.0'; "
             "Write-Host ''; Write-Host 'OK - restart Preparaty'; Start-Sleep 5")
    enc = base64.b64encode(inner.encode("utf-16-le")).decode("ascii")
    outer = ("Start-Process powershell -Verb RunAs -ArgumentList "
             f"'-NoProfile -ExecutionPolicy Bypass -EncodedCommand {enc}'")
    subprocess.Popen(["powershell", "-NoProfile", "-Command", outer],
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return ("Відкрито вікно встановлення (потрібні права адміністратора, кілька хвилин). "
            "Після завершення перезапустіть програму.")


# ------------------------------------------------------------------ tesseract (розробка)
def _tess_langs() -> List[str]:
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10).stdout
        return [l.strip() for l in out.splitlines()[1:] if l.strip()]
    except Exception:
        return []


def _tess_ocr(img: np.ndarray) -> List[Line]:
    langs = [l for l in ("ukr", "rus", "eng") if l in _state["langs"]] or ["eng"]
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "s.png")
        cv2.imwrite(p, img)
        out = subprocess.run(["tesseract", p, "stdout", "-l", "+".join(langs), "--psm", "3", "tsv"],
                             capture_output=True, text=True, timeout=120).stdout
    words: List[Line] = []
    for r in out.splitlines()[1:]:
        c = r.split("\t")
        if len(c) < 12 or not c[11].strip():
            continue
        x, y, w, h = map(int, c[6:10])
        words.append((c[11], (x, y, w, h)))
    return _group_lines(words)


# ------------------------------------------------------------------ API
def status() -> dict:
    """{"backend": "vision"|"windows"|"tesseract"|None, "cyrillic": bool, "langs": [...], "error": str}"""
    with _lock:
        if _state["checked"]:
            return dict(_state)
        _state["checked"] = True
        try:
            if sys.platform == "darwin":
                _state["langs"] = _mac_langs()
                _state["backend"] = "vision"
                # якщо список мов отримати не вдалося — кирилицю все одно пробуємо (див. _mac_lang_sets),
                # а чи читається вона насправді, покаже перевірка на зразку (warm_up → "probe")
                _state["cyrillic"] = (not _state["langs"]
                                      or any(_lang_base(l) in ("uk", "ru") for l in _state["langs"]))
            elif sys.platform == "win32":
                if _win_create() is not None:
                    _state["backend"] = "windows"
            elif shutil.which("tesseract"):
                _state["langs"] = _tess_langs()
                _state["backend"] = "tesseract"
                _state["cyrillic"] = any(l in _state["langs"] for l in ("ukr", "rus"))
        except Exception as e:
            _state["backend"] = None
            _state["error"] = f"{type(e).__name__}: {e}"
        return dict(_state)


def status_text() -> str:
    st = status()
    b = st["backend"]
    if b == "vision":
        bases = {_lang_base(l) for l in st["langs"]}
        lang = "українська" if ("uk" in bases and st["cyrillic"]) else (
            "кирилиця" if st["cyrillic"] else "лише латиниця")
        return f"Вбудоване розпізнавання macOS · {lang}"
    if b == "windows":
        if st["cyrillic"]:
            return "Розпізнавання Windows · кирилиця (російський пакет)"
        return "Розпізнавання Windows · немає кирилиці — питання читатиме ШІ зі знімка"
    if b == "tesseract":
        return "Tesseract · " + ("кирилиця" if st["cyrillic"] else "лише латиниця")
    return "Розпізнавання тексту недоступне — питання читатиме ШІ зі знімка" + (
        f" ({st['error']})" if st.get("error") else "")


def usable() -> bool:
    st = status()
    return bool(st["backend"]) and bool(st["cyrillic"])


_run_lock = threading.Lock()      # одне розпізнавання за раз (прогрів у фоні + сканування)


def recognize(img: np.ndarray) -> List[Line]:
    st = status()
    b = st["backend"]
    with _run_lock:
        if b == "vision":
            out = _mac_ocr(img)
        elif b == "windows":
            out = _win_ocr(img)
        elif b == "tesseract":
            out = _tess_ocr(img)
        else:
            raise RuntimeError("Розпізнавання тексту недоступне")
    # «й», «ї» одним знаком, а не «літера + окремий знак» — інакше слова не збігаються з базою
    return [(unicodedata.normalize("NFC", t), box) for t, box in out]


def cyr_share(lines: List[str]) -> float:
    """Частка кирилиці серед літер: «кракозябри» латиницею замість українського тексту дають малу частку."""
    cyr = lat = 0
    for t in lines:
        for ch in t:
            if "\u0400" <= ch <= "\u04ff":
                cyr += 1
            elif ch.isalpha():
                lat += 1
    return cyr / (cyr + lat) if cyr + lat else 0.0


def warm_up(sample_path: str = "") -> float:
    """Перший виклик розпізнавання довгий (система завантажує модель — до ~10 с), тому робимо його
    заздалегідь у фоні, на маленькому зразку. Повертає час у секундах; помилки не кидає."""
    import time
    t0 = time.perf_counter()
    try:
        if not status().get("backend"):
            return 0.0
        img = None
        if sample_path and os.path.exists(sample_path):
            img = cv2.imdecode(np.fromfile(sample_path, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            img = np.full((160, 900, 3), 255, np.uint8)
            cv2.putText(img, "Warm up 123", (30, 100), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (20, 20, 20), 4, cv2.LINE_AA)
        lines = [t for t, _ in recognize(img)]
        # зразок — український текст: якщо він прочитався латиницею, кирилиці тут насправді немає
        if not lines:
            _state["probe"] = "зразок не прочитано"
        elif cyr_share(lines) >= 0.5:
            _state["probe"] = "зразок прочитано кирилицею"
        else:
            _state["probe"] = "зразок прочитано латиницею: " + " / ".join(lines)[:80]
            if sample_path and os.path.exists(sample_path):
                _state["cyrillic"] = False
    except Exception as e:                                    # noqa: BLE001
        _state["probe"] = f"помилка: {type(e).__name__}: {e}"
    return time.perf_counter() - t0
