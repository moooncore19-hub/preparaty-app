#!/bin/bash
# Випуск нової версії: GitHub сам збере DMG, а програми користувачів запропонують оновлення.
set -e
cd "$(dirname "$0")"

if ! command -v git >/dev/null 2>&1; then
  echo "Потрібен git: виконайте  xcode-select --install"; exit 1
fi

# --- перше налаштування
if [ ! -d .git ]; then
  echo "Перше налаштування. Створіть ПОРОЖНІЙ репозиторій на github.com (без README)."
  read -r -p "Адреса репозиторію (напр. https://github.com/імʼя/preparaty.git): " URL
  [ -n "$URL" ] || { echo "Адресу не вказано."; exit 1; }
  git init -q
  git branch -M main
  git remote add origin "$URL"
fi
if [ -z "$(git config user.name)" ]; then
  read -r -p "Ваше імʼя для git: " N; git config user.name "$N"
  read -r -p "Ваш email для git: " E; git config user.email "$E"
fi

CUR=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' prepscan/version.py)
LAST=$(git tag -l 'v*' --sort=-v:refname | head -1)
echo ""
echo "Версія в коді: $CUR   Останній реліз: ${LAST:-немає}"
read -r -p "Нова версія [$CUR]: " V
V=${V:-$CUR}
if ! [[ "$V" =~ ^[0-9]+(\.[0-9]+){1,3}$ ]]; then echo "Формат версії: 1.2.0"; exit 1; fi
if git rev-parse -q --verify "refs/tags/v$V" >/dev/null; then echo "Версія v$V вже існує — вкажіть більшу."; exit 1; fi
read -r -p "Що нового (коротко): " NOTES
NOTES=${NOTES:-"Оновлення"}

sed -i '' "s/^__version__ = \".*\"/__version__ = \"$V\"/" prepscan/version.py
git add -A
git commit -q -m "Версія $V: $NOTES" || true
git tag -a "v$V" -m "$NOTES"
echo "Надсилаю на GitHub…"
git push -u origin main
git push origin "v$V"

R=$(git remote get-url origin | sed -E 's#(git@github.com:|https://github.com/)##; s#\.git$##')
echo ""
echo "Готово. GitHub збирає DMG (~10–15 хв): https://github.com/$R/actions"
echo "Після збірки реліз з’явиться тут:  https://github.com/$R/releases"
