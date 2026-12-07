"""Check the configured AI provider: which models Lumen would try and how each responds.

Run from the project root:  .venv/bin/python -m tests.check_llm
"""
import asyncio
import time

import httpx

from app import rag
from app.db import llm_config


async def main() -> None:
    cfg = llm_config()
    models = await rag.candidates(cfg)
    print("candidates:", models)
    for model in models:
        start = time.time()
        payload = {
            "model": model,
            "stream": True,
            "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
        }
        first, text, status = None, "", 0
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(40, connect=10)) as client:
                async with client.stream(
                    "POST", cfg["base_url"] + "/chat/completions", headers=rag._headers(cfg), json=payload
                ) as response:
                    status = response.status_code
                    async for line in response.aiter_lines():
                        if first is None:
                            first = time.time() - start
                        text += line[:160] + " "
                        if len(text) > 400:
                            break
        except httpx.HTTPError as exc:
            text = f"{type(exc).__name__}"
        print(f"{model}: HTTP {status}, first byte {first and round(first, 1)}s, total {round(time.time() - start, 1)}s")
        print("   ", text[:300].replace(cfg["api_key"], "***"))


asyncio.run(main())
