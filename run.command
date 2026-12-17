#!/bin/bash
# Запуск програми «Препарати» (macOS). Перший запуск встановлює залежності.
set -e
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  osascript -e 'display alert "Потрібен Python 3" message "Встановіть Python 3 з python.org і запустіть ще раз."'
  exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "Перший запуск: створюю середовище Python…"
  python3 -m venv .venv
fi
if [ ! -f .venv/.installed ] || [ requirements.txt -nt .venv/.installed ]; then
  echo "Встановлюю залежності (1–3 хв, лише перший раз)…"
  .venv/bin/python -m pip install --upgrade pip -q
  .venv/bin/python -m pip install -r requirements.txt -q
  touch .venv/.installed
fi
exec .venv/bin/python main.py
