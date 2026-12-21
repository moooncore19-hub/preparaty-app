"""Голос: слухає мікрофон і/або звук комп'ютера, ріже мову на фрази, розпізнає їх і шукає питання бази.

Перенесено з сайту voice-пошуку (і перевірено там на справжніх заняттях):
  * звук пишемо самі в кільцевий буфер; розпізнає сильна модель із підказкою термінів —
    вбудоване розпізнавання систем губить слова і не знає медичних назв;
  * фрази відділяємо за паузами (0,7 с) з порогом, що підлаштовується під шум; довгу мову ріжемо
    по 7 с із перекриттям 1 с; тиша нікуди не надсилається;
  * тихий голос підсилюємо перед надсиланням (пікова нормалізація);
  * картки відкриваються лише для впевнених збігів, та сама — не частіше ніж раз на 20 с.
Нове: звук самого комп'ютера (викладач у Zoom, навіть у навушниках), склеювання фрази з попередньою,
захист від читання відповіді вголос, миттєвий «повтор» уже розпізнаного.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import queue
import re
import ssl
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import wave
from collections import deque
from typing import Callable, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PySide6.QtCore import QObject, Signal

from .voiceq import VoiceIndex

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

RATE = 16000
BLOCK = 1280                       # 80 мс
RING_S = 40
PAUSE_S, MAX_S, OVERLAP_S, LEAD_S, MIN_VOICE_S = 0.7, 7.0, 1.0, 0.5, 0.3
SENS = {"max": (0.0006, 1.6), "high": (0.0015, 2.0), "mid": (0.004, 2.5), "low": (0.01, 3.0)}
REPEAT_S = 20.0                    # та сама картка — не частіше
JOIN_S = 5.0                       # фразу без збігу доклеюємо до наступної, якщо та почалась невдовзі
PRICE_MIN = 0.0045                 # $ за хвилину звуку (gpt-transcribe)
SITE_URL = "https://preparaty-api.onrender.com"
OPENAI_URL = "https://api.openai.com/v1/audio/transcriptions"
MODELS = ("gpt-transcribe", "gpt-4o-transcribe")
CTX = ("Усний іспит з патофізіології для стоматологів. Викладач ставить питання українською або російською: "
       "загальна патофізіологія, патофізіологія систем і органів, порожнина рота.")


# --------------------------------------------------------------------------- звук → фрази
class Resampler:
    """Будь-яка частота → 16 кГц усередненням за площею (без «дзвону» і зайвих бібліотек)."""

    def __init__(self, rate: float) -> None:
        self.step = float(rate) / RATE
        self.buf = np.zeros(0, np.float32)
        self.pos = 0.0

    def feed(self, x: np.ndarray) -> np.ndarray:
        if abs(self.step - 1.0) < 1e-9:
            return x.astype(np.float32, copy=False)
        self.buf = np.concatenate([self.buf, x.astype(np.float32, copy=False)])
        n = int((len(self.buf) - self.pos) / self.step)
        if n <= 0:
            return np.zeros(0, np.float32)
        cs = np.concatenate([[0.0], np.cumsum(self.buf, dtype=np.float64)])
        edges = self.pos + self.step * np.arange(n + 1)
        edges[-1] = min(edges[-1], len(self.buf))
        v = np.interp(edges, np.arange(len(cs)), cs)
        out = (np.diff(v) / self.step).astype(np.float32)
        k = int(edges[-1])
        self.pos = float(edges[-1] - k)
        self.buf = self.buf[k:]
        return out


class Channel:
    """Одне джерело звуку: кільцевий буфер, рівень, поділ на фрази."""

    def __init__(self, name: str) -> None:
        self.name = name                             # "mic" | "sys"
        self.ring = np.zeros(RATE * RING_S, np.float32)
        self.total = 0                               # скільки відліків записано за весь час
        self.rest = np.zeros(0, np.float32)
        self.floor = 0.01
        self.rms = 0.0
        self.voice = False
        self.in_s = False
        self.a = self.last_v = self.voiced = 0
        self.spans: Deque[Tuple[int, int]] = deque(maxlen=40)       # фрази, які вже закінчилися

    def tail(self, a: int, b: int) -> np.ndarray:
        n = len(self.ring)
        a = max(a, b - n, 0)
        return self.ring[np.arange(a, b) % n].copy()

    def feed(self, x: np.ndarray, sens: str) -> List[Tuple[int, int]]:
        """Додає відліки (16 кГц). Повертає фрази (від, до), що закінчилися."""
        x = np.concatenate([self.rest, x]) if len(self.rest) else x
        out: List[Tuple[int, int]] = []
        k = len(x) // BLOCK * BLOCK
        for i in range(0, k, BLOCK):
            seg = self._block(x[i:i + BLOCK], sens)
            if seg:
                out.append(seg)
        self.rest = x[k:].copy()
        return out

    def _block(self, b: np.ndarray, sens: str) -> Optional[Tuple[int, int]]:
        self.ring[np.arange(self.total, self.total + BLOCK) % len(self.ring)] = b
        self.total += BLOCK
        rms = self.rms = float(np.sqrt(np.mean(b * b)))
        self.floor = self.floor * 0.8 + rms * 0.2 if rms < self.floor else self.floor * 0.997 + rms * 0.003
        thr, ratio = SENS.get(sens, SENS["high"])
        self.voice = rms > max(thr, self.floor * ratio)
        now = self.total
        if self.voice:
            if not self.in_s:
                self.in_s, self.a, self.voiced = True, max(0, now - BLOCK - int(LEAD_S * RATE)), 0
            self.last_v = now
            self.voiced += BLOCK
        if not self.in_s:
            return None
        quiet, length = now - self.last_v, now - self.a
        if quiet <= PAUSE_S * RATE and length <= MAX_S * RATE:
            return None
        seg, voiced = (self.a, now), self.voiced
        if quiet <= PAUSE_S * RATE:                  # довга мова без пауз — ріжемо з перекриттям
            self.a, self.voiced = now - int(OVERLAP_S * RATE), 0
        else:
            self.in_s = False
        if voiced < MIN_VOICE_S * RATE:
            return None
        self.spans.append(seg)
        return seg


def to_wav(x: np.ndarray) -> Tuple[bytes, float]:
    pk = float(np.max(np.abs(x))) if len(x) else 0.0
    g = min(60.0, 0.9 / pk) if pk > 0 else 1.0
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(x * g, -1, 1) * 32767).astype("<i2").tobytes())
    return f.getvalue(), pk


# --------------------------------------------------------------------------- розпізнавання
class SttError(RuntimeError):
    def __init__(self, msg: str, hold: float = 5.0, fatal: bool = False) -> None:
        super().__init__(msg)
        self.hold = hold                             # скільки секунд не надсилати нових фраз
        self.fatal = fatal                           # без дій користувача не запрацює (пароль, ключ, гроші)


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _http(req: urllib.request.Request, timeout: float, who: str) -> Dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read().decode("utf-8"))
        except Exception:
            j = {}
        err = j.get("error")
        msg = str(err.get("message", "") if isinstance(err, dict) else err or "") + " " + str(j.get("detail") or "")
        low = msg.lower()
        if e.code == 401 or "key rejected" in low:
            raise SttError("Сервер не прийняв пароль — перевірте його в налаштуваннях." if who == "site" and
                           "key" not in low else "OpenAI не прийняв API-ключ.", 60, True)
        if "credit" in low or "quota" in low or "billing" in low:
            raise SttError("На рахунку OpenAI закінчилися кошти.", 60, True)
        if e.code == 429:
            raise SttError("Забагато запитів розпізнавання — зачекайте хвилину.", 20)
        ex = SttError(f"Помилка розпізнавання ({e.code}): {msg.strip()[:120]}", 5)
        ex.code = e.code                             # type: ignore[attr-defined]
        raise ex
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise SttError(f"Немає зв'язку з сервером розпізнавання: {getattr(e, 'reason', e)}"[:140], 5)


def stt_site(url: str, password: str, wav: bytes, kw: Sequence[str], timeout: float = 25.0) -> str:
    body = {"audio": base64.b64encode(wav).decode("ascii"), "mime": "audio/wav", "kw": list(kw)[:400],
            "ctx": CTX, "langs": ["uk", "ru"]}
    req = urllib.request.Request(url.rstrip("/") + "/stt", data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "Preparaty",
                                          "X-Auth": hashlib.sha256(("preparaty|" + password).encode()).hexdigest()})
    return str(_http(req, timeout, "site").get("text") or "")


def _multipart(fields: Sequence[Tuple[str, str]], wav: bytes) -> Tuple[bytes, str]:
    b = "----preparaty" + uuid.uuid4().hex
    out = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
                   for k, v in fields)
    out += (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="clip.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n").encode() + wav + f"\r\n--{b}--\r\n".encode()
    return out, "multipart/form-data; boundary=" + b


def stt_openai(key: str, wav: bytes, kw: Sequence[str], timeout: float = 25.0) -> str:
    last: Optional[Exception] = None
    for m in MODELS:
        f = [("model", m)]
        if m == MODELS[0]:
            f += [("prompt", CTX)] + [("keywords[]", k) for k in list(kw)[:400]] + [("languages[]", x) for x in ("uk", "ru")]
        else:
            f += [("prompt", CTX + " Можливі терміни: " + ", ".join(kw)[:3000])]
        data, ct = _multipart(f, wav)
        req = urllib.request.Request(OPENAI_URL, data=data, method="POST",
                                     headers={"Authorization": "Bearer " + key.strip(), "Content-Type": ct})
        try:
            return str(_http(req, timeout, "openai").get("text") or "")
        except SttError as e:
            if e.fatal or getattr(e, "code", 0) not in (400, 403, 404):
                raise
            last = e                                 # модель недоступна цьому ключу — пробуємо попередню
    raise last or SttError("Помилка розпізнавання")


_GHOST = re.compile(r"субтитр|дякую за перегляд|дякуємо за перегляд|спасибо за просмотр|продолжение следует|далі буде|"
                    r"підпис(уйтесь|атися)|подписывайтесь|amara\.org|dimatorzok|редактор субтитр", re.I)


def clean_text(text: str, kw: Sequence[str] = ()) -> str:
    """Прибирає те, що модель «домислює» на тиші й шумі: титри відео і переказ власних підказок."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t or _GHOST.search(t) or t.strip(" .…-") == "":
        return ""
    if CTX[:40].lower() in t.lower():
        return ""
    parts = [p.strip(" .").lower() for p in re.split(r"[,;]", t) if p.strip(" .")]
    if len(parts) >= 5:
        ks = {k.lower() for k in kw}
        if sum(p in ks for p in parts) >= 0.8 * len(parts):
            return ""                                # перелік слів-підказок замість почутого
    return t


# --------------------------------------------------------------------------- джерела звуку
class SourceError(RuntimeError):
    pass


_av_cls = None


def mic_permission() -> int:
    """macOS: 0 — ще не питали, 1/2 — заборонено, 3 — дозволено. Інші системи — 3."""
    global _av_cls
    if not IS_MAC:
        return 3
    try:
        if _av_cls is None:
            import objc  # type: ignore
            objc.loadBundle("AVFoundation", {}, bundle_path="/System/Library/Frameworks/AVFoundation.framework",
                            scan_classes=False)
            _av_cls = objc.lookUpClass("AVCaptureDevice")
        return int(_av_cls.authorizationStatusForMediaType_("soun"))
    except Exception:
        return 3


_sd_lock = threading.Lock()


def _sd():
    try:
        import sounddevice  # type: ignore
        return sounddevice
    except Exception as e:                            # noqa: BLE001
        raise SourceError(f"Запис із мікрофона недоступний у цій збірці: {type(e).__name__}: {e}"[:160])


def list_mics() -> List[str]:
    """Назви мікрофонів (без повторів)."""
    with _sd_lock:
        sd = _sd()
        api = sd.query_hostapis(sd.default.hostapi) if sd.query_devices() else None
        out: List[str] = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0 and (api is None or d["hostapi"] == sd.default.hostapi):
                if d["name"] not in out:
                    out.append(d["name"])
        return out


class MicSource:
    """Мікрофон (PortAudio)."""
    label = "мікрофон"

    def __init__(self, cb: Callable[[np.ndarray], None], device: str = "") -> None:
        self.cb, self.device = cb, device
        self.rate = RATE
        self.stream = None

    def start(self) -> None:
        p = mic_permission()
        if p in (1, 2):
            raise SourceError("Немає доступу до мікрофона: Системні параметри → Приватність і безпека → "
                              "Мікрофон → увімкніть «Препарати»." if IS_MAC else "Немає доступу до мікрофона.")
        with _sd_lock:
            sd = _sd()
            try:                                     # перелік пристроїв PortAudio запам'ятовує — оновлюємо
                sd._terminate()
                sd._initialize()
            except Exception:
                pass
            dev = None
            if self.device:
                dev = next((i for i, d in enumerate(sd.query_devices())
                            if d["name"] == self.device and d["max_input_channels"] > 0), None)
            try:
                info = sd.query_devices(dev, "input")
            except Exception:
                raise SourceError("Мікрофон не знайдено — під'єднайте його або оберіть інший.")
            self.rate = int(info["default_samplerate"] or 48000)
            err: Optional[Exception] = None
            for ch in dict.fromkeys((1, min(2, int(info["max_input_channels"])))):
                try:
                    self.stream = sd.InputStream(device=dev, channels=ch, samplerate=self.rate, dtype="float32",
                                                 latency="high", callback=self._on)
                    self.stream.start()
                    return
                except Exception as e:                # noqa: BLE001
                    err, self.stream = e, None
            raise SourceError(("Мікрофон не вмикається: перевірте Параметри → Конфіденційність → Мікрофон. "
                               if IS_WIN else "Мікрофон не вмикається. ") + str(err)[:100])

    def _on(self, data, _n, _t, _st) -> None:
        self.cb(data.mean(axis=1) if data.shape[1] > 1 else data[:, 0].copy())

    def stop(self) -> None:
        s, self.stream = self.stream, None
        if s is not None:
            try:
                s.abort()
                s.close()
            except Exception:
                pass


class WinLoopback:
    """Windows: звук, який зараз грає в колонках/навушниках (WASAPI loopback)."""
    label = "звук комп'ютера"

    def __init__(self, cb: Callable[[np.ndarray], None]) -> None:
        self.cb = cb
        self.rate = 48000
        self.p = self.stream = None

    def start(self) -> None:
        try:
            import pyaudiowpatch as pa  # type: ignore
        except Exception as e:                        # noqa: BLE001
            raise SourceError(f"Запис звуку комп'ютера недоступний у цій збірці: {type(e).__name__}")
        self.pa = pa
        try:
            self.p = pa.PyAudio()
            d = self.p.get_default_wasapi_loopback()
            self.rate, self.ch = int(d["defaultSampleRate"]), max(1, int(d["maxInputChannels"]))
            self.stream = self.p.open(format=pa.paInt16, channels=self.ch, rate=self.rate, input=True,
                                      input_device_index=d["index"], frames_per_buffer=self.rate // 20,
                                      stream_callback=self._on)
            self.stream.start_stream()
        except Exception as e:                        # noqa: BLE001
            self.stop()
            raise SourceError(f"Не вдалося записати звук комп'ютера: {str(e)[:110]}")

    def _on(self, data, _n, _t, _st):
        x = np.frombuffer(data, np.int16).astype(np.float32) / 32768.0
        self.cb(x.reshape(-1, self.ch).mean(axis=1) if self.ch > 1 else x)
        return None, self.pa.paContinue

    def stop(self) -> None:
        s, p, self.stream, self.p = self.stream, self.p, None, None
        for f in ((lambda: s.stop_stream()), (lambda: s.close())) if s is not None else ():
            try:
                f()
            except Exception:
                pass
        if p is not None:
            try:
                p.terminate()
            except Exception:
                pass


_mac_cls = None


def _mac_output_class():
    """Клас-приймач ScreenCaptureKit (створюється один раз)."""
    global _mac_cls
    if _mac_cls is not None:
        return _mac_cls
    import objc  # type: ignore
    import CoreMedia  # type: ignore
    from Foundation import NSObject  # type: ignore

    class PrepAudioOutput(NSObject):
        @objc.typedSelector(b"v@:@^{opaqueCMSampleBuffer=}q")
        def stream_didOutputSampleBuffer_ofType_(self, _stream, sb, kind):
            if kind != 1 or sb is None:              # 1 — SCStreamOutputTypeAudio
                return
            try:
                n = int(CoreMedia.CMSampleBufferGetNumSamples(sb))
                bb = CoreMedia.CMSampleBufferGetDataBuffer(sb)
                size = int(CoreMedia.CMBlockBufferGetDataLength(bb)) if bb is not None else 0
                if n <= 0 or size < n * 4:
                    return
                err, raw = CoreMedia.CMBlockBufferCopyDataBytes(bb, 0, size, None)
                if err:
                    return
                x = np.frombuffer(bytes(raw), np.float32)
                ch = len(x) // n                     # канали йдуть один за одним (planar)
                self.owner.cb(x[:n * ch].reshape(ch, n).mean(axis=0) if ch > 1 else x[:n].copy())
            except Exception as e:                    # noqa: BLE001
                self.owner.fail = f"{type(e).__name__}: {e}"

        @objc.typedSelector(b"v@:@@")
        def stream_didStopWithError_(self, _stream, err):
            self.owner.dead = True
            self.owner.fail = str(err.localizedDescription()) if err is not None else "зупинено"

    _mac_cls = PrepAudioOutput
    return _mac_cls


class MacSystemAudio:
    """macOS 13+: звук комп'ютера через ScreenCaptureKit (той самий дозвіл, що й для знімків екрана)."""
    label = "звук комп'ютера"

    def __init__(self, cb: Callable[[np.ndarray], None]) -> None:
        self.cb = cb
        self.rate = 48000
        self.stream = self.out = None
        self.dead = False
        self.fail = ""

    def start(self) -> None:
        try:
            import ScreenCaptureKit as SCK  # type: ignore
            from CoreMedia import CMTimeMake  # type: ignore
        except Exception as e:                        # noqa: BLE001
            raise SourceError(f"Запис звуку комп'ютера недоступний у цій збірці: {type(e).__name__}")
        box: Dict = {}
        ev = threading.Event()

        def got(content, err) -> None:
            box["c"], box["e"] = content, err
            ev.set()

        SCK.SCShareableContent.getShareableContentWithCompletionHandler_(got)
        if not ev.wait(10):
            raise SourceError("macOS не відповіла на запит звуку комп'ютера — спробуйте ще раз.")
        c = box.get("c")
        if c is None or not c.displays():
            raise SourceError("Немає дозволу на звук комп'ютера: Системні параметри → Приватність і безпека → "
                              "«Запис екрана і системного звуку» → увімкніть «Препарати».")
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setCapturesAudio_(True)
        cfg.setExcludesCurrentProcessAudio_(True)
        cfg.setSampleRate_(48000)
        cfg.setChannelCount_(1)
        cfg.setWidth_(2)                              # картинка нам не потрібна — найменша й найрідша
        cfg.setHeight_(2)
        cfg.setMinimumFrameInterval_(CMTimeMake(1, 1))
        flt = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(c.displays()[0], [])
        self.out = _mac_output_class().alloc().init()
        self.out.owner = self
        self.stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(flt, cfg, self.out)
        ok, err = self.stream.addStreamOutput_type_sampleHandlerQueue_error_(self.out, 1, None, None)
        if not ok:
            raise SourceError(f"Звук комп'ютера: {err.localizedDescription() if err is not None else 'помилка'}")
        box.clear()
        ev.clear()

        def started(err) -> None:
            box["e"] = err
            ev.set()

        self.stream.startCaptureWithCompletionHandler_(started)
        if not ev.wait(10):
            raise SourceError("macOS не відповіла на запит звуку комп'ютера — спробуйте ще раз.")
        if box.get("e") is not None:
            raise SourceError(f"Звук комп'ютера: {box['e'].localizedDescription()}"[:160])

    def stop(self) -> None:
        s, self.stream = self.stream, None
        if s is not None:
            try:
                s.stopCaptureWithCompletionHandler_(lambda _e: None)
            except Exception:
                pass


def make_source(kind: str, cb: Callable[[np.ndarray], None], device: str = ""):
    if kind == "mic":
        return MicSource(cb, device)
    if IS_MAC:
        return MacSystemAudio(cb)
    if IS_WIN:
        return WinLoopback(cb)
    raise SourceError("Звук комп'ютера підтримується лише на macOS і Windows.")


# --------------------------------------------------------------------------- рушій
class Voice(QObject):
    """Слухає, розпізнає, шукає. Уся робота — у власних потоках; назад — лише сигналами Qt."""
    state = Signal(str, str)        # текст, рівень: busy|ok|warn|error|info
    level = Signal(float, bool)     # 0…1, чи чути голос
    heard = Signal(str)             # останній розпізнаний текст
    hit = Signal(dict)              # {"items": [QItem], "text", "auto": bool, "time"}
    miss = Signal(str, str)         # «повтор» без збігу: розпізнаний текст, пояснення
    tested = Signal(bool, str)
    usage = Signal(float, float)    # хвилин звуку за запуск, ≈ $

    def __init__(self) -> None:
        super().__init__()
        self.index: Optional[VoiceIndex] = None
        self.kw: List[str] = []
        self.cfg: Dict = {}
        self.shown: List = []           # питання, що зараз на екрані (оновлює вікно)
        self.paused = False
        self.on = False
        self.stt: Callable[[bytes], str] = self._stt      # у тестах підміняється
        self.source = make_source
        self._gen = 0                   # покоління: після вимкнення старі потоки мовчки завершуються
        self._q: "queue.Queue" = queue.Queue()
        self._jobs: "queue.Queue" = queue.Queue(maxsize=6)
        self._ch: Dict[str, Channel] = {}
        self._lock = threading.Lock()
        self._texts: Deque[Dict] = deque(maxlen=40)       # {"ch","a","b","text"|None}
        self._seen: Dict[Tuple, float] = {}
        self._prev: Dict[str, Tuple[float, str]] = {}
        self._last_hit = -1
        self._seq = 0
        self._hold = 0.0
        self._sent: Deque[float] = deque()
        self.seconds = 0.0
        self._workers = False
        self._thread: Optional[threading.Thread] = None

    def set_index(self, idx: Optional[VoiceIndex]) -> None:
        self.index = idx
        self.kw = idx.keywords(400) if idx else []

    # ---------------------------------------------------------- керування
    def configured(self) -> bool:
        return bool(self.cfg.get("key") if self.cfg.get("via") == "openai" else self.cfg.get("password"))

    def start(self, cfg: Dict) -> None:
        self.stop()
        self.cfg = dict(cfg)
        if self.index is None:
            return
        if not self.configured():
            self.state.emit("Вкажіть " + ("API-ключ OpenAI" if cfg.get("via") == "openai" else "пароль сайту")
                            + " у налаштуваннях → Голос", "warn")
            return
        self._gen += 1
        self.on = True
        self._hold = 0.0
        self._q = queue.Queue()
        self._ch = {}
        with self._lock:
            self._texts.clear()
        self._prev.clear()
        if not self._workers:
            self._workers = True
            for i in range(3):
                threading.Thread(target=self._work, daemon=True, name=f"stt{i}").start()
        self._thread = threading.Thread(target=self._loop, args=(self._gen, self._q, self._thread), daemon=True,
                                        name="voice")
        self._thread.start()

    def stop(self, wait: float = 0.0) -> None:
        self._gen += 1
        self.on = False
        self.level.emit(0.0, False)
        if wait and self._thread is not None:
            self._thread.join(wait)

    def set_paused(self, on: bool) -> None:
        self.paused = on

    # ---------------------------------------------------------- потік звуку
    def _loop(self, gen: int, q: "queue.Queue", before: Optional[threading.Thread]) -> None:
        if before is not None:
            before.join(5)                   # попередній запис має звільнити мікрофон раніше, ніж відкриється новий
        kinds = {"mic": ["mic"], "sys": ["sys"], "both": ["sys", "mic"]}.get(self.cfg.get("source"), ["mic"])
        st = {k: {"src": None, "rs": None, "ch": Channel(k), "t": 0.0, "nz": 0.0, "retry": 0.0, "err": "",
                  "perm": 3} for k in kinds}
        self._ch = {k: v["ch"] for k, v in st.items()}
        t_level = 0.0
        said = ""

        def open_(k: str) -> None:
            v = st[k]
            v["retry"] = time.monotonic() + 5.0
            v["perm"] = mic_permission() if k == "mic" else 3
            try:
                src = self.source(k, lambda x, k=k: q.put((k, x)), self.cfg.get("device") or "")
                v["src"] = src
                src.start()
                v["rs"] = Resampler(src.rate)
                v["t"] = v["nz"] = time.monotonic()
                v["err"] = ""
            except Exception as e:                    # noqa: BLE001
                if not isinstance(e, SourceError):
                    traceback.print_exc()
                close(k)
                v["err"] = str(e) or type(e).__name__

        def close(k: str) -> None:
            s, st[k]["src"] = st[k]["src"], None
            if s is not None:
                try:
                    s.stop()
                except Exception:
                    pass

        try:
            for k in kinds:
                open_(k)
            while gen == self._gen:
                try:
                    k, x = q.get(timeout=0.1)
                except queue.Empty:
                    k, x = "", None
                now = time.monotonic()
                if k and st[k]["src"] is not None and st[k]["rs"] is not None:
                    v = st[k]
                    v["t"] = now
                    if x.size and float(np.max(np.abs(x))) > 1e-6:
                        v["nz"] = now
                    self._feed(v["ch"], v["rs"].feed(x))
                for kk, v in st.items():
                    if v["src"] is None:
                        if now >= v["retry"]:
                            open_(kk)
                        continue
                    if kk == "mic" and v["perm"] == 0 and now - v["retry"] > -4:
                        # перше ввімкнення: macOS саме питає дозвіл; щойно його дали — відкриваємо заново
                        p = mic_permission()
                        v["retry"] = now + 5.0
                        if p != 0:
                            close(kk)
                            open_(kk)
                            continue
                    if getattr(v["src"], "dead", False):
                        close(kk)
                        v["err"], v["retry"] = "Запис звуку перервано — вмикаю знову…", now + 2.0
                    elif kk == "sys" and now - v["t"] > 0.25:
                        # поки нічого не грає, система може не давати звуку зовсім — це тиша, а не збій
                        self._feed(v["ch"], np.zeros(int((now - v["t"]) * RATE), np.float32))
                        v["t"] = now
                        if IS_WIN and now - v["nz"] > 20:       # могли перемкнути навушники — беремо поточний вихід
                            close(kk)
                            open_(kk)
                    elif kk == "mic" and now - v["t"] > 3.0:
                        close(kk)
                        v["err"], v["retry"] = "Мікрофон від'єднано — чекаю на нього…", now
                if now - t_level >= 0.1:
                    t_level = now
                    chs = [v["ch"] for v in st.values() if v["src"] is not None]
                    r = max((c.rms for c in chs), default=0.0)
                    self.level.emit(min(1.0, (r ** 0.5) * 4.0), any(c.voice for c in chs))
                    errs = [v["err"] for v in st.values() if v["err"]]
                    dumb = [kk for kk, v in st.items() if kk == "mic" and v["src"] is not None and now - v["nz"] > 8]
                    msg, lv = (errs[0], "error") if errs else (
                        ("Мікрофон мовчить — перевірте дозвіл або оберіть інший", "warn") if dumb else ("", "ok"))
                    if msg != said:
                        said = msg
                        self.state.emit(msg, lv)
        finally:
            for k in kinds:
                close(k)

    def _feed(self, ch: Channel, x: np.ndarray) -> None:
        for a, b in ch.feed(x, self.cfg.get("sens", "high")):
            if self.cfg.get("auto", True) and not self.paused:
                self._send(ch, a, b)

    # ---------------------------------------------------------- надсилання фраз
    def _send(self, ch: Channel, a: int, b: int) -> None:
        now = time.monotonic()
        if now < self._hold:
            return
        while self._sent and now - self._sent[0] > 60:
            self._sent.popleft()
        if len(self._sent) >= 35:                     # сервер приймає до 40 запитів на хвилину
            return
        self._seq += 1
        rec = {"ch": ch.name, "a": a, "b": b, "text": None, "seq": self._seq, "gen": self._gen, "t": now}
        with self._lock:
            self._texts.append(rec)
        try:
            self._jobs.put_nowait((rec, ch.tail(a, b)))
            self._sent.append(now)
        except queue.Full:
            rec["text"] = ""

    def _work(self) -> None:
        while True:
            rec, x = self._jobs.get()
            text = ""
            try:
                if rec["gen"] == self._gen:
                    text = self._recognize(x)
            except SttError as e:
                self._hold = time.monotonic() + e.hold
                self.state.emit(str(e), "error" if e.fatal else "warn")
            except Exception as e:                    # noqa: BLE001
                traceback.print_exc()
                self.state.emit(f"Помилка розпізнавання: {type(e).__name__}", "warn")
            rec["text"] = text
            if text and rec["gen"] == self._gen:
                try:
                    self._auto(rec)
                except Exception:
                    traceback.print_exc()

    def _stt(self, wav: bytes) -> str:
        if self.cfg.get("via") == "openai":
            return stt_openai(self.cfg.get("key", ""), wav, self.kw)
        return stt_site(self.cfg.get("url") or SITE_URL, self.cfg.get("password", ""), wav, self.kw)

    def _recognize(self, x: np.ndarray) -> str:
        wav, pk = to_wav(x)
        if pk < 0.0004:
            return ""
        text = clean_text(self.stt(wav), self.kw)
        self.seconds += len(x) / RATE
        self.usage.emit(self.seconds / 60, self.seconds / 60 * PRICE_MIN)
        return text

    # ---------------------------------------------------------- рішення
    @staticmethod
    def _key(items: Sequence) -> Tuple:
        return tuple(i.qid for i in items)

    def _auto(self, rec: Dict) -> None:
        text, now = rec["text"], time.monotonic()
        self.heard.emit(text)
        if self.paused or self.index is None:
            return
        r = self.index.find_all(text)
        if r is None:
            prev = self._prev.get(rec["ch"])
            if prev and rec["t"] - prev[0] < JOIN_S + (rec["b"] - rec["a"]) / RATE:
                r = self.index.find(prev[1] + " " + text, True)      # «Розкажіть про…» [пауза] «…гіпоксію»
        if r is None:
            self._prev[rec["ch"]] = (rec["t"], text)
            return
        self._prev.pop(rec["ch"], None)
        if self.index.is_reading(text, self.shown):
            return                                     # студент читає відповідь уголос
        if any(i is s or (i.sub and not s.sub and s.parent is i.parent) for s in self.shown for i in r["items"][:1]):
            self._seen[self._key(r["items"])] = now
            return                                     # відповідь уже на екрані
        k = self._key(r["items"])
        if rec["seq"] < self._last_hit:
            return                                     # запізніла відповідь на давнішу фразу
        fresh = now - self._seen.get(k, -1e9) > REPEAT_S
        self._seen[k] = now
        if not fresh:
            return
        self._last_hit = rec["seq"]
        self.hit.emit({"items": r["items"], "text": text, "auto": True, "time": now - rec["t"], "why": r["why"]})

    def replay(self) -> bool:
        """«Що сказали?» — знайти питання в останніх N секундах."""
        if not self.on:
            return False
        threading.Thread(target=self._replay, args=(self._gen,), daemon=True, name="replay").start()
        return True

    def _window(self, win: float) -> Tuple[Optional[Channel], int, int, List[Tuple[int, int]]]:
        """Канал, у якому говорили, і відрізок: останні win секунд, розширені до початку фрази."""
        best = (None, 0, 0, [])
        best_v = 0
        for ch in self._ch.values():
            b = ch.total
            a = max(0, b - int(win * RATE))
            sp = [s for s in ch.spans if s[1] > a]
            if ch.in_s:
                sp.append((ch.a, b))
            v = sum(min(s[1], b) - max(s[0], a) for s in sp)
            if v > best_v:
                a = max(b - 14 * RATE, min([a] + [s[0] for s in sp]))
                a = max(a, min(s[0] for s in sp))
                best, best_v = (ch, a, b, sp), v
        return best

    def _replay(self, gen: int) -> None:
        t0 = time.monotonic()
        try:
            ch, a, b, spans = self._window(float(self.cfg.get("window", 5)))
            if ch is None or b - a < RATE // 3:
                self.miss.emit("", "тиша")
                return
            text = ""
            with self._lock:
                recs = {(r["a"], r["b"]): r for r in self._texts if r["ch"] == ch.name}
            if not ch.in_s and spans and all(s in recs for s in spans):
                until = time.monotonic() + 6           # фрази вже розпізнаються автопідказками — другий раз не платимо
                while any(recs[s]["text"] is None for s in spans) and time.monotonic() < until:
                    time.sleep(0.05)
                text = " ".join(recs[s]["text"] or "" for s in spans).strip()
            if not text:
                self.state.emit("Розпізнаю…", "busy")
                text = self._recognize(ch.tail(a, b))
            if gen != self._gen:
                return
            if not text:
                self.miss.emit("", "не розібрати")
                return
            self.heard.emit(text)
            r = self.index.find(text, False) if self.index else None
            if r is None:
                self.miss.emit(text, "")
                return
            self._seen[self._key(r["items"])] = time.monotonic()
            self._last_hit = self._seq
            self.hit.emit({"items": r["items"], "text": text, "auto": False, "time": time.monotonic() - t0,
                           "why": r["why"]})
        except SttError as e:
            self.state.emit(str(e), "error" if e.fatal else "warn")
            self.miss.emit("", str(e))
        except Exception as e:                         # noqa: BLE001
            traceback.print_exc()
            self.miss.emit("", f"{type(e).__name__}: {e}")

    # ---------------------------------------------------------- перевірка з налаштувань
    def test(self, cfg: Dict, secs: float = 4.0) -> None:
        threading.Thread(target=self._test, args=(dict(cfg), secs), daemon=True, name="voicetest").start()

    def _test(self, cfg: Dict, secs: float) -> None:
        old = self.cfg
        src = None
        self.stop(5)                                   # мікрофон має бути вільний; вікно потім увімкне слухання знову
        try:
            if not (cfg.get("key") if cfg.get("via") == "openai" else cfg.get("password")):
                self.tested.emit(False, "Спершу вкажіть " + ("API-ключ OpenAI." if cfg.get("via") == "openai"
                                                             else "пароль сайту."))
                return
            buf: List[np.ndarray] = []
            kind = "mic" if cfg.get("source") != "sys" else "sys"
            src = self.source(kind, buf.append, cfg.get("device") or "")
            src.start()
            t_end = time.monotonic() + secs
            if kind == "mic" and mic_permission() == 0:
                t_end += 20                            # користувач саме відповідає на запит системи
                while mic_permission() == 0 and time.monotonic() < t_end:
                    time.sleep(0.2)
                src.stop()
                buf.clear()
                src.start()
                t_end = time.monotonic() + secs
            while time.monotonic() < t_end:
                time.sleep(0.1)
                if buf:
                    r = float(np.sqrt(np.mean(buf[-1] ** 2))) if buf[-1].size else 0.0
                    self.level.emit(min(1.0, (r ** 0.5) * 4.0), r > 0.002)
            rate = src.rate
            src.stop()
            src = None
            x = Resampler(rate).feed(np.concatenate(buf)) if buf else np.zeros(0, np.float32)
            what = "мікрофон" if kind == "mic" else "звук комп'ютера"
            if not len(x) or float(np.max(np.abs(x))) < 0.0004:
                self.tested.emit(False, f"Тиша: {what} не дає звуку. " + (
                    "Перевірте дозвіл і чи той мікрофон обрано." if kind == "mic" else
                    "Увімкніть якийсь звук (відео, Zoom) і повторіть."))
                return
            self.cfg = cfg
            text = self._recognize(x)
            if not text:
                self.tested.emit(True, f"Звук є ({what}), сервер відповідає, але слів не розібрано — скажіть голосніше.")
                return
            r = self.index.find(text, False) if self.index else None
            self.tested.emit(True, f"Працює. Почуто: «{text[:140]}»" + (
                f" → питання {r['items'][0].number}" if r else ""))
        except (SttError, SourceError) as e:
            self.tested.emit(False, str(e))
        except Exception as e:                         # noqa: BLE001
            traceback.print_exc()
            self.tested.emit(False, f"Помилка: {type(e).__name__}: {e}"[:200])
        finally:
            if src is not None:
                try:
                    src.stop()
                except Exception:
                    pass
            self.cfg = old
            self.level.emit(0.0, False)
