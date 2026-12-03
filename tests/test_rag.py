"""Tests for reconmind.mcp_server.rag: the index file, retrieval quality and honest refusals."""

import json
from pathlib import Path

import pytest

from reconmind.mcp_server.embeddings import EmbeddingError, TfidfEmbedder
from reconmind.mcp_server.rag import IndexError_, KnowledgeBase, build_index

ROOT = Path(__file__).resolve().parents[1]
KB_DIR = ROOT / "kb"

# (question, document that must be among the top four passages)
ANSWERABLE = [
    ("What sign does a leasing posting have?", "sign_conventions.md"),
    ("How many documents can be netted together?", "matching_policy.md"),
    ("What happens when two combinations of invoices both net to zero?", "matching_policy.md"),
    ("Why does a repeated import not reopen cleared rows?", "repeat_import_policy.md"),
    ("What does Reason Code CLR mean?", "clearing_policy.md"),
    ("How do I treat an unexpected Reason Code?", "clearing_policy.md"),
    ("Invoice booked under a PO number but the text names the car", "cross_assignment_policy.md"),
    ("When is the AB missing from a group?", "exception_catalog.md"),
    ("Can the AI clear transactions?", "responsible_ai_policy.md"),
    ("How is JPY stored?", "currency_and_amounts.md"),
    ("How many rounds can the SME ask for more information?", "sme_review_policy.md"),
    ("What does an invoice posted with a negative sign mean?", "sign_conventions.md"),
    ("What is a reversal pair?", "matching_policy.md"),
    ("Who makes the final decision on an exception?", "sme_review_policy.md"),
    ("Does the system change SAP when it clears?", "clearing_policy.md"),
]
UNANSWERABLE = [
    "What is the capital of France?", "How do I bake sourdough bread?",
    "Latest Apple stock price", "Who won the 2022 football world cup?",
    "Tell me a joke about cats", "What is the weather in Paris today?",
    "Recipe for chocolate cake", "How tall is Mount Everest?", "Explain quantum computing",
    "How to invest in bitcoin", "best restaurants in Chennai",
]


def _kb(tmp_path):
    index = tmp_path / "index.json"
    build_index(KB_DIR, TfidfEmbedder(), index)
    return KnowledgeBase.load(index), index


def test_building_the_index_reports_what_it_contains(tmp_path):
    summary = build_index(KB_DIR, TfidfEmbedder(), tmp_path / "sub" / "index.json")
    assert summary["documents"] == 10 and summary["chunks"] >= 40
    assert summary["embedder"] == "tfidf" and summary["min_score"] == 0.10
    data = json.loads((tmp_path / "sub" / "index.json").read_text(encoding="utf-8"))
    assert data["version"] == 1 and len(data["chunks"]) == summary["chunks"]
    assert len(data["chunks"][0]["vector"]) == summary["dim"] == data["embedder"]["dim"]


def test_the_index_is_rebuilt_byte_for_byte(tmp_path):
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    build_index(KB_DIR, TfidfEmbedder(), first)
    build_index(KB_DIR, TfidfEmbedder(), second)
    assert first.read_bytes() == second.read_bytes()


def test_a_threshold_can_be_stored_in_the_index(tmp_path):
    build_index(KB_DIR, TfidfEmbedder(), tmp_path / "i.json", min_score=0.2)
    assert KnowledgeBase.load(tmp_path / "i.json").min_score == 0.2


def test_every_answerable_question_finds_its_document_in_the_top_four(tmp_path):
    kb, _ = _kb(tmp_path)
    for question, document in ANSWERABLE:
        result = kb.search(question, top_k=4)
        assert result.found, question
        assert document in [r["source"] for r in result.results], question


def test_most_questions_find_their_document_first(tmp_path):
    kb, _ = _kb(tmp_path)
    first = sum(1 for q, d in ANSWERABLE if kb.search(q, top_k=1).results[0]["source"] == d)
    assert first >= 12  # of 15


def test_unrelated_questions_are_reported_as_not_found(tmp_path):
    kb, _ = _kb(tmp_path)
    for question in UNANSWERABLE:
        result = kb.search(question, top_k=4)
        assert not result.found and result.results == [], question
        assert "do not cover" in result.message


def test_results_carry_citations_scores_and_text(tmp_path):
    kb, _ = _kb(tmp_path)
    best = kb.search("How is JPY stored?", top_k=3).results
    assert [r["rank"] for r in best] == list(range(1, len(best) + 1))
    assert best[0]["citation"] == "currency_and_amounts.md#minor-units" or best[0]["citation"].startswith("currency_and_amounts.md#")
    assert all(a["score"] >= b["score"] for a, b in zip(best, best[1:], strict=False))
    assert best[0]["text"] and best[0]["source"] == "currency_and_amounts.md"


def test_the_category_filter_returns_only_passages_about_that_category(tmp_path):
    kb, _ = _kb(tmp_path)
    result = kb.search("invoices posted but no lease entry found", top_k=8, category="E08", min_score=0.0)
    assert result.results and all("E08" in r["categories"] for r in result.results)
    assert result.results[0]["citation"] == "exception_catalog.md#e08-invoices-posted-but-no-lease-entry-found"
    plain = kb.search("when is category E08 chosen?", top_k=1, category="E08")
    assert plain.found and plain.results[0]["source"] in {"exception_catalog.md", "sign_conventions.md"}


def test_the_threshold_can_be_overridden_per_search(tmp_path):
    kb, _ = _kb(tmp_path)
    assert not kb.search("Latest Apple stock price").found
    assert kb.search("Latest Apple stock price", min_score=0.0).found
    assert not kb.search("How is JPY stored?", min_score=0.99).found


def test_a_missing_or_damaged_index_is_a_clear_error(tmp_path):
    with pytest.raises(IndexError_):
        KnowledgeBase.load(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(IndexError_):
        KnowledgeBase.load(broken)
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"version": 99}), encoding="utf-8")
    with pytest.raises(IndexError_):
        KnowledgeBase.load(wrong)
    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps({"version": 1}), encoding="utf-8")
    with pytest.raises(IndexError_):
        KnowledgeBase.load(partial)


def test_an_index_built_by_an_openai_embedder_needs_that_embedder(tmp_path):
    _, index = _kb(tmp_path)
    data = json.loads(index.read_text(encoding="utf-8"))
    data["embedder"]["name"] = "openai:some-model"
    index.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(EmbeddingError):
        KnowledgeBase.load(index)  # no key: the query could not be embedded the same way
