# -*- mode: python ; coding: utf-8 -*-
# Збірка: pyinstaller --noconfirm Preparaty.spec
import os
import re
import sys

ROOT = os.path.abspath(SPECPATH)  # noqa: F821
with open(os.path.join(ROOT, "prepscan", "version.py"), encoding="utf-8") as f:
    VERSION = re.search(r'"([^"]+)"', f.read()).group(1)

from PyInstaller.utils.hooks import collect_submodules  # noqa: E402

HIDDEN = ["prepscan._build_info", "certifi", "sounddevice", "_cffi_backend"]
EXTRA_DATAS = []
if sys.platform == "darwin":
    for mod in ("objc", "Foundation", "CoreFoundation", "Quartz", "CoreML", "Vision", "CoreMedia", "ScreenCaptureKit"):
        try:
            HIDDEN += collect_submodules(mod)
        except Exception:
            pass
elif sys.platform == "win32":
    HIDDEN += ["pyaudiowpatch"]
    try:
        HIDDEN += collect_submodules("winrt")
    except Exception:
        pass
    # таблиці проєкцій WinRT (_table.pywinrt) лежать поруч із модулями і потрібні під час імпорту;
    # зазвичай їх додає власний hook пакета winrt — дублюємо на випадок, якщо він не спрацює
    try:
        import winrt
        for base in list(winrt.__path__):
            for d, _dirs, files in os.walk(base):
                for fn in files:
                    if fn.endswith(".pywinrt"):
                        rel = os.path.relpath(d, os.path.dirname(base))
                        EXTRA_DATAS.append((os.path.join(d, fn), rel))
    except Exception:
        pass

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "data"), "data")] + EXTRA_DATAS,
    hiddenimports=HIDDEN,
    excludes=["tkinter", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Preparaty",
    console=False,
    upx=False,
    argv_emulation=False,
    icon=os.path.join(ROOT, "data", "ui", "icon.ico") if sys.platform == "win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Preparaty", upx=False)  # noqa: F821
app = BUNDLE(  # noqa: F821
    coll,
    name="Preparaty.app",
    icon=os.path.join(ROOT, "data", "ui", "icon.icns"),
    bundle_identifier="ua.prepscanner.app",
    version=VERSION,
    info_plist={
        "CFBundleName": "Препарати",
        "CFBundleDisplayName": "Препарати",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        # без цього рядка macOS аварійно закриває програму при першому зверненні до мікрофона
        "NSMicrophoneUsageDescription": "Щоб чути питання й одразу показувати відповідь (функція «Голос» у налаштуваннях).",
        "LSApplicationCategoryType": "public.app-category.education",
        "NSHumanReadableCopyright": "Препарати",
    },
)
