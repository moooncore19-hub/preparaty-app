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

SYSTEM_TMPL = """Ти — досвідчений патоморфолог і викладач. Тобі дають знімок екрана, на якому є одне або кілька зображень патоморфологічних препаратів (мікропрепарати H&E та спецзабарвлення, макропрепарати, клінічні фото, ІГХ, електронограми). Інтерфейс сайту, текст і кнопки ігноруй.

Для КОЖНОГО препарату на екрані визнач діагноз і поясни, за якими ознаками. Якщо препарат відповідає позиції зі списку бази нижче — вкажи її номер у полі "db_n", інакше null. Обирай номер лише за реальної відповідності.

Відповідай ТІЛЬКИ валідним JSON без markdown, українською:
{"items":[{"name":"діагноз/назва препарату","db_n":12,"confidence":0.0-1.0,"type":"МІКРОПРЕПАРАТ|МАКРОПРЕПАРАТ|ІГХ|ЕЛЕКТРОНОГРАМА|КЛІНІЧНЕ ФОТО","organ":"орган","process":"патологічний процес (коротко)","stain":"забарвлення або «не фарбується»","features":["ознака 1","ознака 2","ознака 3"]}]}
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
        })
    return out


def guess(img_bgr: np.ndarray, api_key: str, model: str, catalog: str,
          timeout: float = 25.0) -> Dict:
    """Повертає {"items": [...], "time": сек}. Кидає RuntimeError з українським текстом."""
    if not api_key:
        raise RuntimeError("Не вказано API-ключ Anthropic (Налаштування → ШІ-здогадка).")
    t0 = time.perf_counter()
    body = {
        "model": model,
        "max_tokens": 900,
        "system": [{"type": "text", "text": SYSTEM_TMPL.replace("{catalog}", catalog),
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": _encode(img_bgr)}},
            {"type": "text", "text": "Визнач препарати на цьому знімку екрана. Лише JSON."},
        ]}],
    }
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-api-key": api_key.strip(),
                                          "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        if e.code == 401:
            raise RuntimeError("Невірний API-ключ Anthropic.")
        if e.code == 404:
            raise RuntimeError(f"Модель «{model}» недоступна. Оберіть іншу в налаштуваннях.")
        if e.code == 429:
            raise RuntimeError("Перевищено ліміт запитів до ШІ. Спробуйте трохи пізніше.")
        raise RuntimeError(f"Помилка ШІ ({e.code}): {msg}".strip())
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"Немає з'єднання з ШІ: {getattr(e, 'reason', e)}")
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    try:
        items = _parse(text)
    except Exception:
        raise RuntimeError("ШІ повернув відповідь у неочікуваному форматі.")
    u = resp.get("usage") or {}
    return {"items": items, "time": time.perf_counter() - t0, "cost": cost_usd(model, u)}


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
