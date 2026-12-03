"""Tests for reconmind.mcp_server.kb: chunking, citations and category tags."""

from pathlib import Path

import pytest
import yaml

from reconmind.mcp_server.kb import MAX_CHUNK_CHARS, chunk_document, load_chunks, slugify

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT / "kb"


def test_slugify():
    assert slugify("Netting of several documents") == "netting-of-several-documents"
    assert slugify("  E01 Invalid/Unmatched assignment ") == "e01-invalid-unmatched-assignment"
    assert slugify("???") == "section"


def test_each_section_becomes_a_chunk_with_a_citation_and_a_context_prefix():
    chunks = chunk_document("a.md", "# Title\n\n## One\nFirst body.\n\n## Two\nSecond body.\n")
    assert [c.chunk_id for c in chunks] == ["a.md#one", "a.md#two"]
    assert chunks[0].text == "Title > One\nFirst body."
    assert (chunks[1].source, chunks[1].section) == ("a.md", "Two")


def test_a_document_without_sections_is_one_chunk():
    chunks = chunk_document("plain.md", "# Only title\n\nJust some text here.\n")
    assert len(chunks) == 1 and "Just some text" in chunks[0].text


def test_empty_sections_are_skipped_and_duplicate_headings_get_unique_ids():
    chunks = chunk_document("a.md", "# T\n## Empty\n\n## Same\nx\n## Same\ny\n")
    assert [c.chunk_id for c in chunks] == ["a.md#same", "a.md#same-2"]


def test_a_long_section_is_split_at_paragraphs():
    body = "\n\n".join(f"Paragraph {i} " + "word " * 80 for i in range(6))
    chunks = chunk_document("long.md", f"# T\n## Big\n{body}\n", max_chars=900)
    assert len(chunks) > 1
    assert chunks[1].section == "Big (part 2)" and chunks[1].chunk_id == "long.md#big-part-2"
    assert all(len(c.text) <= 1100 for c in chunks)


def test_exception_categories_are_detected_exactly():
    chunk = chunk_document("a.md", "# T\n## E03 Missing\nSee E03 and E10 but not E11, E1 or XE05.\n")[0]
    assert chunk.categories == ("E03", "E10")


def test_the_real_knowledge_base_is_well_formed():
    chunks = load_chunks(KB)
    assert len({c.source for c in chunks}) == 10 and len(chunks) >= 40
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids))
    assert all(c.text.strip() and len(c.text) <= MAX_CHUNK_CHARS + 200 for c in chunks)
    assert all(" > " in c.text.split("\n")[0] for c in chunks)


def test_every_catalog_entry_is_described_in_the_knowledge_base():
    catalog = yaml.safe_load((ROOT / "config" / "exception_catalog.yaml").read_text(encoding="utf-8"))["catalog"]
    by_code = {c.section.split()[0]: c for c in load_chunks(KB) if c.source == "exception_catalog.md"}
    assert sorted(by_code) == [e["code"] for e in catalog]
    for entry in catalog:
        chunk = by_code[entry["code"]]
        assert entry["code"] in chunk.categories
        assert entry["name"].split("/")[0].split(",")[0][:20].lower() in chunk.text.lower()


def test_an_empty_folder_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_chunks(tmp_path)
