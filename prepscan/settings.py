from __future__ import annotations

import json
import os
from typing import Any, Dict

from .hotkey import DEFAULT_HOTKEY
from .paths import settings_path

DEFAULTS: Dict[str, Any] = {
    "hotkey": dict(DEFAULT_HOTKEY),
    "mode": "manual",            # manual | auto
    "interval": 5,               # сек, для авто-режиму
    "screen": "cursor",          # cursor | all | <номер екрана з 1>
    "quality": "high",           # high | fast
    "capture": "auto",           # auto | mss | screencapture
    "on_top": True,
    "ai_enabled": True,
    "ai_in_auto": True,
    "api_key": "",
    "model": "claude-sonnet-5-5",
    "min_inliers": 10,
    "check_updates": True,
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
