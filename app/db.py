"""Configuration and SQLite storage for Lumen."""
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("LUMEN_DATA_DIR") or ROOT / "data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
# The embedding model can live apart from your data (the Docker image bakes it in).
MODEL_DIR = Path(os.environ.get("LUMEN_MODEL_DIR") or DATA_DIR / "models")
DB_PATH = DATA_DIR / "lumen.db"


def _load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()

EMBED_MODEL = os.environ.get("EMBED_MODEL") or "BAAI/bge-small-en-v1.5"
CHUNK_SIZE = int(os.environ.get("CHUNK_SIZE") or 1000)
CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP") or 150)
TOP_K = int(os.environ.get("TOP_K") or 6)
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    pw_hash BLOB NOT NULL,
    salt BLOB NOT NULL,
    color TEXT NOT NULL DEFAULT 'amber',
    style TEXT NOT NULL DEFAULT 'balanced',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT '',
    chars INTEGER NOT NULL DEFAULT 0,
    n_chunks INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    page INTEGER,
    text TEXT NOT NULL,
    embedding BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_user ON chunks(user_id);
CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',
    followups TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        # How an answer was made: 'ai', 'partial' (model stopped early) or 'sources' (quoted, AI busy).
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
        if "mode" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN mode TEXT NOT NULL DEFAULT 'ai'")
        # When a demo visitor's tab last checked in, so idle workspaces can be erased.
        if "last_seen" not in {row["name"] for row in conn.execute("PRAGMA table_info(users)")}:
            conn.execute("ALTER TABLE users ADD COLUMN last_seen REAL NOT NULL DEFAULT 0")


def now() -> float:
    return time.time()


def kv_get(key: str, default: str = "") -> str:
    with db() as conn:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def kv_set(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def llm_config() -> dict:
    """Settings saved in the app win over .env values."""
    return {
        "api_key": kv_get("llm_api_key") or os.environ.get("LLM_API_KEY", ""),
        "base_url": (
            kv_get("llm_base_url") or os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL
        ).rstrip("/"),
        "model": kv_get("llm_model") or os.environ.get("LLM_MODEL", ""),
    }


BACKUP_BASE_URL = "https://api.groq.com/openai/v1"


def backup_llm_config() -> dict:
    """A second provider (Groq by default) used when every primary model is busy."""
    return {
        "api_key": kv_get("llm_backup_api_key") or os.environ.get("LLM_BACKUP_API_KEY", ""),
        "base_url": (os.environ.get("LLM_BACKUP_BASE_URL") or BACKUP_BASE_URL).rstrip("/"),
        "model": "",
    }


def llm_configs() -> list[dict]:
    """Providers to try, in order: the main one, then the backup if it has a key."""
    configs = [llm_config()]
    backup = backup_llm_config()
    if backup["api_key"] and backup["base_url"] != configs[0]["base_url"]:
        configs.append(backup)
    return [c for c in configs if c["api_key"]]
