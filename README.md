# Lumen — ask your documents

A retrieval-augmented chat app. Add PDFs, Word files, text/Markdown, CSV, web pages or pasted
notes, then ask questions. Answers stream in with numbered citations back to the exact passages,
followed by suggested follow-up questions.

## Run it (Ubuntu / WSL)

```bash
cd ~/ProjectWsl/lumen-rag
./run.sh
```

Then open http://localhost:8000. The first run installs dependencies into `.venv`.

## Connect a free model

Click the model pill in the top bar (or Profile → AI settings),
pick a provider and paste a free API key:

| Provider | Why | Key |
|---|---|---|
| Google Gemini (default) | most capable free tier | https://aistudio.google.com/apikey |
| Groq | fastest replies | https://console.groq.com/keys |
| OpenRouter | many `:free` models | https://openrouter.ai/keys |

With the model set to **Automatic**, Lumen asks the provider which models your key can use and
picks the newest full-size Flash model (Gemini) or the largest open model (Groq/OpenRouter), so
it keeps working as model names change. You can also set `LLM_API_KEY`, `LLM_BASE_URL` and
`LLM_MODEL` in `.env`; settings saved in the app take priority.

**When free models are busy.** Lumen tries the next working model, then the **backup key**
(a free Groq key, set in AI settings or as `LLM_BACKUP_API_KEY` in `.env`). If every model on
both is busy, it answers by quoting the most relevant lines from your sources, with a
"Retry with AI" button. To test all of this offline: `.venv/bin/python -m tests.fallback`.
To check the backup key: `.venv/bin/python -m tests.check_backup`.

## How it works

| Stage | What Lumen uses |
|---|---|
| Reading | `pypdf` (page-aware), `python-docx`, `trafilatura` for web pages |
| Splitting | LangChain `RecursiveCharacterTextSplitter` — 1000 characters, 150 overlap, breaking on headings → paragraphs → sentences |
| Embeddings | `BAAI/bge-small-en-v1.5` via `fastembed`, running locally (free, private) |
| Retrieval | hybrid: vector similarity + BM25 keywords, fused with reciprocal rank |
| Follow-ups | each question is rewritten into a standalone search query using the chat history |
| Answering | any OpenAI-compatible chat endpoint, streamed, citations required |
| Storage | one SQLite file, `data/lumen.db` (accounts, sources, vectors, chats) |

Tune `CHUNK_SIZE`, `CHUNK_OVERLAP`, `TOP_K` and `EMBED_MODEL` in `.env`.

## Layout

```
app/main.py     routes: profile, sources, chats, streaming answers, settings
app/ingest.py   file / web / text readers and the splitter
app/rag.py      embeddings, hybrid search, LLM client, prompts
app/db.py       config and SQLite schema
static/         the interface (plain HTML, CSS, JS — no build step)
tests/smoke.py  offline check of ingestion + retrieval
tests/dev.sh    runs the app against a stand-in model, no key needed
```

## Notes

- There is no sign-in: Lumen keeps one local profile (name, colour, answer style). Don't expose the port to a network.
- Scanned PDFs without a text layer need OCR first.
- Free tiers have rate limits; if you hit one, wait a minute or switch model in AI settings.
