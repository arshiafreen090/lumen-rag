"""Check demo mode: separate private workspaces per visitor, erased after they leave.

  .venv/bin/python -m tests.demo
"""
import os
import tempfile
import time
import uuid

os.environ.update(LUMEN_DEMO="1", LUMEN_IDLE_SECONDS="5", LUMEN_QUESTIONS_PER_HOUR="2", LUMEN_MAX_SOURCES="2",
                  LUMEN_DATA_DIR=tempfile.mkdtemp(), LLM_API_KEY="test", LLM_BACKUP_API_KEY="")
os.environ.setdefault("LUMEN_MODEL_DIR", os.path.join(os.path.dirname(__file__), "..", "data", "models"))

from fastapi.testclient import TestClient  # noqa: E402

from app import db, main  # noqa: E402

main.LEAVE_GRACE = 1
client = TestClient(main.app)
failed = False


def check(name: str, ok: bool, detail="") -> None:
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        print("     ", detail)
        failed = True


def visitor():
    vid = uuid.uuid4().hex
    return {"X-Lumen-Visitor": vid}, vid


alice, alice_id = visitor()
bob, bob_id = visitor()

check("no visitor id is refused", client.get("/api/me").status_code == 400)
check("a made-up id format is refused", client.get("/api/me", headers={"X-Lumen-Visitor": "../../x"}).status_code == 400)

me = client.get("/api/me", headers=alice).json()
check("visitors are told it's a demo", me["demo"] is True and me["limits"]["sources"] == 2, me)

client.post("/api/sources/text", headers=alice, json={"title": "Alice's notes", "text": "Alice's secret plan is to visit Lisbon in May."})
chat = client.post("/api/chats", headers=alice).json()
with db.db() as conn:  # a finished conversation, without calling the AI
    conn.execute("INSERT INTO messages(chat_id, role, content, created_at) VALUES(?, 'user', 'Where is Alice going?', ?)", (chat["id"], db.now()))
client.patch("/api/me", headers=alice, json={"name": "Alice"})

check("Alice sees her own source", [s["title"] for s in client.get("/api/sources", headers=alice).json()] == ["Alice's notes"])
check("Alice sees her own chat", len(client.get("/api/chats", headers=alice).json()) == 1)
check("Bob sees no sources", client.get("/api/sources", headers=bob).json() == [])
check("Bob sees no chats", client.get("/api/chats", headers=bob).json() == [])
check("Bob can't open Alice's chat", client.get(f"/api/chats/{chat['id']}", headers=bob).status_code == 404)
check("Bob can't delete Alice's source", client.delete("/api/sources/1", headers=bob).status_code == 200
      and len(client.get("/api/sources", headers=alice).json()) == 1)
check("Bob has his own profile", client.get("/api/me", headers=bob).json()["name"] == "You")
from app import rag  # noqa: E402

bob_user = client.get("/api/me", headers=bob).json()["id"]
check("Bob's searches never reach Alice's text", rag.search(bob_user, "Lisbon secret plan") == [])

s = client.get("/api/settings", headers=bob).json()
check("settings hide key hints", s["key_hint"] == "" and s["locked"] is True, s)
check("visitors can't change the AI keys", client.put("/api/settings", headers=bob, json={"api_key": "x"}).status_code == 403)
check("visitors can't make the server fetch local addresses",
      client.post("/api/sources/url", headers=bob, json={"url": "http://127.0.0.1:8000/"}).status_code == 422)

client.post("/api/sources/text", headers=alice, json={"title": "Two", "text": "Second note text here."})
r = client.post("/api/sources/text", headers=alice, json={"title": "Three", "text": "Third note text here."})
check("source limit per visitor", r.status_code == 429, r.text)

with db.db() as conn:
    conn.execute("INSERT INTO messages(chat_id, role, content, created_at) VALUES(?, 'user', 'q2', ?)", (chat["id"], db.now()))
r = client.post(f"/api/chats/{chat['id']}/messages", headers=alice, json={"question": "One more?"})
check("question limit per visitor", r.status_code == 429 and "questions an hour" in r.text, r.text)

# Alice closes her tab: her workspace goes once the short grace period passes. Bob keeps pinging.
client.post("/api/leave", content=alice_id)
time.sleep(1.5)
client.post("/api/ping", headers=bob)
main._sweep_idle()
with db.db() as conn:
    users = {r["username"] for r in conn.execute("SELECT username FROM users")}
    leftovers = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
check("Alice's workspace is erased after she leaves", "v:" + alice_id not in users, users)
check("...including her document text", leftovers == 0, leftovers)
check("Bob, still open, is kept", "v:" + bob_id in users, users)

time.sleep(5.5)
main._sweep_idle()
with db.db() as conn:
    check("a tab that goes quiet is erased too", not conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])

since = client.get("/api/me", headers=alice).json()["created_at"]
check("a returning tab gets a fresh, empty workspace", client.get("/api/sources", headers=alice).json() == [] and since > 0)

print("\n" + ("SOME CHECKS FAILED" if failed else "all demo checks passed"))
