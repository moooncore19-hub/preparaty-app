#!/bin/bash
# Локальна збірка Препарати.app і DMG (без GitHub). Оновлення в такій збірці не перевіряються.
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt "pyinstaller>=6.10"
.venv/bin/python tools/build_index.py
rm -rf build dist dmg
.venv/bin/pyinstaller --noconfirm Preparaty.spec
V=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' prepscan/version.py); A=$(uname -m)
mkdir dmg && ditto dist/Preparaty.app "dmg/Препарати.app" && ln -s /Applications dmg/Applications
codesign --force --deep --sign - "dmg/Препарати.app" || true
hdiutil create -volname "Препарати" -srcfolder dmg -ov -fs HFS+ -format UDZO "Preparaty-$V-$A.dmg"
rm -rf dmg
echo "Готово: Preparaty-$V-$A.dmg"
open .
