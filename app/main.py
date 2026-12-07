"""Lumen — chat with your documents. FastAPI app and routes."""
import asyncio
import json
import os
import re

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ingest, rag
from .db import DEFAULT_BASE_URL, ROOT, backup_llm_config, db, init_db, kv_set, llm_config, llm_configs, now

app = FastAPI(title="Lumen")
init_db()


# ── Demo mode (LUMEN_DEMO=1, for a public showcase) ─────────────────────────
# Every browser tab gets its own private, temporary workspace: its own sources,
# chats and profile, invisible to everyone else. A workspace is erased soon after
# its tab closes (or goes quiet). Visitors use the owner's AI keys but can't see or
# change them, and a per-visitor limit keeps the free quota from being drained.
DEMO = os.environ.get("LUMEN_DEMO", "").lower() not in ("", "0", "false", "no")
IDLE_SECONDS = int(os.environ.get("LUMEN_IDLE_SECONDS") or 600)
LEAVE_GRACE = 120  # after a tab closes, keep its workspace this long in case it was a reload
QUESTIONS_PER_HOUR = int(os.environ.get("LUMEN_QUESTIONS_PER_HOUR") or 30)
DEMO_MAX_SOURCES = int(os.environ.get("LUMEN_MAX_SOURCES") or 8)
DEMO_MAX_UPLOAD = 10 * 1024 * 1024
_VISITOR_ID = re.compile(r"[0-9a-f]{32}")


def _sweep_idle() -> int:
    """Erase visitor workspaces nobody has touched for a while (sources, chunks, chats cascade)."""
    with db() as conn:
        return conn.execute(
            "DELETE FROM users WHERE username LIKE 'v:%' AND last_seen < ?", (now() - IDLE_SECONDS,)
        ).rowcount


@app.on_event("startup")
async def _start_sweeper():
    if not DEMO:
        return

    async def loop():
        while True:
            try:
                _sweep_idle()
            except Exception:  # never let cleanup take the app down
                pass
            await asyncio.sleep(30)

    app.state.sweeper = asyncio.create_task(loop())

COLORS = {"amber", "coral", "rose", "violet", "indigo", "sky", "teal", "moss"}
MAX_UPLOAD = 40 * 1024 * 1024


# ── Profile (one local profile, no sign-in) ─────────────────────────────────
def _public(user) -> dict:
    return {k: user[k] for k in ("id", "name", "color", "style", "created_at")}


def current_user(request: Request):
    """On your own computer there is a single profile and no sign-in.
    In demo mode each browser tab sends a random visitor id and gets its own workspace."""
    if DEMO:
        visitor = request.headers.get("x-lumen-visitor", "")
        if not _VISITOR_ID.fullmatch(visitor):
            raise HTTPException(400, "Lumen couldn't tell this tab apart. Reload the page.")
        username = "v:" + visitor
    else:
        username = "local"
    with db() as conn:
        if DEMO:
            user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        else:
            user = conn.execute("SELECT * FROM users ORDER BY id LIMIT 1").fetchone()
        if not user:
            conn.execute(
                "INSERT INTO users(username, name, pw_hash, salt, color, created_at, last_seen) "
                "VALUES(?, 'You', x'', x'', 'amber', ?, ?)",
                (username, now(), now()),
            )
            user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        elif DEMO:
            conn.execute("UPDATE users SET last_seen = ? WHERE id = ?", (now(), user["id"]))
    return user


@app.post("/api/ping")
def ping(user=Depends(current_user)):
    """Heartbeat from an open tab, so its workspace isn't erased while in use."""
    return {"since": user["created_at"]}


@app.post("/api/leave")
async def leave(request: Request):
    """Sent as the tab closes. Erase the workspace shortly unless the tab comes straight back (a reload)."""
    if DEMO:
        visitor = (await request.body()).decode("ascii", "ignore").strip()
        if _VISITOR_ID.fullmatch(visitor):
            with db() as conn:
                conn.execute(
                    "UPDATE users SET last_seen = ? WHERE username = ?",
                    (now() - IDLE_SECONDS + LEAVE_GRACE, "v:" + visitor),
                )
    return {"ok": True}


def _demo_room_for_source(user) -> None:
    if not DEMO:
        return
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM sources WHERE user_id = ?", (user["id"],)).fetchone()[0]
    if count >= DEMO_MAX_SOURCES:
        raise HTTPException(429, f"This demo holds up to {DEMO_MAX_SOURCES} sources at a time. Remove one to add another.")


def _demo_safe_url(url: str) -> None:
    """On a public server, don't let visitors make it fetch private or local addresses."""
    if not DEMO:
        return
    import ipaddress
    import socket
    from urllib.parse import urlparse

    host = urlparse(url if "://" in url else "https://" + url).hostname or ""
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        return  # let the normal fetch report that the site can't be reached
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global:
            raise HTTPException(422, "That address isn't a public web page.")


@app.get("/api/me")
def me(user=Depends(current_user)):
    with db() as conn:
        stats = conn.execute(
            "SELECT (SELECT COUNT(*) FROM sources WHERE user_id = :u) AS sources, "
            "(SELECT COUNT(DISTINCT c.id) FROM chats c JOIN messages m ON m.chat_id = c.id "
            " WHERE c.user_id = :u) AS chats, "
            "(SELECT COUNT(*) FROM messages m JOIN chats c ON c.id = m.chat_id "
            " WHERE c.user_id = :u AND m.role = 'user') AS questions",
            {"u": user["id"]},
        ).fetchone()
    return {**_public(user), "stats": dict(stats), "demo": DEMO,
            "limits": {"questions_per_hour": QUESTIONS_PER_HOUR, "sources": DEMO_MAX_SOURCES} if DEMO else None}


class ProfileUpdate(BaseModel):
    name: str | None = None
    color: str | None = None
    style: str | None = None


@app.patch("/api/me")
def update_me(body: ProfileUpdate, user=Depends(current_user)):
    name = (body.name or "").strip()[:40] or user["name"]
    color = body.color if body.color in COLORS else user["color"]
    style = body.style if body.style in rag.STYLES else user["style"]
    with db() as conn:
        conn.execute("UPDATE users SET name = ?, color = ?, style = ? WHERE id = ?", (name, color, style, user["id"]))
        return _public(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())


# ── Sources ─────────────────────────────────────────────────────────────────
def _source_row(row) -> dict:
    return {k: row[k] for k in ("id", "kind", "title", "origin", "chars", "n_chunks", "enabled", "created_at")}


def _store(user_id: int, doc: dict, origin: str = "") -> dict:
    chunks = ingest.split(doc["sections"], doc.get("markdown", False))
    if not chunks:
        raise ingest.IngestError(f"“{doc['title']}” didn't contain any readable text.")
    vectors = rag.embed_passages([c["text"] for c in chunks])
    chars = sum(len(c["text"]) for c in chunks)
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO sources(user_id, kind, title, origin, chars, n_chunks, created_at) VALUES(?,?,?,?,?,?,?)",
            (user_id, doc["kind"], doc["title"][:200], doc.get("origin") or origin, chars, len(chunks), now()),
        )
        source_id = cursor.lastrowid
        conn.executemany(
            "INSERT INTO chunks(source_id, user_id, idx, page, text, embedding) VALUES(?,?,?,?,?,?)",
            [
                (source_id, user_id, i, c["page"], c["text"], vectors[i].tobytes())
                for i, c in enumerate(chunks)
            ],
        )
        return _source_row(conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone())


@app.get("/api/sources")
def list_sources(user=Depends(current_user)):
    with db() as conn:
        rows = conn.execute("SELECT * FROM sources WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)).fetchall()
    return [_source_row(r) for r in rows]


@app.post("/api/sources/file")
def add_file(file: UploadFile = File(...), user=Depends(current_user)):
    _demo_room_for_source(user)
    limit = DEMO_MAX_UPLOAD if DEMO else MAX_UPLOAD
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"That file is larger than {limit // 1024 // 1024} MB. Try splitting it into smaller parts.")
    try:
        return _store(user["id"], ingest.from_file(file.filename or "file.txt", data))
    except ingest.IngestError as exc:
        raise HTTPException(422, str(exc)) from exc


class UrlBody(BaseModel):
    url: str


@app.post("/api/sources/url")
def add_url(body: UrlBody, user=Depends(current_user)):
    _demo_room_for_source(user)
    _demo_safe_url(body.url.strip())
    try:
        return _store(user["id"], ingest.from_url(body.url))
    except ingest.IngestError as exc:
        raise HTTPException(422, str(exc)) from exc


class TextBody(BaseModel):
    title: str = ""
    text: str


@app.post("/api/sources/text")
def add_text(body: TextBody, user=Depends(current_user)):
    _demo_room_for_source(user)
    try:
        return _store(user["id"], ingest.from_text(body.title, body.text))
    except ingest.IngestError as exc:
        raise HTTPException(422, str(exc)) from exc


class SourceUpdate(BaseModel):
    enabled: bool


@app.patch("/api/sources/{source_id}")
def toggle_source(source_id: int, body: SourceUpdate, user=Depends(current_user)):
    with db() as conn:
        conn.execute(
            "UPDATE sources SET enabled = ? WHERE id = ? AND user_id = ?", (int(body.enabled), source_id, user["id"])
        )
    return {"ok": True}


@app.delete("/api/sources/{source_id}")
def delete_source(source_id: int, user=Depends(current_user)):
    with db() as conn:
        conn.execute("DELETE FROM sources WHERE id = ? AND user_id = ?", (source_id, user["id"]))
    return {"ok": True}


# ── Chats ───────────────────────────────────────────────────────────────────
def _message_row(row) -> dict:
    return {
        "id": row["id"],
        "role": row["role"],
        "content": row["content"],
        "sources": json.loads(row["sources"]),
        "followups": json.loads(row["followups"]),
        "mode": row["mode"],
        "created_at": row["created_at"],
    }


def _own_chat(conn, chat_id: int, user_id: int):
    chat = conn.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (chat_id, user_id)).fetchone()
    if not chat:
        raise HTTPException(404, "That conversation no longer exists.")
    return chat


@app.get("/api/chats")
def list_chats(user=Depends(current_user)):
    with db() as conn:
        rows = conn.execute(
            "SELECT id, title, updated_at FROM chats c WHERE user_id = ? "
            "AND EXISTS (SELECT 1 FROM messages m WHERE m.chat_id = c.id) ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/chats")
def create_chat(user=Depends(current_user)):
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO chats(user_id, title, created_at, updated_at) VALUES(?,?,?,?)",
            (user["id"], "New conversation", now(), now()),
        )
        return {"id": cursor.lastrowid, "title": "New conversation", "updated_at": now()}


@app.get("/api/chats/{chat_id}")
def get_chat(chat_id: int, user=Depends(current_user)):
    with db() as conn:
        chat = _own_chat(conn, chat_id, user["id"])
        rows = conn.execute("SELECT * FROM messages WHERE chat_id = ? ORDER BY id", (chat_id,)).fetchall()
    return {"id": chat["id"], "title": chat["title"], "messages": [_message_row(r) for r in rows]}


class ChatUpdate(BaseModel):
    title: str


@app.patch("/api/chats/{chat_id}")
def rename_chat(chat_id: int, body: ChatUpdate, user=Depends(current_user)):
    title = body.title.strip()[:80]
    if not title:
        raise HTTPException(400, "A conversation needs a name.")
    with db() as conn:
        _own_chat(conn, chat_id, user["id"])
        conn.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat_id))
    return {"ok": True}


@app.delete("/api/chats/{chat_id}")
def delete_chat(chat_id: int, user=Depends(current_user)):
    with db() as conn:
        conn.execute("DELETE FROM chats WHERE id = ? AND user_id = ?", (chat_id, user["id"]))
    return {"ok": True}


class Ask(BaseModel):
    question: str


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _title_from(question: str) -> str:
    title = re.sub(r"\s+", " ", question).strip()
    return title if len(title) <= 52 else title[:50].rsplit(" ", 1)[0] + "…"


@app.post("/api/chats/{chat_id}/messages")
async def ask(chat_id: int, body: Ask, user=Depends(current_user)):
    question = body.question.strip()
    if not question:
        raise HTTPException(400, "Type a question first.")
    with db() as conn:
        chat = _own_chat(conn, chat_id, user["id"])
        if DEMO:
            asked = conn.execute(
                "SELECT COUNT(*) FROM messages m JOIN chats c ON c.id = m.chat_id "
                "WHERE c.user_id = ? AND m.role = 'user' AND m.created_at > ?",
                (user["id"], now() - 3600),
            ).fetchone()[0]
            if asked >= QUESTIONS_PER_HOUR:
                raise HTTPException(429, f"This demo allows {QUESTIONS_PER_HOUR} questions an hour per visitor, "
                                         "to share the free AI quota fairly. Please try again a little later.")
        history = [
            {"role": r["role"], "content": r["content"]}
            for r in conn.execute("SELECT role, content FROM messages WHERE chat_id = ? ORDER BY id", (chat_id,))
        ]
    user_id, name, style = user["id"], user["name"], user["style"]

    async def generate():
        from starlette.concurrency import run_in_threadpool

        try:
            if not llm_configs():
                raise rag.LLMError("NO_KEY")

            yield _sse({"type": "status", "text": "Understanding your question…"})
            query = await rag.standalone_question(history, question)

            yield _sse({"type": "status", "text": "Searching your sources…"})
            passages = await run_in_threadpool(rag.search, user_id, query)
            cards = [
                {**{k: p[k] for k in ("n", "source_id", "title", "origin", "kind", "page", "score")},
                 "snippet": p["text"][:420]}
                for p in passages
            ]
            yield _sse({"type": "sources", "sources": cards})
            yield _sse({"type": "status", "text": "Writing the answer…" if passages else "Thinking…"})

            messages = [{"role": "system", "content": rag.system_prompt(name, style, bool(passages))}]
            messages += [{"role": m["role"], "content": m["content"]} for m in history[-6:]]
            if passages:
                messages.append(
                    {"role": "user", "content": f"Source passages:\n\n{rag.build_context(passages)}\n\n---\n\nQuestion: {question}"}
                )
            else:
                messages.append({"role": "user", "content": question})

            full, sent, mode = "", 0, "ai"
            mark = rag.FOLLOWUP_MARK
            try:
                async for delta in rag.stream(messages):
                    if isinstance(delta, tuple):  # ("switch", model): a backup model is being tried
                        yield _sse({"type": "status", "text": f"That model is busy, so trying {delta[1]}…"})
                        continue
                    full += delta
                    cut = full.find(mark)
                    # Hold back the tail so a half-arrived marker never reaches the reader.
                    safe = cut if cut >= 0 else len(full)
                    if cut < 0:
                        for k in range(min(len(mark) - 1, len(full) - sent), 0, -1):
                            if mark.startswith(full[-k:]):
                                safe = len(full) - k
                                break
                    if safe > sent:
                        yield _sse({"type": "delta", "text": full[sent:safe]})
                        sent = safe
            except rag.LLMError as exc:
                if str(exc) == "NO_KEY" or exc.status in (401, 403):
                    raise
                visible = full[: full.find(mark)] if mark in full else full
                if visible.strip():
                    # The model stopped partway: keep what arrived and say so.
                    note = "\n\n_The AI model stopped responding here, so this answer may be incomplete._"
                    yield _sse({"type": "delta", "text": visible[sent:] + note})
                    full, mode = visible + note, "partial"
                elif passages and (fallback := rag.extractive_answer(question, passages)):
                    # No model could answer at all: quote the best lines from the sources instead.
                    yield _sse({"type": "status", "text": "The AI is busy, so answering straight from your sources…"})
                    yield _sse({"type": "delta", "text": fallback})
                    full, mode = fallback, "sources"
                else:
                    raise rag.LLMError(
                        f"{exc} Try again in a minute. Tip: with a document added, Lumen can still answer "
                        "from it while the AI is busy."
                    ) from exc
                sent = len(full)

            cut = full.find(mark)
            answer = (full[:cut] if cut >= 0 else full).strip()
            if cut < 0 and len(full) > sent:
                yield _sse({"type": "delta", "text": full[sent:]})
            followups = rag.parse_followups(full[cut + len(mark):]) if cut >= 0 else []
            if not answer:
                raise rag.LLMError("The model returned an empty answer. Try asking again.")

            # Only keep the sources the answer actually cited (all of them if it cited none).
            cited = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
            kept = [c for c in cards if c["n"] in cited] or cards

            with db() as conn:
                conn.execute(
                    "INSERT INTO messages(chat_id, role, content, created_at) VALUES(?,?,?,?)",
                    (chat_id, "user", question, now()),
                )
                cursor = conn.execute(
                    "INSERT INTO messages(chat_id, role, content, sources, followups, mode, created_at) VALUES(?,?,?,?,?,?,?)",
                    (chat_id, "assistant", answer, json.dumps(kept), json.dumps(followups), mode, now()),
                )
                title = chat["title"]
                if not history:
                    title = _title_from(question)
                conn.execute("UPDATE chats SET title = ?, updated_at = ? WHERE id = ?", (title, now(), chat_id))
            yield _sse({"type": "followups", "items": followups})
            yield _sse({"type": "done", "message_id": cursor.lastrowid, "title": title, "sources": kept, "mode": mode})
        except rag.LLMError as exc:
            if str(exc) == "NO_KEY":
                yield _sse({"type": "error", "code": "no_key",
                            "message": "Lumen needs a free AI key before it can answer. It takes about a minute to set up."})
            else:
                yield _sse({"type": "error", "message": str(exc)})
        except Exception as exc:  # keep the stream well-formed whatever happens
            yield _sse({"type": "error", "message": f"Something went wrong on Lumen's side: {exc}"})

    return StreamingResponse(
        generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


# ── Settings (AI provider) ──────────────────────────────────────────────────
PROVIDERS = {
    "gemini": {"label": "Google Gemini", "base_url": DEFAULT_BASE_URL, "key_url": "https://aistudio.google.com/apikey"},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "key_url": "https://console.groq.com/keys"},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "key_url": "https://openrouter.ai/keys"},
}


def _provider_of(base_url: str) -> str:
    for key, provider in PROVIDERS.items():
        if provider["base_url"].rstrip("/") == base_url.rstrip("/"):
            return key
    return "custom"


@app.get("/api/settings")
async def get_settings(user=Depends(current_user)):
    cfg = llm_config()
    out = {
        "providers": PROVIDERS,
        "provider": _provider_of(cfg["base_url"]),
        "base_url": cfg["base_url"],
        "has_key": bool(cfg["api_key"]),
        "key_hint": ("•••• " + cfg["api_key"][-4:]) if cfg["api_key"] else "",
        "model": cfg["model"],
        "active_model": "",
        "models": [],
        "error": "",
    }
    if cfg["api_key"]:
        try:
            out["models"] = await rag.list_models(cfg)
            out["active_model"] = rag.current_model(cfg) or rag.pick_model(out["models"])
        except rag.LLMError as exc:
            out["error"] = str(exc)
    backup = backup_llm_config()
    out["backup"] = {
        "label": rag.provider_name(backup),
        "key_url": PROVIDERS["groq"]["key_url"],
        "has_key": bool(backup["api_key"]),
        "key_hint": ("•••• " + backup["api_key"][-4:]) if backup["api_key"] else "",
        "models": [],
        "error": "",
    }
    if backup["api_key"]:
        try:
            out["backup"]["models"] = rag.rank_models(await rag.list_models(backup))[:3]
        except rag.LLMError as exc:
            out["backup"]["error"] = str(exc)
    if DEMO:  # visitors use the owner's keys; don't hint at them
        out["key_hint"] = out["backup"]["key_hint"] = ""
        out["locked"] = True
    return out


class SettingsBody(BaseModel):
    provider: str | None = None
    api_key: str | None = None
    model: str | None = None
    backup_api_key: str | None = None


@app.put("/api/settings")
async def put_settings(body: SettingsBody, user=Depends(current_user)):
    if DEMO:
        raise HTTPException(403, "This is a demo, so the AI settings are fixed.")
    if body.provider in PROVIDERS:
        if _provider_of(llm_config()["base_url"]) != body.provider:
            kv_set("llm_model", "")
        kv_set("llm_base_url", PROVIDERS[body.provider]["base_url"])
    if body.api_key is not None and body.api_key.strip():
        kv_set("llm_api_key", body.api_key.strip())
    if body.model is not None:
        kv_set("llm_model", body.model.strip())
    if body.backup_api_key is not None and body.backup_api_key.strip():
        kv_set("llm_backup_api_key", body.backup_api_key.strip())
    rag.reset_auto_model()
    return await get_settings(user)


# ── Frontend ────────────────────────────────────────────────────────────────
STATIC = ROOT / "static"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def revalidate_static(request, call_next):
    # Make browsers check for a newer CSS/JS file each load, so updates show at once.
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


app.mount("/static", StaticFiles(directory=STATIC), name="static")
