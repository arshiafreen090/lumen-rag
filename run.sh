#!/usr/bin/env bash
# Lumen — one command to install (first run) and start the app.
set -e
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi

if [ ! -f .venv/.installed ] || [ requirements.txt -nt .venv/.installed ]; then
  echo "Installing dependencies..."
  .venv/bin/pip install -q --default-timeout 60 -r requirements.txt
  touch .venv/.installed
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env — add your free API key there (see README.md)."
fi

if [ "$1" = "--install-only" ]; then
  exit 0
fi

exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8000}"
