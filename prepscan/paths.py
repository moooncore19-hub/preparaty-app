from __future__ import annotations

import os
import sys

APP_NAME = "PrepScanner"


def base_dir() -> str:
    """Папка з ресурсами програми (data/)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS  # type: ignore[attr-defined]
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bundled_data_dir() -> str:
    return os.path.join(base_dir(), "data")


def user_dir() -> str:
    if sys.platform == "darwin":
        d = os.path.expanduser(f"~/Library/Application Support/{APP_NAME}")
    elif sys.platform == "win32":
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    else:
        d = os.path.expanduser(f"~/.{APP_NAME.lower()}")
    os.makedirs(d, exist_ok=True)
    return d


def user_db_dir() -> str:
    return os.path.join(user_dir(), "db")


def active_db_dir() -> str:
    """Імпортована користувачем база має пріоритет над вбудованою."""
    u = user_db_dir()
    if os.path.exists(os.path.join(u, "db.json")):
        return u
    return bundled_data_dir()


def index_cache_path() -> str:
    return os.path.join(user_dir(), "index.npz")


def settings_path() -> str:
    return os.path.join(user_dir(), "settings.json")
