"""Turn PDFs, web pages, documents and plain text into clean, overlapping chunks."""
import csv
import io
import json
import re
from urllib.parse import urlparse

import httpx
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .db import CHUNK_OVERLAP, CHUNK_SIZE

# Recursive splitting keeps paragraphs, then lines, then sentences together
# before it ever cuts mid-sentence — the most reliable general-purpose strategy.
PROSE_SEPARATORS = ["\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ", ""]
MARKDOWN_SEPARATORS = ["\n# ", "\n## ", "\n### ", "\n#### ", "\n```", "\n\n", "\n", ". ", " ", ""]

TEXT_EXTENSIONS = {"txt", "md", "markdown", "rst", "log", "py", "js", "ts", "java", "c", "cpp", "go", "rs", "sql", "yaml", "yml", "xml"}
SUPPORTED = TEXT_EXTENSIONS | {"pdf", "docx", "csv", "json", "html", "htm"}


class IngestError(Exception):
    """A problem the user can understand and fix."""


def _splitter(markdown: bool = False) -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        separators=MARKDOWN_SEPARATORS if markdown else PROSE_SEPARATORS,
        keep_separator=True,
        strip_whitespace=True,
    )


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"-\n(?=[a-z])", "", text)  # re-join words hyphenated across lines
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split(sections: list[tuple[str, int | None]], markdown: bool = False) -> list[dict]:
    """sections: (text, page number or None). Returns [{text, page}]."""
    splitter = _splitter(markdown)
    chunks = []
    for text, page in sections:
        text = _clean(text)
        if not text:
            continue
        for piece in splitter.split_text(text):
            piece = piece.strip()
            if len(piece) >= 20:
                chunks.append({"text": piece, "page": page})
    return chunks


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _html_to_text(html: str, url: str = "") -> tuple[str, str]:
    import trafilatura

    title = ""
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    if match:
        title = re.sub(r"\s+", " ", match.group(1)).strip()
    text = trafilatura.extract(
        html, url=url or None, include_tables=True, include_comments=False, favor_recall=True
    )
    if not text:
        stripped = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
        text = re.sub(r"<[^>]+>", " ", stripped)
    return title, text or ""


def from_file(filename: str, data: bytes) -> dict:
    """Returns {kind, title, sections, markdown}."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt"
    if ext not in SUPPORTED:
        raise IngestError(
            f"“{filename}” is a .{ext} file, which Lumen can't read yet. "
            "Try PDF, Word (.docx), text, Markdown, CSV, JSON or HTML."
        )
    if not data:
        raise IngestError(f"“{filename}” is empty.")

    if ext == "pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                reader.decrypt("")
            sections = [(page.extract_text() or "", i + 1) for i, page in enumerate(reader.pages)]
        except Exception as exc:
            raise IngestError(f"“{filename}” couldn't be opened as a PDF ({exc}).") from exc
        if not any(text.strip() for text, _ in sections):
            raise IngestError(
                f"“{filename}” has no selectable text — it looks like a scanned PDF. "
                "Run it through OCR first, then add it again."
            )
        return {"kind": "pdf", "title": filename, "sections": sections, "markdown": False}

    if ext == "docx":
        from docx import Document

        try:
            doc = Document(io.BytesIO(data))
        except Exception as exc:
            raise IngestError(f"“{filename}” couldn't be opened as a Word file ({exc}).") from exc
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        return {"kind": "doc", "title": filename, "sections": [("\n\n".join(parts), None)], "markdown": False}

    text = _decode(data)
    if ext == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        if rows:
            header = rows[0]
            lines = [
                "; ".join(f"{h}: {v}" for h, v in zip(header, row) if v.strip())
                for row in rows[1:]
            ]
            text = "Columns: " + ", ".join(header) + "\n\n" + "\n".join(lines)
        return {"kind": "table", "title": filename, "sections": [(text, None)], "markdown": False}
    if ext == "json":
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except ValueError:
            pass
        return {"kind": "text", "title": filename, "sections": [(text, None)], "markdown": False}
    if ext in ("html", "htm"):
        title, text = _html_to_text(text)
        return {"kind": "web", "title": title or filename, "sections": [(text, None)], "markdown": False}
    return {
        "kind": "text",
        "title": filename,
        "sections": [(text, None)],
        "markdown": ext in ("md", "markdown"),
    }


def from_url(url: str) -> dict:
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    if not parsed.hostname or "." not in parsed.hostname:
        raise IngestError("That doesn't look like a web address. Try something like https://example.com/article")
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        with httpx.Client(follow_redirects=True, timeout=25, headers=headers) as client:
            response = client.get(url)
            if response.status_code in (403, 429):
                # Some sites turn away browser look-alikes but accept a plainly labelled reader.
                response = client.get(url, headers={"User-Agent": "LumenReader/1.0 (personal document assistant)"})
    except httpx.HTTPError as exc:
        raise IngestError(f"Couldn't reach {parsed.hostname}. Check the address and your connection. ({type(exc).__name__})") from exc
    if response.status_code >= 400:
        raise IngestError(
            f"{parsed.hostname} answered with error {response.status_code}. "
            "The page may be private or blocking automated readers."
        )
    content_type = response.headers.get("content-type", "").lower()
    if "application/pdf" in content_type or parsed.path.lower().endswith(".pdf"):
        doc = from_file(parsed.path.rsplit("/", 1)[-1] or "document.pdf", response.content)
        doc["origin"] = str(response.url)
        return doc
    title, text = _html_to_text(response.text, str(response.url))
    if len(text.strip()) < 80:
        raise IngestError(
            f"Lumen couldn't find readable text on that page. It may need a login or be built entirely with JavaScript."
        )
    return {
        "kind": "web",
        "title": title or parsed.hostname,
        "sections": [(text, None)],
        "markdown": False,
        "origin": str(response.url),
    }


def from_text(title: str, text: str) -> dict:
    if len(text.strip()) < 20:
        raise IngestError("That note is too short to be useful — add a little more text.")
    return {"kind": "note", "title": title.strip() or "Pasted note", "sections": [(text, None)], "markdown": True}
