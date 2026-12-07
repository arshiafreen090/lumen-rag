#!/usr/bin/env bash
# Stop any running Lumen (and the stand-in model), then start Lumen again in the background.
cd "$(dirname "$0")/.."
pkill -f "uvicorn app.main" 2>/dev/null
pkill -f "tests.mock_llm" 2>/dev/null
sleep 1
nohup ./run.sh >/tmp/lumen.log 2>&1 &
for _ in $(seq 30); do
  curl -s -o /dev/null localhost:8000/ && break
  sleep 0.5
done
curl -s localhost:8000/api/settings | .venv/bin/python -c '
import json, sys
d = json.load(sys.stdin)
b = d.get("backup", {})
print("main:", d["provider"], d["active_model"], d["error"] or "ok")
print("backup:", b.get("label"), "key saved" if b.get("has_key") else "no key", b.get("models"), b.get("error") or "ok")
'
