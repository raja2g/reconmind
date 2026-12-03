"""Split the markdown knowledge base into chunks, each with a citation.

Purpose:
    Prepare the policy documents for search. Each "## section" of each document becomes one
    chunk (or a few, if it is long), carrying the file name and section title so that every
    answer can cite its source.

Concepts used (good interview topics):
    * Chunking by structure: splitting at headings keeps each chunk about one topic, which
      retrieves better than cutting every N characters.
    * Context prefix: each chunk starts with "document title > section", so a chunk is
      understandable on its own.
    * Metadata: a chunk records which exception categories (E01 to E10) it mentions, so a
      search can be restricted to one category.
    * Stable chunk ids (``file#section``) make citations and tests reproducible.

Finance example:
    The section "## Netting of several documents" of matching_policy.md becomes the chunk
    "matching_policy.md#netting-of-several-documents", cited exactly like that.

Used by:
    ``reconmind.mcp_server.rag``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_CHUNK_CHARS = 1200
_CATEGORY = re.compile(r"\bE(?:0[1-9]|10)\b")
_SLUG_CHARS = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Chunk:
    """One searchable piece of the knowledge base.

    Attributes:
        chunk_id: Citation id, "file.md#section-slug".
        source: File name.
        section: Section heading.
        categories: Exception categories (E01 to E10) mentioned in the chunk.
        text: Chunk text, starting with "document title > section".
    """

    chunk_id: str
    source: str
    section: str
    categories: tuple[str, ...]
    text: str


def slugify(text: str) -> str:
    """Turn a heading into a url-like slug ("Netting of documents" becomes "netting-of-documents").

    Args:
        text: Heading text.

    Returns:
        Lower-case letters and digits separated by single dashes.
    """
    return _SLUG_CHARS.sub("-", text.lower()).strip("-") or "section"


def _split_long(body: str, limit: int) -> list[str]:
    """Split a long body at paragraph breaks into parts of at most ``limit`` characters."""
    parts: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", body):
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph.strip()
        if current and len(candidate) > limit:
            parts.append(current)
            current = paragraph.strip()
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def chunk_document(source: str, markdown: str, max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    """Split one markdown document into chunks.

    Args:
        source: File name used in citations.
        markdown: Document text.
        max_chars: Longest allowed chunk body.

    Returns:
        The chunks in document order.
    """
    title = source
    sections: list[tuple[str, list[str]]] = []
    for line in markdown.splitlines():
        if line.startswith("# ") and not sections:
            title = line[2:].strip()
        elif line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif sections:
            sections[-1][1].append(line)
        elif line.strip() and not line.startswith("#"):
            sections.append((title, [line]))
    chunks: list[Chunk] = []
    seen: dict[str, int] = {}
    for heading, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        for number, part in enumerate(_split_long(body, max_chars), start=1):
            label = heading if number == 1 else f"{heading} (part {number})"
            slug = slugify(label)
            seen[slug] = seen.get(slug, 0) + 1
            chunk_id = f"{source}#{slug}" + (f"-{seen[slug]}" if seen[slug] > 1 else "")
            text = f"{title} > {label}\n{part}"
            categories = tuple(sorted(set(_CATEGORY.findall(f"{heading} {part}"))))
            chunks.append(Chunk(chunk_id, source, label, categories, text))
    return chunks


def load_chunks(kb_dir: Path, max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    """Chunk every markdown file in a folder.

    Args:
        kb_dir: Folder with ``*.md`` files.
        max_chars: Longest allowed chunk body.

    Returns:
        All chunks, files in name order.

    Raises:
        FileNotFoundError: If the folder has no markdown files.
    """
    files = sorted(kb_dir.glob("*.md"))
    if not files:
        raise FileNotFoundError(f"No markdown files found in {kb_dir}")
    chunks: list[Chunk] = []
    for file in files:
        chunks.extend(chunk_document(file.name, file.read_text(encoding="utf-8"), max_chars))
    logger.info("Loaded %d chunks from %d documents in %s", len(chunks), len(files), kb_dir)
    return chunks
