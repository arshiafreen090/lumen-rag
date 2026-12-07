#!/usr/bin/env bash
# Run Lumen against the stand-in model (no API key needed) to test the chat flow.
cd "$(dirname "$0")/.."
.venv/bin/python -m uvicorn tests.mock_llm:app --port 8011 >/dev/null 2>&1 &
MOCK=$!
trap 'kill $MOCK 2>/dev/null' EXIT
LLM_BASE_URL=http://127.0.0.1:8011 LLM_API_KEY=test PORT="${PORT:-8000}" \
  .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8000}"
