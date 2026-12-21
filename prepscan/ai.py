"""Здогадка через Claude API, коли зображення не знайдено в базі."""
from __future__ import annotations

import base64
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional

import cv2
import numpy as np

API_URL = "https://api.anthropic.com/v1/messages"
MODELS = [
    ("claude-sonnet-5-5", "Sonnet 5.5 — баланс точності й швидкості"),
    ("claude-haiku-5-5", "Haiku 5.5 — найшвидша"),
    ("claude-opus-5-5", "Opus 5.5 — найточніша, повільніша"),
]

SYSTEM_TMPL = """Ти — досвідчений патоморфолог і викладач патоморфології. Тобі дають:
  1) збільшений фрагмент екрана з препаратом (якщо його вдалося виділити);
  2) увесь екран для контексту — на ньому можуть бути підпис до фото, назва теми чи номер слайда.
Інтерфейс програм (Zoom, браузер, PDF), кнопки й обличчя людей ігноруй.

Для КОЖНОГО препарату працюй строго покроково:
1. Тип зображення: мікропрепарат (яке забарвлення: H&E, Судан, ШИК, трихром, конго-червоний…), макропрепарат, клінічне фото, ІГХ чи електронограма.
2. ОРГАН або тканина — лише за конкретними структурами, а не за кольором. Приклади: печінка — часточки, балки гепатоцитів, портальні тріади, на макро — форма частки, гладка капсула, перерізані судини й жовчні протоки; серце — кардіоміоцити, на макро — шлуночки, клапани, сосочкові м'язи; нирка — клубочки, канальці, на макро — кора/мозкова речовина, миска; легеня — альвеоли, бронхи; матка — міометрій, ендометрій, на макро — порожнина й шийка.
3. Патологічні зміни, які реально видно (колір, консистенція, вогнища, клітини, відкладення).
4. Діагноз + 1–2 найближчі альтернативи.
5. Список бази нижче — лише довідка. Вкажи номер у "db_n" тільки якщо діагноз ТОЧНО збігається з позицією (той самий орган і той самий процес); інакше null. Ніколи не підганяй відповідь під список.
Якщо на екрані є підпис із назвою препарату, що стосується саме цього зображення, — він має пріоритет над твоїм висновком.
Будь чесним щодо впевненості: нечітке або неоднозначне зображення — confidence не більше 0.5.

Відповідай ТІЛЬКИ валідним JSON без markdown, українською, саме в такому порядку полів:
{"items":[{"type":"МІКРОПРЕПАРАТ|МАКРОПРЕПАРАТ|ІГХ|ЕЛЕКТРОНОГРАМА|КЛІНІЧНЕ ФОТО","stain":"забарвлення або «не фарбується»","organ":"орган","observations":["що конкретно видно 1","2","3"],"name":"діагноз","differential":["альтернатива 1","альтернатива 2"],"process":"патологічний процес (коротко)","features":["ознака, за якою визначається 1","2","3"],"db_n":null,"confidence":0.0}]}
Якщо препаратів на екрані немає — {"items":[]}.

Список препаратів бази (номер. назва [тип]):
{catalog}"""


def build_catalog(entries: List[Dict]) -> str:
    return "\n".join(f'{e["id"]}. {e["title"]} [{e.get("tag", "")}]' for e in entries)


def _ssl_ctx() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def find_specimen(img_bgr: np.ndarray) -> Optional[np.ndarray]:
    """Вирізає з екрана найбільшу кольорову «фото»-область (препарат), без інтерфейсу.
    Повертає фрагмент або None, якщо надійно знайти не вдалося."""
    h, w = img_bgr.shape[:2]
    s = min(1.0, 960.0 / max(h, w))
    small = cv2.resize(img_bgr, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    block = 12
    by, bx = small.shape[0] // block, small.shape[1] // block
    if by < 6 or bx < 6:
        return None
    for sat_th in (35, 18):                    # спершу яскраві, потім бліді препарати
        col = ((hsv[..., 1] > sat_th) & (hsv[..., 2] > 40)).astype(np.float32)
        frac = col[:by * block, :bx * block].reshape(by, block, bx, block).mean(axis=(1, 3))
        m = (frac > 0.5).astype(np.uint8)
        k = np.ones((3, 3), np.uint8)
        m = cv2.morphologyEx(cv2.morphologyEx(m, cv2.MORPH_CLOSE, k), cv2.MORPH_OPEN, k)
        n, _lab, st, _c = cv2.connectedComponentsWithStats(m, 8)
        if n <= 1:
            continue
        i = 1 + int(np.argmax(st[1:, 4]))
        x, y, ww, hh, area = (int(v) for v in st[i])
        if area < 0.03 * by * bx or area > 0.9 * by * bx:
            continue
        f = block / s
        x0, y0, x1, y1 = x * f, y * f, (x + ww) * f, (y + hh) * f
        pad = 0.04 * max(x1 - x0, y1 - y0)
        x0, y0 = int(max(0, x0 - pad)), int(max(0, y0 - pad))
        x1, y1 = int(min(w, x1 + pad)), int(min(h, y1 + pad))
        if x1 - x0 < 120 or y1 - y0 < 120:
            continue
        return img_bgr[y0:y1, x0:x1]
    return None


def _encode(img_bgr: np.ndarray, max_side: int = 1568) -> str:
    h, w = img_bgr.shape[:2]
    s = min(1.0, max_side / float(max(h, w)))
    if s < 1.0:
        img_bgr = cv2.resize(img_bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _parse(text: str) -> List[Dict]:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("Відповідь ШІ не містить JSON")
    data = json.loads(text[a:b + 1])
    items = data.get("items", []) if isinstance(data, dict) else []
    out = []
    for it in items:
        if not isinstance(it, dict) or not it.get("name"):
            continue
        dbn = it.get("db_n")
        out.append({
            "name": str(it.get("name", "")).strip(),
            "db_n": str(dbn).strip() if dbn not in (None, "", "null") else None,
            "confidence": float(it.get("confidence") or 0),
            "type": str(it.get("type", "") or ""),
            "organ": str(it.get("organ", "") or ""),
            "process": str(it.get("process", "") or ""),
            "stain": str(it.get("stain", "") or ""),
            "features": [str(f) for f in (it.get("features") or []) if str(f).strip()],
            "observations": [str(f) for f in (it.get("observations") or []) if str(f).strip()],
            "differential": [str(f) for f in (it.get("differential") or []) if str(f).strip()],
        })
    return out


_THINKING_OK = True     # вимикається, якщо API не прийме параметр thinking


def guess(img_bgr: np.ndarray, api_key: str, model: str, catalog: str,
          timeout: float = 60.0, deep: bool = True) -> Dict:
    """Повертає {"items": [...], "time": сек, "cost": $}. Кидає RuntimeError з українським текстом."""
    global _THINKING_OK
    if not api_key:
        raise RuntimeError("Не вказано API-ключ Anthropic (Налаштування → ШІ-здогадка).")
    t0 = time.perf_counter()
    content = []
    crop = find_specimen(img_bgr)
    if crop is not None:
        content.append({"type": "text", "text": "Фрагмент 1 — збільшений препарат:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": _encode(crop, 1568)}})
        content.append({"type": "text", "text": "Фрагмент 2 — увесь екран (контекст і підписи):"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": _encode(img_bgr, 1280)}})
    else:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": _encode(img_bgr, 1568)}})
    content.append({"type": "text", "text": "Визнач препарат(и), працюючи покроково. Лише JSON."})
    body = {
        "model": model,
        "max_tokens": 1400,
        "system": [{"type": "text", "text": SYSTEM_TMPL.replace("{catalog}", catalog),
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}],
    }
    use_thinking = deep and _THINKING_OK
    if use_thinking:
        body["thinking"] = {"type": "enabled", "budget_tokens": 2000}
        body["max_tokens"] = 4000
    try:
        resp = _post(body, api_key, timeout)
    except _BadRequest as e:
        if not use_thinking:
            raise RuntimeError(f"Помилка ШІ (400): {e}")
        _THINKING_OK = False                 # модель/API не підтримує thinking — працюємо без нього
        body.pop("thinking", None)
        body["max_tokens"] = 1400
        try:
            resp = _post(body, api_key, timeout)
        except _BadRequest as e2:
            raise RuntimeError(f"Помилка ШІ (400): {e2}")
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    try:
        items = _parse(text)
    except Exception:
        raise RuntimeError("ШІ повернув відповідь у неочікуваному форматі.")
    u = resp.get("usage") or {}
    return {"items": items, "time": time.perf_counter() - t0, "cost": cost_usd(model, u),
            "cropped": crop is not None}


class _BadRequest(Exception):
    pass


def _post(body: Dict, api_key: str, timeout: float) -> Dict:
    model = body.get("model", "")
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-api-key": api_key.strip(),
                                          "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e0:
            if e0.code not in (500, 502, 503, 529):
                raise
            time.sleep(1.5)                  # сервер перевантажений — одна повторна спроба
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as r:
                return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        if e.code == 400:
            raise _BadRequest(msg)
        if e.code == 401:
            raise RuntimeError("Невірний API-ключ Anthropic.")
        if e.code == 404:
            raise RuntimeError(f"Модель «{model}» недоступна. Оберіть іншу в налаштуваннях.")
        if e.code == 429:
            raise RuntimeError("Перевищено ліміт запитів до ШІ. Спробуйте трохи пізніше.")
        if e.code in (500, 502, 503, 529):
            raise RuntimeError("Сервер ШІ перевантажений. Спробуйте ще раз за хвилину.")
        raise RuntimeError(f"Помилка ШІ ({e.code}): {msg}".strip())
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"Немає з'єднання з ШІ: {getattr(e, 'reason', e)}")




# Ціни $ за 1 млн токенів: (вхід, вихід, запис у кеш 5 хв, читання з кешу).
# Джерело: сторінка цін Anthropic (грудень 2026). Для невідомої моделі — як Sonnet.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.40),
}


def cost_usd(model: str, usage: Dict) -> float:
    pin, pout, pcw, pcr = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    g = lambda k: int(usage.get(k) or 0)  # noqa: E731
    return (g("input_tokens") * pin + g("output_tokens") * pout
            + g("cache_creation_input_tokens") * pcw + g("cache_read_input_tokens") * pcr) / 1e6


# ============================================================================ питання
Q_SYSTEM_TMPL = """Ти — викладач патофізіології стоматологічного факультету. Студент показує тобі свій екран:
або текст, розпізнаний з екрана (у ньому бувають помилки розпізнавання — «!», «/» чи «1» замість «і», латиниця замість схожих кириличних літер), або сам знімок екрана.

Завдання: знайти на екрані навчальні питання (з патофізіології чи суміжних тем) — питання викладача, білета, тесту, повідомлення в чаті — і відповісти на них.
Правила:
- Інтерфейс програм (Zoom, браузер), імена людей, час, кнопки — ігноруй.
- Якщо питання за змістом збігається з питанням з каталогу нижче — вкажи його id у "db" (напр. "1-13.2"; для питання цілком — "1-13"), а "answer" залиш порожнім.
- Зіставляй ТІЛЬКИ за змістом формулювання, НІКОЛИ за номером: номери на екрані («50.», «13.2») не пов'язані з id каталогу, а в каталозі дві частини з однаковими номерами 1–50. Питання про інше (інша хвороба, процес, показник) — це НЕ питання з каталогу, навіть якщо номер той самий. Сумніваєшся — "db": null і відповідай сам.
- Інакше дай КОРОТКУ відповідь — лише головне, як у шпаргалці: 1–4 пункти, кожен з нового рядка, починаючи з «- », разом до 40 слів; ключові терміни виділяй **так**. Без вступів і пояснень. Українською.
- Тест з варіантами відповідей: у "choice" — правильний варіант (літера і текст), у "answer" — 1–2 речення, чому саме він.
- Питання, вже знайдені в базі (перелік дасть студент), не повторюй.
- Не більше 6 питань за раз; якщо їх більше — візьми ті, що схожі на екзаменаційні.
- Якщо питань немає — {"items":[]}.

Відповідай ТІЛЬКИ валідним JSON без markdown:
{"items":[{"question":"формулювання питання (з виправленими помилками розпізнавання)","db":null,"choice":null,"answer":"- …\\n- …"}]}

Каталог питань бази (id формулювання; порожній — відповідай на все сам):
{catalog}"""


_QID = re.compile(r"(\d)\s*[-–—·:/]\s*(\d{1,3}(?:\.\d{1,2})?)")


def _json_objects(text: str) -> List[Dict]:
    """Усі цілі об'єкти {...} найглибшого рівня з тексту (навіть якщо JSON обірвано на півслові)."""
    out: List[Dict] = []
    depth, start, in_str, esc = 0, -1, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start >= 0:
                try:
                    obj = json.loads(text[start:i + 1])
                    if isinstance(obj, dict):
                        out.append(obj)
                except Exception:
                    pass
                start = -1
    return out


def _parse_q(text: str) -> List[Dict]:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    a, b = text.find("{"), text.rfind("}")
    if a < 0:
        raise ValueError("no json")
    raw: Optional[List] = None
    try:
        data = json.loads(text[a:b + 1])
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            raw = data["items"]
    except Exception:
        pass
    if raw is None:
        # відповідь обірвалася (ліміт довжини) або має зайвий текст — беремо цілі елементи списку
        k = text.find("[", a)
        raw = _json_objects(text[k + 1:]) if k >= 0 else []
        if not raw and '"items"' not in text:
            raise ValueError("bad json")
    out = []
    for it in raw:
        if not isinstance(it, dict) or not str(it.get("question", "")).strip():
            continue
        db = it.get("db")
        ch = it.get("choice")
        m = _QID.search(str(db)) if db not in (None, "", "null") else None
        out.append({"question": str(it.get("question", "")).strip(),
                    "db": f"{m.group(1)}-{m.group(2)}" if m else None,
                    "choice": str(ch).strip() if ch not in (None, "", "null") else None,
                    "answer": str(it.get("answer", "") or "").strip()})
    return out


def answer_questions(api_key: str, model: str, catalog: str, *, text: Optional[str] = None,
                     img_bgr: Optional[np.ndarray] = None, known: Optional[List[str]] = None,
                     timeout: float = 60.0) -> Dict:
    """Відповіді ШІ на питання з екрана. text — розпізнаний текст (дешевше), або img_bgr — знімок.
    Повертає {"items": [...], "time": сек, "cost": $}."""
    if not api_key:
        raise RuntimeError("Не вказано API-ключ Anthropic (Налаштування → ШІ).")
    t0 = time.perf_counter()
    content: List[Dict] = []
    if text:
        content.append({"type": "text", "text": "Текст з мого екрана (рядки в порядку читання):\n<<<\n" + text[:12000] + "\n>>>"})
    if img_bgr is not None:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": _encode(img_bgr, 1800)}})
    tail = "Знайди питання й відповідай. Лише JSON."
    if known:
        tail = "Уже знайдено в базі (не повторюй): " + ", ".join(known) + ". " + tail
    content.append({"type": "text", "text": tail})
    body = {
        "model": model,
        "max_tokens": 2000,
        "system": [{"type": "text", "text": Q_SYSTEM_TMPL.replace("{catalog}", catalog),
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}],
    }
    try:
        resp = _post(body, api_key, timeout)
    except _BadRequest as e:
        raise RuntimeError(f"Помилка ШІ (400): {e}")
    out = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    try:
        items = _parse_q(out)
    except Exception:
        raise RuntimeError("ШІ повернув відповідь у неочікуваному форматі.")
    return {"items": items, "time": time.perf_counter() - t0,
            "cost": cost_usd(model, resp.get("usage") or {}), "mode": "text" if text else "image"}
