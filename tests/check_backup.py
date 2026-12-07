"""Check that the backup provider's key works and list its chat models.

  .venv/bin/python -m tests.check_backup
"""
import asyncio

from app import db, rag


async def main() -> None:
    cfg = db.backup_llm_config()
    if not cfg["api_key"]:
        print("No backup key set (LLM_BACKUP_API_KEY in .env, or Settings).")
        return
    print(f"key length {len(cfg['api_key'])}, ends …{cfg['api_key'][-4:]}, provider {cfg['base_url']}")
    try:
        models = await rag.list_models(cfg)
    except rag.LLMError as exc:
        print("FAILED:", exc)
        return
    ranked = rag.rank_models(models)
    print("chat models, best first:", ranked)
    import httpx

    payload = {"model": ranked[0], "messages": [{"role": "user", "content": "Reply with just: backup works"}], "max_tokens": 300}
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(cfg["base_url"] + "/chat/completions", headers=rag._headers(cfg), json=payload)
    if r.status_code >= 400:
        print("chat FAILED:", rag._explain(r.status_code, r.text))
    else:
        print(f"{ranked[0]} replied:", (r.json()["choices"][0]["message"].get("content") or "").strip()[:80])


asyncio.run(main())
