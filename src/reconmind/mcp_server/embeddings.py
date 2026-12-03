"""Turn text into vectors: an offline TF-IDF embedder, and OpenAI embeddings.

Purpose:
    Search by meaning needs numbers: each text becomes a vector, and similar texts get
    vectors that point the same way. Two embedders are offered behind one interface.

Concepts used (good interview topics):
    * What an embedding is: a fixed-length list of numbers representing a text. Cosine
      similarity (the angle between two vectors) measures how alike two texts are.
    * ``TfidfEmbedder`` is a classic bag-of-words method (TF-IDF over a fixed vocabulary).
      It needs no network and no key, is deterministic, and matches on shared words and word
      pairs. It does not understand synonyms.
    * ``OpenAIEmbedder`` calls an embedding model, which does capture meaning ("clear" and
      "settle" land close together). It needs a key and costs a tiny amount per query.
    * IDF weighting: words that appear in many chunks count less than rare words.
    * Out-of-vocabulary words are ignored, so a question about something the documents never
      mention has zero similarity with every chunk and the search says "not found".
    * The index remembers which embedder built it; a query must use the same one.

Finance example:
    The question "what happens to cleared rows when a file is imported again" shares the
    words "cleared", "rows" and "import" with the repeat-import policy, so that chunk scores
    highest.

Used by:
    ``reconmind.mcp_server.rag``.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from typing import Any, Protocol

logger = logging.getLogger(__name__)

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a about all also am an and any are as at be been being but by can could did do does doing "
    "for from had has have how i if in into is it its may me more most my no not of on one or "
    "our out over should so some such than that the their them then there these they this those "
    "to up was we were what when where which who why will with would you your".split()
)
HEADING_WEIGHT = 2  # words in a chunk's heading count double
OPENAI_BATCH_SIZE = 100


class EmbeddingError(RuntimeError):
    """Raised when texts cannot be embedded."""


class Embedder(Protocol):
    """Anything that turns texts into unit-length vectors."""

    name: str
    default_min_score: float

    def fit(self, texts: list[str]) -> None:
        """Learn corpus statistics from the texts that will be indexed (may do nothing)."""
        ...

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one unit-length vector per text."""
        ...

    def state(self) -> dict[str, Any]:
        """Return what must be saved with the index to rebuild this embedder."""
        ...


def stem(token: str) -> str:
    """Reduce a word to a rough stem, so "cleared", "clearing" and "clears" all become "clear".

    Rules, in order: plural endings ("ies" to "y", "sses" to "ss", a final "s"), then "ing" or
    "ed", then a final "e". It is deliberately simple; it makes "invoice" and "invoices" and
    "matched", "matches" and "matching" meet, which is all this search needs.

    Args:
        token: A lower-case word.

    Returns:
        The shortened word.
    """
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif len(token) > 5 and token.endswith("sses"):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    if len(token) > 5 and token.endswith("ing"):
        token = token[:-3]
    elif len(token) > 4 and token.endswith("ed"):
        token = token[:-2]
    if len(token) > 4 and token.endswith("e"):
        token = token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    """Lower-case a text, split it into words, drop stop words and stem the rest.

    Args:
        text: Any text.

    Returns:
        The list of stems, in order.
    """
    return [stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]


def features(text: str) -> list[str]:
    """Return the words and the pairs of neighbouring words of a text.

    Args:
        text: Any text.

    Returns:
        Unigram and bigram features, bigrams joined with a space.
    """
    tokens = tokenize(text)
    return tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:], strict=False)]


def _normalise(vector: list[float]) -> list[float]:
    """Scale a vector to length 1 (an all-zero vector is returned unchanged)."""
    length = math.sqrt(sum(v * v for v in vector))
    return vector if length == 0 else [v / length for v in vector]


def weighted_features(text: str) -> Counter[str]:
    """Count the features of a text, giving the heading of a chunk extra weight.

    A chunk text starts with "document title > section" on its own line. Words in that first
    line are a strong signal of the topic, so they count ``HEADING_WEIGHT`` times.

    Args:
        text: A chunk text or a query.

    Returns:
        Feature counts.
    """
    head, newline, body = text.partition("\n")
    counts: Counter[str] = Counter()
    if newline and " > " in head:
        for feature in features(head):
            counts[feature] += HEADING_WEIGHT
        text = body
    counts.update(features(text))
    return counts


class TfidfEmbedder:
    """TF-IDF vectors over a fixed vocabulary: offline, deterministic, no key.

    Each distinct word and word pair of the knowledge base is one position of the vector. A
    text is scored by how often its words occur (sub-linear), weighted by how rare each word
    is across the knowledge base (IDF). Words that are not in the vocabulary are ignored, so a
    question about something the documents never mention scores zero.

    Attributes:
        name: "tfidf".
        default_min_score: Similarity below which a search reports "not found".
    """

    name = "tfidf"
    default_min_score = 0.10

    def __init__(self, vocabulary: list[str] | None = None, idf: list[float] | None = None) -> None:
        """Create the embedder.

        Args:
            vocabulary: Features in vector order (filled by ``fit``).
            idf: Inverse document frequency for each feature (filled by ``fit``).
        """
        self._vocabulary = list(vocabulary or [])
        self._idf = list(idf or [])
        self._position = {feature: i for i, feature in enumerate(self._vocabulary)}

    def fit(self, texts: list[str]) -> None:
        """Learn the vocabulary and the IDF weights from the texts that will be indexed.

        Args:
            texts: The chunk texts.
        """
        document_frequency: Counter[str] = Counter()
        for text in texts:
            document_frequency.update(set(weighted_features(text)))
        self._vocabulary = sorted(document_frequency)
        total = len(texts)
        self._idf = [math.log((total + 1) / (document_frequency[f] + 1)) + 1.0 for f in self._vocabulary]
        self._position = {feature: i for i, feature in enumerate(self._vocabulary)}

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts.

        Args:
            texts: Texts to embed.

        Returns:
            One vector per text, of length 1 times the text's coverage. Coverage is the share of
            the text's words that the vocabulary knows; every indexed chunk has coverage 1, a
            question with unknown words is shortened, and a text that shares no word with the
            vocabulary is all zeros. So a question that mentions one known word and four
            unknown ones cannot score high on that one word.
        """
        vectors = []
        for text in texts:
            vector = [0.0] * len(self._vocabulary)
            for feature, count in weighted_features(text).items():
                position = self._position.get(feature)
                if position is not None:
                    vector[position] = (1.0 + math.log(count)) * self._idf[position]
            scale = self.coverage(text)
            vectors.append([v * scale for v in _normalise(vector)])
        return vectors

    def coverage(self, text: str) -> float:
        """Return the share of a text's distinct words that are in the vocabulary.

        Args:
            text: A chunk text or a query.

        Returns:
            A number from 0 to 1 (0 for a text with no content words).
        """
        words = set(tokenize(text.partition("\n")[2] if " > " in text.partition("\n")[0] else text))
        if not words:
            return 0.0
        known = sum(1 for word in words if word in self._position)
        return known / len(words)

    def state(self) -> dict[str, Any]:
        """Return the vocabulary and IDF table, which are saved inside the index file."""
        return {"vocabulary": self._vocabulary, "idf": [round(v, 6) for v in self._idf]}

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> TfidfEmbedder:
        """Rebuild the embedder from a saved state.

        Args:
            state: Dictionary returned by ``state``.

        Returns:
            The embedder.
        """
        return cls(state.get("vocabulary", []), state.get("idf", []))


class OpenAIEmbedder:
    """Embeddings from the OpenAI API.

    The SDK is imported only when the embedder is created, so the rest of the server works
    without it. A ready-made SDK client can be injected for tests.

    Attributes:
        name: "openai:<model>".
        default_min_score: Similarity below which a search reports "not found". This value
            is a starting point; tune it on real queries.
    """

    default_min_score = 0.30

    def __init__(self, model: str, api_key: str = "", sdk_client: Any | None = None) -> None:
        """Create the embedder.

        Args:
            model: Embedding model id.
            api_key: API key (never logged).
            sdk_client: An object with ``embeddings.create`` (for tests).

        Raises:
            EmbeddingError: If there is no key and no injected client, or the package is
                missing.
        """
        self.name = f"openai:{model}"
        self._model = model
        if sdk_client is None:
            if not api_key:
                raise EmbeddingError("OPENAI_API_KEY is required for the openai embedder")
            try:
                from openai import OpenAI
            except ImportError as error:
                raise EmbeddingError("The 'openai' package is not installed") from error
            sdk_client = OpenAI(api_key=api_key)
        self._sdk = sdk_client

    def fit(self, texts: list[str]) -> None:
        """Nothing to learn: the model is pre-trained."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts in batches.

        Args:
            texts: Texts to embed.

        Returns:
            One unit vector per text, in the same order.

        Raises:
            EmbeddingError: If the API call fails or returns the wrong number of vectors.
        """
        vectors: list[list[float]] = []
        for start in range(0, len(texts), OPENAI_BATCH_SIZE):
            batch = texts[start : start + OPENAI_BATCH_SIZE]
            try:
                result = self._sdk.embeddings.create(model=self._model, input=batch)
                rows = sorted(result.data, key=lambda item: item.index)
                got = [_normalise([float(x) for x in row.embedding]) for row in rows]
            except Exception as error:
                raise EmbeddingError(f"{type(error).__name__}: {error}") from error
            if len(got) != len(batch):
                raise EmbeddingError(f"Asked for {len(batch)} embeddings, got {len(got)}")
            vectors.extend(got)
        return vectors

    def state(self) -> dict[str, Any]:
        """Return the saved state (nothing, the model id is in the name)."""
        return {}


def build_embedder(
    name: str, state: dict[str, Any] | None = None, api_key: str = "", sdk_client: Any | None = None
) -> Embedder:
    """Create an embedder from its saved name.

    Args:
        name: "tfidf" or "openai:<model>".
        state: Saved state (for the TF-IDF embedder's vocabulary).
        api_key: API key for the OpenAI embedder.
        sdk_client: Injected SDK client (tests).

    Returns:
        The embedder.

    Raises:
        EmbeddingError: If the name is unknown, or the OpenAI embedder cannot be created.
    """
    if name == TfidfEmbedder.name:
        return TfidfEmbedder.from_state(state or {})
    if name.startswith("openai:"):
        return OpenAIEmbedder(name.split(":", 1)[1], api_key, sdk_client)
    raise EmbeddingError(f"Unknown embedder {name!r}")
