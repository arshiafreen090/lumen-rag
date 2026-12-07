"""Check what the user sees when models are busy, using the stand-in model.

Run from the project root (starts the stand-in model itself):
  .venv/bin/python -m tests.fallback
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

MOCK = "http://127.0.0.1:8011"
os.environ.update(LLM_BASE_URL=MOCK, LLM_API_KEY="test", LLM_MODEL="",
                  LLM_BACKUP_BASE_URL=MOCK + "/groq", LLM_BACKUP_API_KEY="")

from app import db as dbmod  # noqa: E402

dbmod.DB_PATH = Path(tempfile.mkdtemp()) / "test.db"
dbmod.init_db()
dbmod.kv_set("llm_base_url", MOCK)
dbmod.kv_set("llm_api_key", "test")
dbmod.kv_set("llm_model", "")

from fastapi.testclient import TestClient  # noqa: E402

from app import main, rag  # noqa: E402

mock = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "tests.mock_llm:app", "--port", "8011", "--log-level", "warning"]
)
try:
    for _ in range(50):
        try:
            httpx.get(MOCK + "/models", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.2)

    client = TestClient(main.app)
    client.post("/api/sources/text", json={"title": "Team handbook", "text": (
        "# Team handbook\n\n## Leave\n\nEvery employee gets 24 days of paid leave per year. "
        "Up to 8 unused days carry over to the next year.\n\n## Remote work\n\nStaff may work "
        "remotely three days per week with manager approval. Core hours are 10:00 to 15:00.")})

    def ask(question: str, mode: str, reset: bool = True) -> dict:
        httpx.post(MOCK + "/mode", json={"mode": mode})
        if reset:
            rag.reset_auto_model()
        chat = client.post("/api/chats").json()
        events, text = [], ""
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"question": question}) as r:
            for line in r.iter_lines():
                if line.startswith("data:"):
                    ev = json.loads(line[5:])
                    events.append(ev)
                    text += ev.get("text", "") if ev["type"] == "delta" else ""
        done = next((e for e in events if e["type"] == "done"), None)
        error = next((e["message"] for e in events if e["type"] == "error"), None)
        statuses = [e["text"] for e in events if e["type"] == "status"]
        calls = httpx.get(MOCK + "/calls").json()
        return {"text": text, "mode": done and done["mode"], "error": error, "statuses": statuses, "calls": calls}

    def check(name: str, ok: bool, detail) -> None:
        print(("PASS " if ok else "FAIL ") + name)
        if not ok:
            print("     ", detail)
            check.failed = True

    check.failed = False

    r = ask("How many leave days do I get?", "ok")
    check("healthy model answers normally", r["mode"] == "ai" and "24 days" in r["text"], r)

    r = ask("How many leave days do I get?", "first")
    check("busy best model -> backup answers", r["mode"] == "ai" and "gemini-9.8-flash" in r["text"], r)
    check("user is told a backup is being tried", any("trying" in s for s in r["statuses"]), r["statuses"])

    r = ask("How many leave days do I get?", "first", reset=False)
    check("busy model is skipped next time (resting)", "gemini-9.9-flash" not in r["calls"], r["calls"])

    t = time.time()
    r = ask("How many leave days do I get, and do they carry over?", "busy")
    check("all busy -> answer quoted from sources", r["mode"] == "sources" and "24 days" in r["text"]
          and "[1]" in r["text"], r)
    check("all busy answer arrives quickly", time.time() - t < 20, round(time.time() - t, 1))

    r = ask("How many leave days do I get?", "cut")
    check("dropped mid-answer -> partial answer kept", r["mode"] == "partial" and "incomplete" in r["text"], r)

    # ── With a backup provider (the stand-in's /groq) ──
    dbmod.kv_set("llm_backup_api_key", "groq-test")
    s = client.get("/api/settings").json()["backup"]
    check("settings show the backup and its best model", s["has_key"] and s["models"][:1] == ["openai/gpt-oss-120b"]
          and not any("orpheus" in m or "whisper" in m for m in s["models"]), s)

    r = ask("How many leave days do I get?", "main")
    check("main provider busy -> backup provider answers", r["mode"] == "ai" and "gpt-oss-120b" in r["text"], r)
    check("user is told it moved to Groq", any("on Groq" in s for s in r["statuses"]), r["statuses"])

    t = time.time()
    r = ask("How many leave days do I get?", "busy")
    check("both providers busy -> answer quoted from sources", r["mode"] == "sources", r)
    check("...still quickly", time.time() - t < 25, round(time.time() - t, 1))

    dbmod.kv_set("llm_backup_api_key", "wrong-key")
    r = ask("How many leave days do I get?", "main")
    check("bad backup key + main busy -> sources, not a key error", r["mode"] == "sources" and not r["error"], r)
    r = ask("How many leave days do I get?", "ok")
    check("bad backup key doesn't affect normal answers", r["mode"] == "ai" and "gemini" in r["text"], r)
    dbmod.kv_set("llm_backup_api_key", "groq-test")

    client.delete("/api/sources/1")
    r = ask("How many leave days do I get?", "busy")
    check("all busy and no sources -> clear error", r["error"] and "Try again" in r["error"], r)

    print("\n" + ("SOME CHECKS FAILED" if check.failed else "all fallback checks passed"))
finally:
    mock.terminate()
