"""Tests for reconmind.mcp_server.vector_store."""

import pytest

from reconmind.mcp_server.kb import Chunk
from reconmind.mcp_server.vector_store import SimpleVectorStore


def _chunk(name, categories=()):
    return Chunk(f"f.md#{name}", "f.md", name, tuple(categories), name)


def _store():
    store = SimpleVectorStore(3)
    store.add(_chunk("x", ("E01",)), [1.0, 0.0, 0.0])
    store.add(_chunk("y", ("E02",)), [0.0, 1.0, 0.0])
    store.add(_chunk("xy", ("E01", "E02")), [0.7071, 0.7071, 0.0])
    return store


def test_results_come_best_first():
    hits = _store().search([1.0, 0.0, 0.0], top_k=3)
    assert [h.chunk.section for h in hits] == ["x", "xy", "y"] or [h.chunk.section for h in hits][:2] == ["x", "xy"]
    assert hits[0].score == 1.0 and hits[0].score > hits[1].score


def test_top_k_limits_the_number_of_results():
    assert len(_store().search([1.0, 0.0, 0.0], top_k=2)) == 2
    assert _store().search([1.0, 0.0, 0.0], top_k=0) == []


def test_the_score_threshold_drops_weak_matches():
    hits = _store().search([1.0, 0.0, 0.0], top_k=3, min_score=0.5)
    assert [h.chunk.section for h in hits] == ["x", "xy"]
    assert _store().search([0.0, 0.0, 1.0], top_k=3, min_score=0.01) == []


def test_the_category_filter_restricts_the_candidates():
    hits = _store().search([1.0, 0.0, 0.0], top_k=3, category="E02")
    assert sorted(h.chunk.section for h in hits) == ["xy", "y"]
    assert _store().search([1.0, 0.0, 0.0], category="E09") == []


def test_ties_are_broken_by_chunk_id():
    store = SimpleVectorStore(2)
    store.add(_chunk("b"), [1.0, 0.0])
    store.add(_chunk("a"), [1.0, 0.0])
    assert [h.chunk.section for h in store.search([1.0, 0.0])] == ["a", "b"]


def test_wrong_vector_lengths_are_refused():
    store = _store()
    with pytest.raises(ValueError):
        store.add(_chunk("z"), [1.0, 0.0])
    with pytest.raises(ValueError):
        store.search([1.0, 0.0])


def test_the_store_reports_its_contents():
    store = _store()
    assert len(store) == 3 and store.dim == 3
    assert [c.section for c in store.chunks] == ["x", "y", "xy"]
    assert store.vectors[0] == [1.0, 0.0, 0.0]
    assert SimpleVectorStore(3).search([1.0, 0.0, 0.0]) == []
