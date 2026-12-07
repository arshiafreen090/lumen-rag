---
title: Lumen
emoji: ✨
colorFrom: indigo
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
short_description: Ask questions across your PDFs, web pages and notes
---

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

## Put it online (Hugging Face Spaces, free)

The `Dockerfile` runs Lumen on a free Space, and `.github/workflows/deploy-space.yml` copies
every push to `main` over to the Space, which then rebuilds itself.

1. On huggingface.co, create a **public Space** with the **Docker** SDK (blank template), e.g. `lumen-rag`.
2. In the Space's **Settings → Variables and secrets**, add these as **secrets**:
   `LLM_API_KEY` (Gemini key) and `LLM_BACKUP_API_KEY` (Groq key, optional).
3. Create a Hugging Face access token with **write** access (Settings → Access Tokens).
4. In this GitHub repo's **Settings → Secrets and variables → Actions**, add the secret
   `HF_TOKEN` (that token) and the variable `HF_SPACE` (e.g. `your-hf-name/lumen-rag`).
5. Run the **Deploy to Hugging Face Space** workflow from the Actions tab (or push to `main`).

**Demo mode.** The image sets `LUMEN_DEMO=1`, which makes the site safe to share:

- Every visitor (each browser tab) gets a private workspace: their own sources, chats and
  profile. Nobody sees anyone else's, and nobody sees yours from your own computer.
- A workspace is erased about two minutes after its tab closes (a reload keeps it), or after
  10 quiet minutes (`LUMEN_IDLE_SECONDS`).
- Visitors use your AI keys but can't see or change them. Each visitor gets 30 questions an
  hour (`LUMEN_QUESTIONS_PER_HOUR`), up to 8 sources (`LUMEN_MAX_SOURCES`) and 10 MB per file.

Run locally (without `LUMEN_DEMO`), Lumen keeps its single profile and your history as usual.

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
