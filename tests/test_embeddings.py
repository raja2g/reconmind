"""Tests for reconmind.mcp_server.embeddings."""

import math
from types import SimpleNamespace

import pytest

from reconmind.mcp_server.embeddings import (
    EmbeddingError,
    OpenAIEmbedder,
    TfidfEmbedder,
    build_embedder,
    features,
    stem,
    tokenize,
)

TEXTS = [
    "Doc > Netting\nLease and invoice documents net to zero together.",
    "Doc > Currency\nJPY has zero decimals and is stored in whole yen.",
    "Doc > Clearing\nCleared rows are excluded from reconciliation.",
]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_words_are_reduced_to_a_common_stem():
    pairs = {"cleared": "clear", "clearing": "clear", "clears": "clear", "invoices": "invoic",
             "invoice": "invoic", "matches": "match", "matched": "match", "matching": "match",
             "postings": "post", "policies": "policy", "process": "process", "status": "status",
             "is": "is", "amounts": "amount"}
    for word, expected in pairs.items():
        assert stem(word) == expected, word


def test_tokenizing_drops_stop_words_and_punctuation():
    assert tokenize("What does the Reason-Code CLR mean?") == ["reason", "code", "clr", "mean"]
    assert tokenize("   ") == [] and tokenize("the of and") == []


def test_features_include_word_pairs():
    assert features("cleared rows") == ["clear", "row", "clear row"]


def test_vectors_have_unit_length_and_the_same_dimension():
    embedder = TfidfEmbedder()
    embedder.fit(TEXTS)
    vectors = embedder.embed(TEXTS)
    assert len({len(v) for v in vectors}) == 1
    for vector in vectors:
        assert math.isclose(math.sqrt(_dot(vector, vector)), 1.0, rel_tol=1e-9)


def test_a_related_question_scores_higher_than_an_unrelated_one():
    embedder = TfidfEmbedder()
    embedder.fit(TEXTS)
    chunk = embedder.embed([TEXTS[1]])[0]
    related = embedder.embed(["how many decimals does JPY have"])[0]
    unrelated = embedder.embed(["lease documents net together"])[0]
    assert _dot(related, chunk) > _dot(unrelated, chunk) + 0.1


def test_a_question_with_no_known_word_has_zero_similarity():
    embedder = TfidfEmbedder()
    embedder.fit(TEXTS)
    vector = embedder.embed(["tallest mountain on earth"])[0]
    assert all(x == 0 for x in vector)


def test_unknown_words_shorten_the_query_vector():
    embedder = TfidfEmbedder()
    embedder.fit(TEXTS)
    half = embedder.embed(["currency zebra"])[0]
    assert embedder.coverage("currency zebra") == 0.5
    assert math.isclose(math.sqrt(_dot(half, half)), 0.5, rel_tol=1e-9)
    assert embedder.coverage("") == 0.0


def test_rare_words_weigh_more_than_common_ones():
    embedder = TfidfEmbedder()
    embedder.fit(["a > b\nrow row row common", "a > c\ncommon rare", "a > d\ncommon"])
    chunk = embedder.embed(["a > c\ncommon rare"])[0]
    common = embedder.embed(["common"])[0]
    rare = embedder.embed(["rare"])[0]
    assert _dot(rare, chunk) > _dot(common, chunk)


def test_the_embedder_survives_saving_and_loading_its_state():
    embedder = TfidfEmbedder()
    embedder.fit(TEXTS)
    rebuilt = build_embedder("tfidf", embedder.state())
    assert rebuilt.embed(["JPY decimals"]) == embedder.embed(["JPY decimals"])
    assert embedder.embed(TEXTS) == embedder.embed(TEXTS)  # deterministic


def test_the_heading_of_a_chunk_counts_double():
    embedder = TfidfEmbedder()
    embedder.fit(["Doc > Zebra\nlion", "Doc > Lion\nzebra"])
    query = embedder.embed(["zebra"])[0]
    in_heading, in_body = embedder.embed(["Doc > Zebra\nlion"])[0], embedder.embed(["Doc > Lion\nzebra"])[0]
    assert _dot(query, in_heading) > _dot(query, in_body)


class _FakeSDK:
    def __init__(self, dim=3, wrong_count=False, error=None):
        self.calls, self.dim, self.wrong_count, self.error = [], dim, wrong_count, error
        self.embeddings = SimpleNamespace(create=self._create)

    def _create(self, model, input):
        self.calls.append((model, list(input)))
        if self.error:
            raise self.error
        count = len(input) - 1 if self.wrong_count else len(input)
        rows = [SimpleNamespace(index=i, embedding=[float(i + 1)] + [0.0] * (self.dim - 1)) for i in range(count)]
        return SimpleNamespace(data=list(reversed(rows)))  # returned out of order on purpose


def test_the_openai_embedder_batches_orders_and_normalises():
    sdk = _FakeSDK()
    embedder = OpenAIEmbedder("emb-model", sdk_client=sdk)
    vectors = embedder.embed([f"text {i}" for i in range(250)])
    assert [len(call[1]) for call in sdk.calls] == [100, 100, 50]
    assert all(call[0] == "emb-model" for call in sdk.calls)
    assert len(vectors) == 250 and vectors[0] == [1.0, 0.0, 0.0]  # normalised, in order
    assert embedder.name == "openai:emb-model" and embedder.state() == {}


def test_the_openai_embedder_reports_failures():
    with pytest.raises(EmbeddingError):
        OpenAIEmbedder("m", sdk_client=_FakeSDK(error=RuntimeError("boom"))).embed(["x"])
    with pytest.raises(EmbeddingError):
        OpenAIEmbedder("m", sdk_client=_FakeSDK(wrong_count=True)).embed(["x", "y"])
    with pytest.raises(EmbeddingError):
        OpenAIEmbedder("m")  # no key and no client


def test_embedders_are_rebuilt_from_their_names():
    assert build_embedder("tfidf").name == "tfidf"
    assert build_embedder("openai:abc", sdk_client=_FakeSDK()).name == "openai:abc"
    with pytest.raises(EmbeddingError):
        build_embedder("word2vec")
