"""Розпізнавання тексту з екрана вбудованими засобами системи.

macOS  — Vision (VNRecognizeTextRequest): українська/російська, працює офлайн.
Windows — Windows.Media.Ocr: українського пакета немає, тому беремо російський (кирилиця),
          якщо він встановлений; інакше — лише латиниця (тоді питання читає ШІ зі знімка).
Інше   — tesseract, якщо встановлений (для розробки).
Повертає рядки згори донизу: [(текст, (x, y, w, h))] у пікселях знімка.
"""
from __future__ import annotations

import os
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
_state = {"checked": False, "backend": None, "langs": [], "cyrillic": False, "error": ""}


# ------------------------------------------------------------------ спільне
def _group_lines(words: List[Line]) -> List[Line]:
    """Об'єднує фрагменти в рядки за вертикаллю і сортує згори донизу, зліва направо."""
    if not words:
        return []
    words = sorted(words, key=lambda w: (w[1][1] + w[1][3] / 2, w[1][0]))
    lines: List[List[Line]] = []
    for w in words:
        cy, h = w[1][1] + w[1][3] / 2, max(1, w[1][3])
        if lines:
            last = lines[-1]
            ly = sum(x[1][1] + x[1][3] / 2 for x in last) / len(last)
            lh = max(x[1][3] for x in last)
            # той самий рядок: центри близько і фрагменти не надто далеко по горизонталі
            right = max(x[1][0] + x[1][2] for x in last)
            if abs(cy - ly) < 0.5 * max(h, lh) and w[1][0] - right < 6 * max(h, lh):
                last.append(w)
                continue
        lines.append([w])
    out = []
    for ln in lines:
        ln.sort(key=lambda x: x[1][0])
        x0 = min(x[1][0] for x in ln)
        y0 = min(x[1][1] for x in ln)
        x1 = max(x[1][0] + x[1][2] for x in ln)
        y1 = max(x[1][1] + x[1][3] for x in ln)
        out.append((" ".join(x[0] for x in ln).strip(), (x0, y0, x1 - x0, y1 - y0)))
    return [o for o in out if o[0]]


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


def _mac_ocr(img: np.ndarray) -> List[Line]:
    import Vision  # type: ignore
    from Foundation import NSData  # type: ignore
    h, w = img.shape[:2]
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    data = NSData.dataWithBytes_length_(buf.tobytes(), len(buf))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)                      # VNRequestTextRecognitionLevelAccurate
    req.setUsesLanguageCorrection_(True)
    langs = [l for l in ("uk-UA", "ru-RU", "en-US") if l in _state["langs"]] or ["en-US"]
    req.setRecognitionLanguages_(langs)
    try:
        req.setMinimumTextHeight_(0.008)
    except Exception:
        pass
    handler.performRequests_error_([req], None)
    words: List[Line] = []
    for obs in req.results() or []:
        cands = obs.topCandidates_(1)
        if not cands:
            continue
        text = str(cands[0].string())
        bb = obs.boundingBox()                       # нормалізовано, початок — знизу зліва
        x, y = bb.origin.x * w, (1.0 - bb.origin.y - bb.size.height) * h
        words.append((text, (int(x), int(y), int(bb.size.width * w), int(bb.size.height * h))))
    return _group_lines(words)


# ------------------------------------------------------------------ Windows OCR
_win_engine = None


def _win_init() -> None:
    try:
        import winrt.runtime as rt  # type: ignore
        rt.init_apartment(rt.MTA)
    except Exception:
        pass


def _win_create():
    global _win_engine
    _win_init()
    from winrt.windows.media.ocr import OcrEngine  # type: ignore
    from winrt.windows.globalization import Language  # type: ignore
    avail = [str(l.language_tag) for l in OcrEngine.available_recognizer_languages]
    _state["langs"] = avail
    for tag in ("uk", "uk-UA", "ru", "ru-RU"):
        lang = Language(tag)
        if OcrEngine.is_language_supported(lang):
            _win_engine = OcrEngine.try_create_from_language(lang)
            if _win_engine is not None:
                _state["cyrillic"] = True
                return _win_engine
    _win_engine = OcrEngine.try_create_from_user_profile_languages()
    _state["cyrillic"] = any(t.lower().startswith(("ru", "uk", "bg", "sr-cyrl")) for t in avail)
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
    s = min(1.0, lim / float(max(h, w)))
    small = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1.0 else img
    bgra = cv2.cvtColor(small, cv2.COLOR_BGR2BGRA)
    dw = DataWriter()
    dw.write_bytes(bgra.tobytes())
    buf = dw.detach_buffer()
    bmp = SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, bgra.shape[1], bgra.shape[0],
                                                 BitmapAlphaMode.PREMULTIPLIED)

    async def run():
        return await eng.recognize_async(bmp)

    res = asyncio.run(run())
    words: List[Line] = []
    for line in res.lines:
        ws = list(line.words)
        if not ws:
            continue
        xs = [r.bounding_rect for r in ws]
        x0 = min(r.x for r in xs) / s
        y0 = min(r.y for r in xs) / s
        x1 = max(r.x + r.width for r in xs) / s
        y1 = max(r.y + r.height for r in xs) / s
        words.append((str(line.text), (int(x0), int(y0), int(x1 - x0), int(y1 - y0))))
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
    rows = out.splitlines()[1:]
    cur = {}
    for r in rows:
        c = r.split("\t")
        if len(c) < 12 or not c[11].strip():
            continue
        key = (c[2], c[3], c[4])          # блок, абзац, рядок
        x, y, w, h = map(int, c[6:10])
        if key in cur:
            t, (x0, y0, x1, y1) = cur[key]
            cur[key] = (t + " " + c[11], (min(x0, x), min(y0, y), max(x1, x + w), max(y1, y + h)))
        else:
            cur[key] = (c[11], (x, y, x + w, y + h))
    for t, (x0, y0, x1, y1) in cur.values():
        words.append((t, (x0, y0, x1 - x0, y1 - y0)))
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
                _state["cyrillic"] = any(l in _state["langs"] for l in ("uk-UA", "ru-RU"))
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
        lang = "українська" if "uk-UA" in st["langs"] else ("російська" if st["cyrillic"] else "лише латиниця")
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


def recognize(img: np.ndarray) -> List[Line]:
    st = status()
    b = st["backend"]
    if b == "vision":
        return _mac_ocr(img)
    if b == "windows":
        return _win_ocr(img)
    if b == "tesseract":
        return _tess_ocr(img)
    raise RuntimeError("Розпізнавання тексту недоступне")
