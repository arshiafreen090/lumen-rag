"""Embeddings, hybrid retrieval and the LLM client."""
import asyncio
import json
import math
import re
import threading
import time
from collections import Counter

import httpx
import numpy as np

from .db import DATA_DIR, EMBED_MODEL, TOP_K, db, llm_config, llm_configs

# ── Embeddings (local, free) ────────────────────────────────────────────────
_embedder = None
_embed_lock = threading.Lock()


def embedder():
    global _embedder
    with _embed_lock:
        if _embedder is None:
            from fastembed import TextEmbedding

            # Keep the model inside the project so it is downloaded only once.
            _embedder = TextEmbedding(model_name=EMBED_MODEL, cache_dir=str(DATA_DIR / "models"))
    return _embedder


def embed_passages(texts: list[str]) -> np.ndarray:
    vectors = np.array(list(embedder().embed(texts, batch_size=32)), dtype=np.float32)
    return _normalize(vectors)


def embed_query(text: str) -> np.ndarray:
    vector = np.array(list(embedder().query_embed(text))[0], dtype=np.float32)
    return _normalize(vector[None, :])[0]


def _normalize(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-9)


# ── Hybrid search: dense vectors + BM25, fused with reciprocal rank ─────────
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set(
    "a an and are as at be by for from has have how i in is it its of on or that the this to was "
    "what when where which who why will with you your do does can about".split()
)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


def _bm25(query: list[str], docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> np.ndarray:
    n = len(docs)
    scores = np.zeros(n, dtype=np.float32)
    if not query or not n:
        return scores
    avg_len = sum(len(d) for d in docs) / n or 1.0
    counts = [Counter(d) for d in docs]
    for term in set(query):
        df = sum(1 for c in counts if term in c)
        if not df:
            continue
        idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
        for i, c in enumerate(counts):
            tf = c.get(term, 0)
            if tf:
                scores[i] += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(docs[i]) / avg_len))
    return scores


def search(user_id: int, query: str, top_k: int = TOP_K) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT c.id, c.text, c.page, c.embedding, s.id AS source_id, s.title, s.origin, s.kind "
            "FROM chunks c JOIN sources s ON s.id = c.source_id "
            "WHERE c.user_id = ? AND s.enabled = 1",
            (user_id,),
        ).fetchall()
    if not rows:
        return []

    matrix = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
    dense = matrix @ embed_query(query)
    sparse = _bm25(_tokens(query), [_tokens(r["text"]) for r in rows])

    fused = np.zeros(len(rows), dtype=np.float32)
    for rank, i in enumerate(np.argsort(-dense)[:40]):
        fused[i] += 1.0 / (60 + rank)
    if sparse.max() > 0:
        for rank, i in enumerate(np.argsort(-sparse)[:40]):
            if sparse[i] > 0:
                fused[i] += 0.7 / (60 + rank)

    results = []
    per_source: Counter = Counter()
    for i in np.argsort(-fused):
        row = rows[int(i)]
        # Drop passages that match neither meaning nor keywords.
        if dense[i] < 0.30 and sparse[i] <= 0:
            continue
        # Keep some variety when several sources are relevant.
        if per_source[row["source_id"]] >= max(3, top_k - 1):
            continue
        per_source[row["source_id"]] += 1
        results.append(
            {
                "n": len(results) + 1,
                "source_id": row["source_id"],
                "title": row["title"],
                "origin": row["origin"],
                "kind": row["kind"],
                "page": row["page"],
                "text": row["text"],
                "score": round(float(dense[i]), 3),
            }
        )
        if len(results) >= top_k:
            break
    return results


# ── LLM (any OpenAI-compatible endpoint) ────────────────────────────────────
# Free tiers are uneven: at any moment some models are overloaded (503), out of
# quota (429) or silent. Lumen keeps a short memory of each model's health, skips
# the ones that are cooling down, and walks down a ranked list until one answers.
class LLMError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class AllBusy(LLMError):
    """Every model we tried failed for a temporary reason (busy, rate limit, timeout)."""


# Not chat models, or not usable through the chat endpoint on free keys.
_SKIP = re.compile(
    r"embed|image|tts|audio|live|vision|guard|whisper|robotics|computer-use|aqa|learnlm|imagen|veo|"
    r"transcribe|lyria|banana|genie|antigravity|deep-research|decision|omni|customtools|orpheus|allam|compound",
    re.I,
)
_auto_models: dict[str, list[str]] = {}
_health: dict[str, dict] = {}  # model -> {"until": epoch seconds, "fails": n}
_TEMPORARY = {0, 408, 429, 500, 502, 503, 504, 529}
_MAX_ATTEMPTS = 6
_STREAM_BUDGET = 55  # seconds to spend finding a model before giving up


def _headers(cfg: dict) -> dict:
    return {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}


def _explain(status: int, body: str) -> str:
    detail = ""
    try:
        data = json.loads(body)
        if isinstance(data, list) and data:
            data = data[0]
        err = data.get("error", data)
        detail = err.get("message", "") if isinstance(err, dict) else str(err)
    except (ValueError, AttributeError):
        detail = body[:200]
    detail = detail.strip().split("\n")[0][:240]
    if status in (401, 403):
        return f"The AI provider rejected the API key. Check it in Settings. ({detail})"
    if status == 404:
        return f"That model isn't available for your key. ({detail})"
    if status == 429:
        return f"The free tier's rate limit was reached. ({detail})"
    return f"The AI provider returned an error ({status}). {detail}"


def _retry_after(response: httpx.Response | None, body: str = "") -> float:
    if response is not None:
        try:
            return float(response.headers.get("retry-after", ""))
        except ValueError:
            pass
    match = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
    return float(match.group(1)) if match else 0.0


def _cool(model: str, status: int, wait: float = 0.0) -> None:
    """Rest a failing model for a while; repeat failures rest it longer."""
    h = _health.setdefault(model, {"until": 0.0, "fails": 0})
    h["fails"] += 1
    if status in (400, 404):
        seconds = 3600.0  # the key can't use this model at all
    else:
        base = {429: 60, 503: 25, 529: 25, 0: 45}.get(status, 30)
        seconds = max(wait, base * min(h["fails"], 4))
    h["until"] = time.time() + seconds


def _healthy(model: str) -> None:
    _health[model] = {"until": 0.0, "fails": 0}


def _resting(model: str) -> bool:
    return _health.get(model, {}).get("until", 0.0) > time.time()


async def list_models(cfg: dict | None = None) -> list[str]:
    cfg = cfg or llm_config()
    if not cfg["api_key"]:
        raise LLMError("No API key yet.")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(cfg["base_url"] + "/models", headers=_headers(cfg))
    except httpx.HTTPError as exc:
        raise LLMError(f"Couldn't reach the AI provider ({type(exc).__name__}).") from exc
    if response.status_code >= 400:
        raise LLMError(_explain(response.status_code, response.text), response.status_code)
    ids = [m.get("id", "").removeprefix("models/") for m in response.json().get("data", [])]
    ids = [m for m in ids if m and not _SKIP.search(m)]
    if "openrouter" in cfg["base_url"]:
        ids = [m for m in ids if m.endswith(":free")] or ids
    return sorted(set(ids))


def rank_models(models: list[str]) -> list[str]:
    """Order models from strongest to weakest among those free tiers usually allow."""

    def version(name: str) -> float:
        match = re.search(r"(\d+(?:\.\d+)?)", name)
        return float(match.group(1)) if match else 0.0

    ranked: list[str] = []

    def add(group) -> None:
        ranked.extend(m for m in group if m not in ranked)

    flash = [m for m in models if re.fullmatch(r"gemini-\d+(\.\d+)?-flash(-preview)?", m)]
    add(sorted(flash, key=lambda m: (version(m), "preview" not in m), reverse=True))
    add(m for m in models if m == "gemini-flash-latest")
    add(sorted((m for m in models if re.fullmatch(r"gemini-\d+(\.\d+)?-flash-lite(-preview)?", m)), key=version, reverse=True))
    add(m for m in models if m == "gemini-flash-lite-latest")
    add(sorted((m for m in models if re.fullmatch(r"gemma-\d+.*-it", m)), key=version, reverse=True))
    for pattern in (r"gpt-oss-120b", r"llama-?3\.3-70b", r"70b", r"deepseek", r"qwen", r"gpt-oss", r"llama"):
        add(m for m in models if re.search(pattern, m, re.I))
    add(m for m in models if "flash" in m)
    add(models)
    return ranked


def pick_model(models: list[str]) -> str:
    if not models:
        raise LLMError("Your API key has no chat models available.")
    return rank_models(models)[0]


def _cache_key(cfg: dict) -> str:
    return cfg["base_url"] + cfg["api_key"][-6:]


async def _ranked(cfg: dict) -> list[str]:
    key = _cache_key(cfg)
    if key not in _auto_models:
        ranked = rank_models(await list_models(cfg))
        if not ranked:
            raise LLMError("Your API key has no chat models available.")
        _auto_models[key] = ranked
    return _auto_models[key]


async def candidates(cfg: dict, light: bool = False) -> list[str]:
    """Models to try, best first, skipping any that are resting.

    A model picked in Settings goes first, but the others still back it up, so a
    busy model never leaves the user without an answer. light=True puts the small,
    quick models first, for helper calls such as rewriting a follow-up question.
    """
    ranked = list(await _ranked(cfg))
    if light:
        small = [m for m in ranked if "lite" in m]
        ranked = small + [m for m in ranked if m not in small]
    if cfg["model"]:
        ranked = [cfg["model"]] + [m for m in ranked if m != cfg["model"]]
    return ranked


def provider_name(cfg: dict) -> str:
    url = cfg["base_url"]
    for needle, name in (("groq", "Groq"), ("generativelanguage", "Gemini"), ("openrouter", "OpenRouter")):
        if needle in url:
            return name
    return "the backup provider"


async def _plan(light: bool = False) -> list[tuple[dict, str]]:
    """(provider, model) pairs to try in order: the main provider's best ready models,
    then the backup provider's. If every model everywhere is resting, the two that
    recover soonest are tried anyway rather than giving up without asking."""
    configs = llm_configs()
    if len(configs) > 1:
        per = 2 if light else 3  # leave time to reach the backup provider
    else:
        per = 3 if light else _MAX_ATTEMPTS
    ready: list[tuple[dict, str]] = []
    resting: list[tuple[dict, str]] = []
    error: LLMError | None = None
    for cfg in configs:
        try:
            models = await candidates(cfg, light=light)
        except LLMError as exc:  # e.g. a bad key: let the other provider answer
            error = error or exc
            continue
        ready += [(cfg, m) for m in models if not _resting(m)][:per]
        resting += [(cfg, m) for m in models if _resting(m)]
    if not ready:
        ready = sorted(resting, key=lambda p: _health.get(p[1], {}).get("until", 0))[:2]
    if not ready and error:
        raise error
    return ready


def _prefer(cfg: dict, model: str) -> None:
    """Remember the model that just worked so the next question starts with it."""
    _healthy(model)
    ranked = _auto_models.get(_cache_key(cfg))
    if ranked and model in ranked and ranked[0] != model and not cfg["model"]:
        ranked.remove(model)
        ranked.insert(0, model)


def current_model(cfg: dict) -> str:
    ranked = _auto_models.get(_cache_key(cfg))
    if cfg["model"]:
        return cfg["model"]
    if not ranked:
        return ""
    return next((m for m in ranked if not _resting(m)), ranked[0])


def reset_auto_model() -> None:
    _auto_models.clear()
    _health.clear()


def _first_byte_timeout(model: str) -> float:
    # Large open models (Gemma) are slower to start but often have spare capacity.
    return 25.0 if model.startswith("gemma") else 10.0


async def complete(messages: list[dict], max_tokens: int = 200, light: bool = True, budget: float = 14.0) -> str:
    """A short, non-streamed helper call. Raises AllBusy if nothing answered in time."""
    deadline = time.time() + budget
    last: LLMError | None = None
    bad_keys: set[str] = set()
    for cfg, model in await _plan(light=light):
        remaining = deadline - time.time()
        if remaining < 2:
            break
        if cfg["base_url"] in bad_keys:
            continue
        payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(min(remaining, 10), connect=8)) as client:
                response = await client.post(cfg["base_url"] + "/chat/completions", headers=_headers(cfg), json=payload)
        except httpx.HTTPError as exc:
            _cool(model, 0)
            last = AllBusy(f"The AI provider stopped responding ({type(exc).__name__}).")
            continue
        if response.status_code < 400:
            _prefer(cfg, model)
            return (response.json()["choices"][0]["message"].get("content") or "").strip()
        _cool(model, response.status_code, _retry_after(response, response.text))
        if response.status_code in (401, 403):
            bad_keys.add(cfg["base_url"])
            last = last or LLMError(_explain(response.status_code, response.text), response.status_code)
            continue
        last = AllBusy(_explain(response.status_code, response.text), response.status_code)
    raise last or AllBusy("No model answered in time.")


async def stream(messages: list[dict]):
    """Yields text deltas, or ("switch", label) when moving to a backup model.

    Walks down the ranked models of the main provider, then the backup provider,
    until one starts answering. If none does within the time budget, raises
    AllBusy so the caller can fall back to the sources.
    """
    if not llm_configs():
        raise LLMError("NO_KEY")
    plan = await _plan()
    main_url = plan[0][0]["base_url"] if plan else ""
    deadline = time.time() + _STREAM_BUDGET
    last_reason = ""
    auth_error: LLMError | None = None
    bad_keys: set[str] = set()
    tried = 0
    for cfg, model in plan:
        remaining = deadline - time.time()
        if remaining < 3:
            break
        if cfg["base_url"] in bad_keys:
            continue
        if tried:
            yield ("switch", model if cfg["base_url"] == main_url else f"{model} on {provider_name(cfg)}")
        tried += 1
        payload = {"model": model, "messages": messages, "temperature": 0.3, "stream": True}
        started = False
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=10)) as client:
                request = client.build_request(
                    "POST", cfg["base_url"] + "/chat/completions", headers=_headers(cfg), json=payload
                )
                try:
                    response = await asyncio.wait_for(
                        client.send(request, stream=True), min(_first_byte_timeout(model), remaining)
                    )
                except asyncio.TimeoutError as exc:
                    raise httpx.ReadTimeout("no response from model") from exc
                try:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "ignore")
                        _cool(model, response.status_code, _retry_after(response, body))
                        raise LLMError(_explain(response.status_code, body), response.status_code)
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            delta = json.loads(data)["choices"][0].get("delta", {}).get("content")
                        except (ValueError, KeyError, IndexError):
                            continue
                        if delta:
                            started = True
                            yield delta
                finally:
                    await response.aclose()
            if not started:  # an empty reply is as good as a failure
                _cool(model, 0)
                last_reason = "the model sent an empty reply"
                continue
            _prefer(cfg, model)
            return
        except httpx.HTTPError as exc:
            if started:
                raise LLMError(f"The connection dropped partway through ({type(exc).__name__}).") from exc
            _cool(model, 0)
            last_reason = "a model didn't respond in time"
        except LLMError as exc:
            if started:
                raise
            if exc.status in (401, 403):  # this provider's key is bad: try the other one
                bad_keys.add(cfg["base_url"])
                auth_error = auth_error or exc
                continue
            last_reason = str(exc)
    if auth_error and not last_reason:
        raise auth_error
    raise AllBusy(f"Every free model is busy or out of quota right now ({last_reason or 'no model answered'}).")


# ── When no model can answer: quote the sources directly ────────────────────
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|\n+")


def extractive_answer(question: str, passages: list[dict]) -> str:
    """Build an answer from the best-matching sentences of the retrieved passages."""
    wanted = set(_tokens(question))
    bullets = []
    for p in passages[:5]:
        sentences = []
        for raw in _SENTENCE.split(p["text"]):
            s = re.sub(r"^[#>*\-•\s\d.)]+", "", raw).strip()
            if 25 <= len(s) <= 420:
                sentences.append(s)
        if not sentences:
            continue
        scored = []
        for i, s in enumerate(sentences):
            hits = len(wanted & set(_tokens(s)))
            scored.append((hits + (0.2 if i == 0 else 0), i, s))
        best = sorted(scored, reverse=True)[:2]
        if best[0][0] < 1 and bullets:
            continue  # this passage doesn't really talk about the question
        picked = " ".join(s for _, _, s in sorted(best, key=lambda t: t[1]))
        if len(picked) > 480:
            picked = picked[:470].rsplit(" ", 1)[0] + "…"
        bullets.append(f"- {picked} [{p['n']}]")
        if len(bullets) == 4:
            break
    if not bullets:
        return ""
    return (
        "**The free AI models are busy right now**, so here are the most relevant lines "
        "from your sources, quoted as they appear:\n\n" + "\n".join(bullets)
    )


# ── Prompts ─────────────────────────────────────────────────────────────────
FOLLOWUP_MARK = "<<FOLLOWUPS>>"

STYLES = {
    "concise": "Be brief: answer in a few sentences or a short list. No preamble.",
    "balanced": "Give a clear, well-organised answer: lead with the direct answer, then the supporting detail.",
    "detailed": "Give a thorough answer with explanation, examples from the sources, and structure (headings or lists) where it helps.",
}


def system_prompt(name: str, style: str, grounded: bool) -> str:
    base = (
        f"You are Lumen, a warm, precise research assistant helping {name}. "
        "Write in plain, natural language and use Markdown when it aids reading. "
        + STYLES.get(style, STYLES["balanced"])
    )
    if grounded:
        base += (
            "\n\nAnswer using ONLY the numbered source passages in the user's message. "
            "Cite every claim with its passage number in square brackets, like [1] or [2][4], "
            "placed right after the sentence it supports. Never invent citations. "
            "If the passages don't contain the answer, say so honestly, mention what related "
            "information they do contain, and do not fall back on outside knowledge."
        )
    else:
        base += (
            "\n\nThe user has not added any sources yet (or all are switched off), so answer from "
            "general knowledge, and start with one short sentence noting that this answer is "
            "not based on their documents."
        )
    base += (
        f"\n\nAfter the answer, on a new line write {FOLLOWUP_MARK} followed by a JSON array of "
        "exactly 3 short follow-up questions (under 12 words each) the user would naturally ask "
        "next, answerable from the same sources. Write nothing after the array."
    )
    return base


def build_context(passages: list[dict]) -> str:
    blocks = []
    for p in passages:
        where = p["title"] + (f", page {p['page']}" if p["page"] else "")
        blocks.append(f"[{p['n']}] ({where})\n{p['text']}")
    return "\n\n---\n\n".join(blocks)


async def standalone_question(history: list[dict], question: str) -> str:
    """Rewrite a follow-up ('and what about the second one?') so it can be searched alone."""
    if not history:
        return question
    transcript = "\n".join(f"{m['role'].upper()}: {m['content'][:500]}" for m in history[-4:])
    try:
        rewritten = await complete(
            [
                {
                    "role": "system",
                    "content": "Rewrite the user's latest message as one standalone search query that "
                    "includes any context it needs from the conversation. Reply with the query only.",
                },
                {"role": "user", "content": f"Conversation:\n{transcript}\n\nLatest message: {question}"},
            ],
            max_tokens=400,
            budget=10,
        )
    except Exception:
        return question
    rewritten = rewritten.strip().strip('"')
    return rewritten if 3 < len(rewritten) < 400 else question


def parse_followups(raw: str) -> list[str]:
    match = re.search(r"\[.*\]", raw, re.S)
    if match:
        try:
            items = json.loads(match.group(0))
            return [str(i).strip() for i in items if str(i).strip()][:3]
        except ValueError:
            pass
    lines = [re.sub(r'^[\s\-\*\d\.\)"]+|["\s,]+$', "", line) for line in raw.splitlines()]
    return [line for line in lines if line.endswith("?")][:3]
