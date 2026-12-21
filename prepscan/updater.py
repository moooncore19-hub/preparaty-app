"""Оновлення програми.

Два режими:
  * «app» — зібраний застосунок (.app з DMG): перевіряє останній реліз на GitHub,
    завантажує DMG своєї архітектури, після виходу програми підміняє .app і
    запускає нову версію.
  * «git» — запуск із вихідного коду (run.command) у git-клоні: git fetch / git pull.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional, Tuple

from .paths import base_dir, user_dir
from .version import __version__

try:  # створюється під час збірки в GitHub Actions
    from . import _build_info as _bi  # type: ignore
except Exception:  # pragma: no cover
    _bi = None

API = "https://api.github.com"
UA = f"PrepScanner/{__version__}"


@dataclass
class UpdateInfo:
    mode: str                       # app | git
    version: str
    notes: str = ""
    asset_name: str = ""
    asset_url: str = ""             # публічне посилання на DMG
    asset_api_url: str = ""         # API-посилання (для приватного репозиторію)
    size: int = 0
    behind: int = 0                 # для git: на скільки комітів відстаємо
    requirements_changed: bool = False
    extra: dict = field(default_factory=dict)


class UpdateError(RuntimeError):
    pass


# ------------------------------------------------------------------ загальне
def current_version() -> str:
    return __version__


def parse_version(v: str) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:4]) or (0,)


def is_newer(remote: str, local: str) -> bool:
    return parse_version(remote) > parse_version(local)


def repo() -> str:
    return getattr(_bi, "REPO", "") or os.environ.get("PREP_UPDATE_REPO", "")


def _token() -> str:
    return getattr(_bi, "TOKEN", "") or os.environ.get("PREP_UPDATE_TOKEN", "")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def mode() -> str:
    if is_frozen():
        return "app" if repo() else "none"
    if os.path.isdir(os.path.join(base_dir(), ".git")) and shutil.which("git"):
        return "git"
    return "app" if repo() else "none"


def mode_text() -> str:
    m = mode()
    if m == "app":
        return f"GitHub: {repo()}"
    if m == "git":
        return "git (вихідний код)"
    return "не налаштовано"


def check() -> Optional[UpdateInfo]:
    m = mode()
    if m == "git":
        return _check_git()
    if m == "app":
        return _check_github()
    return None


# ------------------------------------------------------------------ GitHub Releases
def _arch() -> str:
    a = platform.machine().lower()
    return "arm64" if a in ("arm64", "aarch64") else "x86_64"


class _StripAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """S3 відхиляє запит, якщо на нього переслано заголовок Authorization GitHub."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlparse(newurl).netloc != urllib.parse.urlparse(req.full_url).netloc:
            for h in ("Authorization", "authorization"):
                new.headers.pop(h, None)
                new.unredirected_hdrs.pop(h, None)
        return new


def _ssl():
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _open(url: str, accept: str, timeout: float = 15.0, auth: bool = True):
    headers = {"Accept": accept, "User-Agent": UA, "X-GitHub-Api-Version": "2022-11-28"}
    tok = _token()
    if auth and tok:
        headers["Authorization"] = f"Bearer {tok}"
    opener = urllib.request.build_opener(_StripAuthOnRedirect(), urllib.request.HTTPSHandler(context=_ssl()))
    return opener.open(urllib.request.Request(url, headers=headers), timeout=timeout)


def _check_github() -> Optional[UpdateInfo]:
    r = repo()
    try:
        with _open(f"{API}/repos/{r}/releases/latest", "application/vnd.github+json") as resp:
            rel = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None          # релізів ще немає (або репозиторій приватний без токена)
        raise UpdateError(f"GitHub відповів {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"Немає з'єднання з GitHub: {getattr(e, 'reason', e)}")
    ver = str(rel.get("tag_name", "")).lstrip("vV")
    if not ver or not is_newer(ver, __version__):
        return None
    if sys.platform == "win32":
        assets = [a for a in rel.get("assets", []) if str(a.get("name", "")).endswith("-setup.exe")]
        pick = assets[0] if assets else None
    else:
        arch = _arch()
        assets = [a for a in rel.get("assets", []) if str(a.get("name", "")).endswith(".dmg")]
        # лише своя архітектура: Intel-збірка на Apple Silicon працювала б через Rosetta і «застрягла» б на Intel
        pick = next((a for a in assets if a["name"].endswith(f"-{arch}.dmg")), None)
    if pick is None:
        return None
    notes = (rel.get("body") or "").strip()
    if len(notes) > 600:
        notes = notes[:600].rstrip() + "…"
    return UpdateInfo("app", ver, notes, pick["name"], pick.get("browser_download_url", ""),
                      pick.get("url", ""), int(pick.get("size") or 0))


def app_bundle_path() -> Optional[str]:
    """…/Препарати.app для зібраного застосунку."""
    if not is_frozen():
        return None
    p = os.path.abspath(sys.executable)
    while p and p != "/":
        if p.endswith(".app"):
            return p
        p = os.path.dirname(p)
    return None


def can_self_update() -> Tuple[bool, str]:
    if sys.platform == "win32":
        if not is_frozen():
            return False, "Автооновлення працює лише для встановленої програми."
        return True, ""
    app = app_bundle_path()
    if not app:
        return False, "Автооновлення працює лише для встановленого застосунку."
    if app.startswith("/Volumes/"):
        return False, "Спершу перетягніть програму з DMG у папку «Програми», запустіть звідти."
    if "/AppTranslocation/" in app:
        return False, ("macOS запустила програму з тимчасової копії. Перемістіть її в «Програми» "
                       "і відкрийте знову.")
    parent = os.path.dirname(app)
    if not (os.access(parent, os.W_OK) and os.access(app, os.W_OK)):
        return False, f"Немає прав на запис у «{parent}»."
    return True, ""


def download(info: UpdateInfo, progress: Optional[Callable[[int, int], None]] = None) -> str:
    tmp = tempfile.mkdtemp(prefix="prep_update_")
    path = os.path.join(tmp, info.asset_name or ("update.exe" if sys.platform == "win32" else "update.dmg"))
    if _token() and info.asset_api_url:
        resp = _open(info.asset_api_url, "application/octet-stream", timeout=60)
    else:
        resp = _open(info.asset_url, "application/octet-stream", timeout=60, auth=False)
    total = int(resp.headers.get("Content-Length") or info.size or 0)
    done = 0
    with resp, open(path, "wb") as f:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if total and done != total:
        raise UpdateError("Завантаження перервалося. Спробуйте ще раз.")
    return path


def install_app(path: str) -> None:
    if sys.platform == "win32":
        _install_windows(path)
    else:
        _install_mac(path)


def _install_windows(setup_exe: str) -> None:
    """Запускає інсталятор нової версії (з видимим віконцем перебігу). Інсталятор сам закриває
    програму, оновлює файли і запускає її знову (параметр /RELAUNCH=1, див. installer/preparaty.iss).
    Запускаємо його напряму, без проміжних сценаріїв: що менше ланок, то менше місць для збою."""
    ok, why = can_self_update()
    if not ok:
        raise UpdateError(why)
    log = os.path.join(user_dir(), "update_install.log")
    args = [setup_exe, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCANCEL",
            "/CLOSEAPPLICATIONS", "/FORCECLOSEAPPLICATIONS", "/RELAUNCH=1", f"/LOG={log}"]
    # інсталятор (і програма, яку він потім запустить) не мають успадкувати службові змінні
    # й теку пошуку DLL цієї збірки — інакше вони тримали б файли, які треба замінити
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    k32 = None
    try:
        import ctypes
        k32 = ctypes.windll.kernel32            # type: ignore[attr-defined]
        k32.SetDllDirectoryW(None)
    except Exception:
        k32 = None
    try:
        flags = 0x00000008 | 0x00000200         # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(args, creationflags=flags, close_fds=True, env=env,
                         cwd=os.path.dirname(setup_exe) or None)
    except OSError as e:
        if k32 is not None and getattr(sys, "_MEIPASS", None):
            try:
                k32.SetDllDirectoryW(sys._MEIPASS)   # type: ignore[attr-defined]
            except Exception:
                pass
        raise UpdateError(f"Не вдалося запустити інсталятор: {e}. Встановіть нову версію вручну зі сторінки "
                          "релізів на GitHub.")


def cleanup_temp(max_age_h: float = 3.0) -> None:
    """Прибирає завантажені раніше інсталятори оновлень із тимчасової теки (кожен — понад 100 МБ)."""
    try:
        root = tempfile.gettempdir()
        now = time.time()
        for name in os.listdir(root):
            if not name.startswith(("prep_update_", "prep_swap_")):
                continue
            p = os.path.join(root, name)
            try:
                if os.path.isdir(p) and now - os.path.getmtime(p) > max_age_h * 3600:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
    except Exception:
        pass


def _install_mac(dmg: str) -> None:
    """Готує нову версію поруч зі старою і запускає помічник, що підмінить її після виходу."""
    ok, why = can_self_update()
    if not ok:
        raise UpdateError(why)
    target = app_bundle_path()
    parent = os.path.dirname(target)
    mnt = tempfile.mkdtemp(prefix="prep_mnt_")
    r = subprocess.run(["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen",
                        "-mountpoint", mnt, dmg], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise UpdateError("Не вдалося відкрити DMG: " + (r.stderr or "").strip()[:200])
    try:
        apps = [n for n in os.listdir(mnt) if n.endswith(".app")]
        if not apps:
            raise UpdateError("У DMG немає застосунку.")
        staged = os.path.join(parent, "." + os.path.basename(target) + ".new")
        if os.path.exists(staged):
            shutil.rmtree(staged, ignore_errors=True)
        r = subprocess.run(["/usr/bin/ditto", os.path.join(mnt, apps[0]), staged],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise UpdateError("Не вдалося скопіювати нову версію: " + (r.stderr or "").strip()[:200])
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", mnt, "-quiet", "-force"],
                       capture_output=True, timeout=60)
    subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", staged], capture_output=True)

    script = os.path.join(tempfile.mkdtemp(prefix="prep_swap_"), "swap.sh")
    with open(script, "w", encoding="utf-8") as f:
        f.write(SWAP_SCRIPT)
    log = os.path.join(user_dir(), "update.log")
    with open(log, "a", encoding="utf-8") as lf:
        subprocess.Popen(["/bin/bash", script, str(os.getpid()), target, staged, dmg],
                         stdout=lf, stderr=lf, stdin=subprocess.DEVNULL, start_new_session=True)


SWAP_SCRIPT = r"""#!/bin/bash
# $1 = pid старої програми, $2 = шлях до .app, $3 = нова версія (staged), $4 = dmg
PID="$1"; TARGET="$2"; NEW="$3"; DMG="$4"
echo "[$(date)] оновлення $TARGET"
for i in $(seq 1 300); do kill -0 "$PID" 2>/dev/null || break; sleep 0.2; done
OLD="${TARGET%/*}/.$(basename "$TARGET").old"
rm -rf "$OLD"
if mv "$TARGET" "$OLD" && mv "$NEW" "$TARGET"; then
  rm -rf "$OLD"
  echo "успішно"
else
  echo "помилка — повертаю стару версію"
  [ -d "$OLD" ] && [ ! -d "$TARGET" ] && mv "$OLD" "$TARGET"
  rm -rf "$NEW"
fi
rm -f "$DMG"
open "$TARGET"
"""


# ------------------------------------------------------------------ git
def _git(*args: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", base_dir(), *args], capture_output=True, text=True,
                          timeout=timeout)


def _check_git() -> Optional[UpdateInfo]:
    r = _git("fetch", "--quiet", timeout=30)
    if r.returncode != 0:
        raise UpdateError("git fetch: " + (r.stderr or "").strip()[:200])
    r = _git("rev-list", "--count", "HEAD..@{u}")
    if r.returncode != 0:
        return None              # немає відстежуваної гілки
    behind = int((r.stdout or "0").strip() or 0)
    if behind <= 0:
        return None
    ver = __version__
    r = _git("show", "@{u}:prepscan/version.py")
    if r.returncode == 0:
        m = re.search(r'"([^"]+)"', r.stdout)
        if m:
            ver = m.group(1)
    notes = _git("log", "--format=• %s", "-n", "8", "HEAD..@{u}").stdout.strip()
    req = _git("diff", "--quiet", "HEAD", "@{u}", "--", "requirements.txt").returncode != 0
    return UpdateInfo("git", ver, notes, behind=behind, requirements_changed=req)


def install_git(info: UpdateInfo) -> None:
    r = _git("pull", "--ff-only", timeout=120)
    if r.returncode != 0:
        raise UpdateError("git pull не вдався (є локальні зміни?): " + (r.stderr or "").strip()[:200])
    if info.requirements_changed:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r",
                            os.path.join(base_dir(), "requirements.txt")],
                           capture_output=True, text=True, timeout=900)
        if r.returncode != 0:
            raise UpdateError("Не вдалося встановити залежності: " + (r.stderr or "").strip()[-300:])


def restart_source() -> None:
    os.execv(sys.executable, [sys.executable, os.path.join(base_dir(), "main.py")])
