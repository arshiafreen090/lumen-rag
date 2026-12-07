"""A stand-in OpenAI-compatible model for testing the chat flow without an API key.

  .venv/bin/uvicorn tests.mock_llm:app --port 8011
  LLM_BASE_URL=http://127.0.0.1:8011 LLM_API_KEY=test ./run.sh

It also plays a backup provider at /groq (key "groq-test"):
  LLM_BACKUP_BASE_URL=http://127.0.0.1:8011/groq LLM_BACKUP_API_KEY=groq-test

POST /mode with {"mode": ...} to simulate trouble:
  ok      every model answers
  first   the best model is overloaded (503); the others answer
  main    every main-provider model is busy; the backup answers
  busy    every model on both providers is overloaded or rate-limited
  cut     the answer stops halfway (connection drops)
"""
import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
STATE = {"mode": "ok", "calls": []}
BEST = "gemini-9.9-flash"
BACKUP_KEY = "groq-test"


@app.post("/mode")
async def set_mode(request: Request):
    STATE["mode"] = (await request.json())["mode"]
    STATE["calls"] = []
    return STATE


@app.get("/calls")
def calls():
    return STATE["calls"]


@app.get("/models")
def models():
    ids = [BEST, "gemini-9.8-flash", "gemini-9.9-flash-lite", "gemma-9-27b-it", "text-embedding-1", "lyria-9"]
    return {"data": [{"id": "models/" + m} for m in ids]}


def _key_ok(request: Request) -> bool:
    return request.headers.get("authorization") == f"Bearer {BACKUP_KEY}"


@app.get("/groq/models")
def groq_models(request: Request):
    if not _key_ok(request):
        return JSONResponse({"error": {"message": "Invalid API Key"}}, 401)
    ids = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "canopylabs/orpheus-v1-english", "whisper-large-v3"]
    return {"data": [{"id": m} for m in ids]}


def _busy(model: str, backup: bool):
    mode = STATE["mode"]
    if mode == "busy" or (mode == "main" and not backup):
        status = 429 if "lite" in model else 503
        return JSONResponse({"error": {"code": status, "message": "This model is currently experiencing high demand."}}, status)
    if mode == "first" and model == BEST:
        return JSONResponse({"error": {"code": 503, "message": "This model is currently experiencing high demand."}}, 503)
    return None


async def _chat(request: Request, backup: bool):
    body = await request.json()
    model = body["model"]
    STATE["calls"].append(model)
    if backup and not _key_ok(request):
        return JSONResponse({"error": {"message": "Invalid API Key"}}, 401)
    if (refusal := _busy(model, backup)) is not None:
        return refusal
    last = body["messages"][-1]["content"]
    if not body.get("stream"):
        return {"choices": [{"message": {"content": last.rsplit("Latest message:", 1)[-1].strip() + " (leave policy)"}}]}
    grounded = "Source passages:" in last
    answer = (
        f"**Short answer:** you get 24 days of paid leave each year [1]. (written by {model})\n\n"
        "- Up to `8` unused days carry over [1]\n- Remote work is a separate policy [1]\n"
        if grounded
        else "This answer isn't based on your documents. Leave varies by employer.\n"
    )
    text = answer + '\n<<FOLLOWUPS>> ["Can unused leave carry over?", "What is the remote work policy?", "Who approves leave?"]'

    async def gen():
        for i in range(0, len(text), 7):  # small pieces, so the marker arrives split
            if STATE["mode"] == "cut" and i > len(text) // 3:
                raise RuntimeError("simulated dropped connection")
            yield f"data: {json.dumps({'choices': [{'delta': {'content': text[i:i + 7]}}]})}\n\n"
            await asyncio.sleep(0.01)
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/chat/completions")
async def chat(request: Request):
    return await _chat(request, backup=False)


@app.post("/groq/chat/completions")
async def groq_chat(request: Request):
    return await _chat(request, backup=True)
