"""List every chat model the key can see and send each a tiny request, in parallel.

Run from the project root:  .venv/bin/python -m tests.probe_models
"""
import asyncio
import time

import httpx

from app import rag
from app.db import llm_config


async def probe(client: httpx.AsyncClient, cfg: dict, model: str) -> tuple[str, str]:
    start = time.time()
    try:
        r = await client.post(
            cfg["base_url"] + "/chat/completions",
            headers=rag._headers(cfg),
            json={"model": model, "max_tokens": 5, "messages": [{"role": "user", "content": "Say ok"}]},
        )
        note = "ok" if r.status_code < 400 else rag._explain(r.status_code, r.text)[:90]
        return model, f"{r.status_code} {time.time() - start:5.1f}s  {note}"
    except httpx.HTTPError as exc:
        return model, f"--- {time.time() - start:5.1f}s  {type(exc).__name__}"


async def main() -> None:
    cfg = llm_config()
    models = await rag.list_models(cfg)
    print("ranked:", rag.rank_models(models)[:12])
    async with httpx.AsyncClient(timeout=25) as client:
        for model, line in await asyncio.gather(*(probe(client, cfg, m) for m in models)):
            print(f"{model:42} {line}")


asyncio.run(main())
