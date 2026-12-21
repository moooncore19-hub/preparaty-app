from __future__ import annotations

import json
import os
from typing import Any, Dict

from .hotkey import DEFAULT_HOTKEY, DEFAULT_VOICE_HOTKEY
from .paths import settings_path

DEFAULTS: Dict[str, Any] = {
    "hotkey": dict(DEFAULT_HOTKEY),
    "mode": "manual",            # manual | auto
    "interval": 5,               # сек: як часто робити знімок в авто-режимі
    "screen": "cursor",          # cursor | all | <номер екрана з 1>
    "quality": "high",           # high | fast
    "capture": "auto",           # auto | mss | screencapture
    "on_top": True,
    "ai_enabled": True,
    "ai_in_auto": True,
    "ai_deep": True,             # ШІ «думає» перед відповіддю (точніше, повільніше)
    "api_key": "",
    "model": "claude-sonnet-5-5",
    "min_inliers": 10,
    "check_updates": True,
    "bg_preset": "graphite",     # колір фону
    "bg_custom": "#1B2333",      # свій колір фону
    "bg_pattern": "blobs",       # blobs | dots | lines | grid | none
    "bg_transparency": 0,        # 0..100 %, > 0 — справжнє розмиття під вікном
    "idle_pause_min": 10,        # пауза ШІ в авто-режимі після N хв бездіяльності (0 = ніколи)
    "tab": "preps",              # preps | questions
    "q_detail": "m",             # «Питання»: обсяг відповіді — m середній | s короткий | a повний
    "q_feed": False,             # «Питання»: стрічка — нові відповіді зверху, старі лишаються нижче
    "voice_on": False,           # голос: слухати питання (опція)
    "voice_source": "mic",       # mic | sys (звук комп'ютера) | both
    "voice_device": "",          # назва мікрофона ("" — системний)
    "voice_via": "site",         # розпізнавання: site (сервер сайту, пароль) | openai (свій ключ)
    "voice_url": "",             # адреса сервера сайту ("" — стандартна)
    "voice_pw": "",
    "voice_key": "",
    "voice_auto": True,          # автопідказки
    "voice_sens": "high",        # max | high | mid | low
    "voice_win": 5,              # «Що сказали?»: скільки секунд назад
    "voice_hotkey": dict(DEFAULT_VOICE_HOTKEY),
    "q_ai_limit": 15,            # «Питання»: скільки секунд чекати на ШІ (0 = без ліміту)
    "q_font_px": 14,             # «Питання»: розмір тексту відповіді, px
    "q_fit": True,               # зменшувати шрифт, щоб відповідь вміщалася у вікно без прокрутки
    "q_min_px": 11,              # до якого розміру можна зменшувати, px
}


class Settings:
    def __init__(self) -> None:
        self.path = settings_path()
        self.data: Dict[str, Any] = dict(DEFAULTS)
        try:
            with open(self.path, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except Exception:
            pass

    def __getitem__(self, k: str) -> Any:
        return self.data[k]

    def __setitem__(self, k: str, v: Any) -> None:
        self.data[k] = v
        self.save()

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)   # тут зберігається API-ключ
        except OSError:
            pass
