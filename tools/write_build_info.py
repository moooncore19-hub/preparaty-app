"""Записує версію і репозиторій оновлень у збірку (викликається з GitHub Actions)."""
import os
import re
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
version, repo = sys.argv[1], sys.argv[2]
if not re.fullmatch(r"\d+(\.\d+){1,3}", version):
    sys.exit(f"Неправильна версія: {version!r} (очікується, напр., 1.2.0)")
token = os.environ.get("UPDATE_TOKEN", "")
with open(os.path.join(root, "prepscan", "version.py"), "w", encoding="utf-8") as f:
    f.write(f'__version__ = "{version}"\n')
with open(os.path.join(root, "prepscan", "_build_info.py"), "w", encoding="utf-8") as f:
    f.write(f"REPO = {repo!r}\nTOKEN = {token!r}\n")
print(f"version={version} repo={repo} token={'так' if token else 'ні'}")
