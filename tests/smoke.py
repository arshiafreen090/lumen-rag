"""Offline smoke test: ingestion, splitting, embeddings and hybrid retrieval.

Run from the project root:  .venv/bin/python -m tests.smoke
"""
import os
import tempfile

os.environ.setdefault("LUMEN_TEST", "1")

from app import db as dbmod  # noqa: E402

dbmod.DB_PATH = __import__("pathlib").Path(tempfile.mkdtemp()) / "test.db"
dbmod.init_db()

from app import ingest, main, rag  # noqa: E402

with dbmod.db() as conn:
    conn.execute(
        "INSERT INTO users(username, name, pw_hash, salt, created_at) VALUES('t','T',x'00',x'00',0)"
    )

handbook = (
    "# Employee handbook\n\n## Leave policy\n\nEvery full-time employee receives 24 days of paid annual "
    "leave per year. Unused leave can be carried over, up to a maximum of 8 days.\n\n"
    "## Remote work\n\nStaff may work remotely up to three days per week with manager approval. "
    "Core collaboration hours are 10:00 to 15:00.\n\n"
    "## Expenses\n\nMeals while travelling are reimbursed up to 45 euros per day. Receipts must be "
    "submitted within 30 days through the finance portal.\n"
) * 1
main._store(1, ingest.from_file("handbook.md", handbook.encode()))
main._store(1, ingest.from_text("Garden notes", "Tomatoes need six to eight hours of direct sunlight and "
                                "should be watered deeply twice a week. Basil grows well beside them."))

for question, expect in [
    ("How many vacation days do I get?", "24 days"),
    ("What is the meal reimbursement limit?", "45 euros"),
    ("how much sun do tomatoes want", "sunlight"),
]:
    hits = rag.search(1, question)
    assert hits, question
    assert expect in hits[0]["text"], (question, hits[0]["text"][:80])
    print(f"ok  {question!r} -> [{hits[0]['title']}] score={hits[0]['score']}")

page = ingest.from_url("https://en.wikipedia.org/wiki/Retrieval-augmented_generation")
chunks = ingest.split(page["sections"])
print(f"ok  web page {page['title']!r}: {len(chunks)} chunks, longest {max(len(c['text']) for c in chunks)} chars")
assert rag.parse_followups(' ["A?", "B?", "C?"]') == ["A?", "B?", "C?"]
print("all good")
