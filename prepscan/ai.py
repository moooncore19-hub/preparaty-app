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


_REJECTED: Dict[str, set] = {}     # модель → параметри, яких вона не приймає


def _speed(body: Dict, effort: str, think: bool) -> None:
    """Глибина «роздумів». У нових моделей вони увімкнені самі й на високому рівні (десятки секунд),
    тому рівень задаємо явно; think=False — ще й вимикаємо попередні роздуми, де модель це дозволяє."""
    m = body["model"]
    body["output_config"] = {"effort": effort}
    if not think:
        if "sonnet" in m:
            body["thinking"] = {"type": "between_tools"}
        elif "haiku" in m:
            body["thinking"] = {"type": "disabled"}
    for k in _REJECTED.get(m, ()):
        body.pop(k, None)


def _post_speed(body: Dict, api_key: str, timeout: float) -> Dict:
    """Запит; якщо модель не приймає параметр роздумів — повторюємо без нього і запам'ятовуємо."""
    for k in ("thinking", "output_config", None):
        try:
            return _post(body, api_key, timeout)
        except _BadRequest as e:
            if k is None or not ({"thinking", "output_config"} & set(body)):
                raise RuntimeError(f"Помилка ШІ (400): {e}")
            if k in body:
                body.pop(k)
                if any(w in str(e).lower() for w in ("thinking", "effort", "output_config")):
                    _REJECTED.setdefault(body["model"], set()).add(k)
    raise RuntimeError("Помилка ШІ (400)")


def guess(img_bgr: np.ndarray, api_key: str, model: str, catalog: str,
          timeout: float = 60.0, deep: bool = True) -> Dict:
    """Повертає {"items": [...], "time": сек, "cost": $}. Кидає RuntimeError з українським текстом."""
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
        "max_tokens": 5000,           # разом із «роздумами»
        "system": [{"type": "text", "text": SYSTEM_TMPL.replace("{catalog}", catalog),
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": content}],
    }
    _speed(body, "medium" if deep else "low", think=deep)
    resp = _post_speed(body, api_key, timeout)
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
# ---------------------------------------------------------------- вкладка «Питання»
# ШІ тут робить лише дві речі: 1) читає питання зі знімка екрана (коли вбудоване розпізнавання
# тексту не впоралося) і 2) відповідає на питання, яких немає в базі. З базою питання зіставляє
# тільки сама програма — за текстом, тож ШІ не може «підставити» чуже питання за номером.

Q_STYLE = """Формат відповіді на відкрите питання — як у стислому конспекті для усної відповіді:
- 2–4 короткі смислові частини, разом 40–60 слів; кожна частина з нового рядка;
- лише суть: визначення, класифікація з поясненням у кілька слів, ключові механізми, приклади;
- ключовий термін на початку частини виділяй **так**; без вступів, без «отже», без повторення питання;
- українською, точна медична термінологія."""

READ_SYSTEM = """Ти читаєш знімок екрана студента-медика. На екрані можуть бути екзаменаційні питання
(білет, список питань у документі, слайд, чат) або тест із варіантами відповіді.

Завдання: виписати з екрана ВСІ питання і підпитання ДОСЛІВНО, нічого не додаючи і не виправляючи.
- Кожен заголовок питання і кожен підпункт — окремий елемент, у порядку зверху вниз, разом із номером,
  як він стоїть на екрані (наприклад «48. Ураження черепних нервів…», «48.1. Невралгія трійчастого нерва (4 б.)»).
- Не включай меню, кнопки, назви файлів, службовий текст програм, а також назви розділів і тем
  без номера питання (наприклад «Частина 2», «Тема: …»).
- Якщо рядок питання перенесено на кілька рядків екрана — це один елемент.
- НЕ відповідай на відкриті питання — лише випиши їх.
- Якщо це тест із варіантами: "text" — умова й питання, "options" — варіанти як на екрані,
  "choice" — правильний варіант дослівно, "why" — пояснення одним реченням.
- Якщо питань на екрані немає — {"items":[]}.

Відповідь — лише JSON без пояснень:
{"items":[{"text":"…","options":[],"choice":null,"why":""}]}"""

ANSWER_SYSTEM = """Ти — викладач патофізіології стоматологічного факультету. Дай відповіді на екзаменаційні
питання студента.

""" + Q_STYLE + """

Якщо питання — тест із варіантами: "choice" — правильний варіант дослівно, "answer" — пояснення одним реченням.

Якщо перед питаннями подано «Контекст» (усе, що було на екрані) — використовуй його лише щоб зрозуміти,
про що питання (наприклад, до якої теми належить підпункт «Визначення»). Відповідай тільки на
пронумеровані питання зі списку «Питання». Текст міг бути розпізнаний автоматично — у "question" віднови
помилки в літерах. Якщо пункт списку — не навчальне питання (чат, меню, заголовок) — просто пропусти його.

Відповідь — лише JSON без пояснень, по одному елементу на кожне питання, "n" — номер питання зі списку:
{"items":[{"n":1,"question":"формулювання питання","choice":null,"answer":"…"}]}"""

TEXT_SYSTEM = """Ти — викладач патофізіології стоматологічного факультету. Студент надсилає текст зі свого
екрана (розпізнаний автоматично, можливі дрібні помилки в літерах). У тексті є екзаменаційні питання
або тести — знайди їх і дай відповіді. Рядки, які не є питаннями (меню, чат, службовий текст), ігноруй.
Питання, перелічені як «уже є відповідь», пропусти.

""" + Q_STYLE + """

Якщо питання — тест із варіантами: "choice" — правильний варіант дослівно, "answer" — пояснення одним реченням.
Не більше 6 питань. Якщо питань немає — {"items":[]}.

Відповідь — лише JSON без пояснень:
{"items":[{"question":"формулювання питання (віднови помилки розпізнавання)","choice":null,"answer":"…"}]}"""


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


def _items(text: str) -> List[Dict]:
    """Список об'єктів з поля "items" відповіді ШІ (терпимо до обірваного JSON і зайвого тексту)."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    a, b = text.find("{"), text.rfind("}")
    if a < 0:
        raise ValueError("no json")
    try:
        data = json.loads(text[a:b + 1])
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return [x for x in data["items"] if isinstance(x, dict)]
    except Exception:
        pass
    k = text.find("[", a)
    raw = _json_objects(text[k + 1:]) if k >= 0 else []
    if not raw and '"items"' not in text:
        raise ValueError("bad json")
    return raw


def _s(v) -> str:
    return "" if v in (None, "null") else str(v).strip()


def _ask(api_key: str, model: str, system: str, content: List[Dict], max_tokens: int, timeout: float):
    if not api_key:
        raise RuntimeError("Не вказано API-ключ Anthropic (Налаштування → ШІ).")
    t0 = time.perf_counter()
    body = {"model": model, "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}]}
    _speed(body, "low", think=False)
    resp = _post_speed(body, api_key, timeout)
    out = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    try:
        items = _items(out)
    except Exception:
        raise RuntimeError("ШІ повернув відповідь у неочікуваному форматі.")
    return items, time.perf_counter() - t0, cost_usd(model, resp.get("usage") or {})


def read_screen(api_key: str, model: str, img_bgr: np.ndarray, timeout: float = 60.0) -> Dict:
    """ШІ виписує питання зі знімка екрана. Повертає {"items":[{"text","options","choice","why"}], "time", "cost"}."""
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": _encode(img_bgr, 1800)}},
               {"type": "text", "text": "Випиши питання з екрана. Лише JSON."}]
    raw, dt, cost = _ask(api_key, model, READ_SYSTEM, content, 4000, timeout)
    items = []
    for it in raw:
        text = _s(it.get("text") or it.get("question"))
        if not text:
            continue
        opts = it.get("options") if isinstance(it.get("options"), list) else []
        items.append({"text": text, "options": [_s(o) for o in opts if _s(o)],
                      "choice": _s(it.get("choice")) or None, "why": _s(it.get("why") or it.get("answer"))})
    return {"items": items[:24], "time": dt, "cost": cost}


def _answers(raw: List[Dict]) -> List[Dict]:
    out = []
    for it in raw:
        q = _s(it.get("question") or it.get("text"))
        ans, ch = _s(it.get("answer")), _s(it.get("choice")) or None
        if q and (ans or ch):
            out.append({"question": q, "choice": ch, "answer": ans})
    return out


def answer_questions(api_key: str, model: str, questions: List[str], context: Optional[List[str]] = None,
                     timeout: float = 60.0) -> Dict:
    """Відповіді ШІ на перелік питань (яких немає в базі). context — усі рядки, прочитані з екрана.
    Повертає {"items":[…]} тієї ж довжини й у тому ж порядку, що questions:
    {"question","choice","answer"} або None, якщо на питання ШІ не відповів."""
    questions = questions[:8]
    msg = ""
    if context:
        msg += "Контекст (усе з екрана):\n" + "\n".join("· " + c for c in context[:40]) + "\n\n"
    msg += "Питання:\n" + "\n".join(f"{i + 1}) {q}" for i, q in enumerate(questions)) + "\n\nЛише JSON."
    raw, dt, cost = _ask(api_key, model, ANSWER_SYSTEM, [{"type": "text", "text": msg}], 4000, timeout)
    out: List[Optional[Dict]] = [None] * len(questions)
    free = []
    for it in raw:
        ans, ch = _s(it.get("answer")), _s(it.get("choice")) or None
        if not (ans or ch):
            continue
        rec = {"question": _s(it.get("question") or it.get("text")), "choice": ch, "answer": ans}
        try:
            n = int(it.get("n")) - 1
        except (TypeError, ValueError):
            n = -1
        if 0 <= n < len(out) and out[n] is None:
            out[n] = rec
        else:
            free.append(rec)
    for rec in free:                       # без номера — по порядку у вільні місця
        if None in out:
            out[out.index(None)] = rec
    return {"items": out, "time": dt, "cost": cost}


def answer_from_text(api_key: str, model: str, text: str, known: Optional[List[str]] = None,
                     timeout: float = 60.0) -> Dict:
    """Відповіді ШІ на питання з розпізнаного тексту екрана (коли розпізнавання тексту працює добре)."""
    msg = "Текст з мого екрана (рядки в порядку читання):\n<<<\n" + text[:12000] + "\n>>>\n"
    if known:
        msg += "Уже є відповідь (пропусти): " + "; ".join(known[:12]) + "\n"
    raw, dt, cost = _ask(api_key, model, TEXT_SYSTEM, [{"type": "text", "text": msg + "Лише JSON."}],
                         4000, timeout)
    return {"items": _answers(raw)[:6], "time": dt, "cost": cost}
