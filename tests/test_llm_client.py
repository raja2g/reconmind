"""Tests for reconmind.ai.llm_client: mock, cache/replay, retries, the OpenAI adapter, the factory."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from reconmind.ai.analysis import CatalogRules, parse_payload
from reconmind.ai.budget import PriceNotConfigured
from reconmind.ai.llm_client import (
    CachingLLM,
    LLMError,
    LLMNotConfiguredError,
    LLMRequest,
    LLMResponse,
    LLMTransientError,
    MockLLM,
    OpenAILLM,
    ReplayMissError,
    build_llm_client,
    cache_key,
    complete_with_retries,
)
from reconmind.ai.messages import build_agent_input, to_user_message
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.rules.reconcile import run_reconciliation
from reconmind.settings import load_settings

ROOT = Path(__file__).resolve().parents[1]
RULES = CatalogRules(frozenset(f"E{n:02d}" for n in range(1, 11)), frozenset({"E04", "E05", "E10"}))


def _db(reconcile=True):
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    if reconcile:
        import_file(conn, ROOT / "data" / "samples" / "sample_01_transactions.csv")
        run_reconciliation(conn)
    return conn


def _request(user="u", system="s", model="m", version="v1.0", tokens=100):
    return LLMRequest(system, user, model, version, tokens)


class Scripted:
    """A client that returns or raises what it is told, and counts the calls."""

    mode = "live"

    def __init__(self, *items):
        self.items, self.calls = list(items), 0

    def complete(self, request):
        self.calls += 1
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _response(text="ok", cached=False, mode="live"):
    return LLMResponse(text, 10, 5, "m", mode, 1, cached)


def test_the_mock_answers_every_exception_in_a_valid_format():
    conn = _db()
    ids = [r[0] for r in conn.execute("SELECT id FROM exceptions")]
    assert len(ids) == 15
    for exception_id in ids:
        message = to_user_message(build_agent_input(conn, exception_id))
        reply = MockLLM().complete(_request(user=message))
        clean, problems = parse_payload(reply.text, RULES)
        assert problems == [], (exception_id, problems)
        assert reply.mode == "mock" and reply.model == "mock" and not reply.cached


def test_the_mock_follows_the_rule_engine_and_is_deterministic():
    conn = _db()
    row = conn.execute("SELECT id, suggested_category FROM exceptions WHERE group_key LIKE '%CTR-1002-011'").fetchone()
    request = _request(user=to_user_message(build_agent_input(conn, row["id"])))
    first, second = MockLLM().complete(request), MockLLM().complete(request)
    assert json.loads(first.text)["category_code"] == row["suggested_category"] == "E02"
    assert first.text == second.text


def test_the_mock_uses_the_unclassified_category_when_the_rules_have_no_suggestion():
    conn = _db()
    row = conn.execute("SELECT id FROM exceptions WHERE rule_reason = 'DOCTYPE_NOT_CONFIGURED'").fetchone()
    reply = json.loads(MockLLM().complete(_request(user=to_user_message(build_agent_input(conn, row["id"])))).text)
    assert reply["category_code"] == "UNDETERMINED" and reply["confidence"] == 0.3


def test_the_mock_proposes_the_counterpart_for_e01():
    conn = _db()
    row = conn.execute("SELECT id FROM exceptions WHERE rule_reason = 'EXACT_UNCORROBORATED' "
                       "AND group_key LIKE '%VOLVO%'").fetchone()
    data = build_agent_input(conn, row["id"])
    reply = json.loads(MockLLM().complete(_request(user=to_user_message(data))).text)
    assert reply["category_code"] == "E01"
    assert reply["proposed_match_group_key"] == data["candidate_lines"][0]["group_key"]


def test_the_mock_obeys_an_sme_instruction_naming_a_category():
    conn = _db()
    row = conn.execute("SELECT id FROM exceptions WHERE group_key LIKE '%CTR-1001-012'").fetchone()
    data = build_agent_input(conn, row["id"], sme_instruction="It is for a concluded contract (E05)")
    reply = MockLLM().complete(_request(user=to_user_message(data)))
    assert parse_payload(reply.text, RULES, "x")[1] == []
    assert json.loads(reply.text)["category_code"] == "E05"


def test_the_mock_refuses_a_request_it_cannot_read():
    with pytest.raises(LLMError):
        MockLLM().complete(_request(user="not json"))
    with pytest.raises(LLMError):
        MockLLM().complete(_request(user='{"nothing": 1}'))


def test_the_cache_key_depends_on_every_part_of_the_request():
    base = cache_key(_request())
    assert base == cache_key(_request())
    for changed in (_request(user="x"), _request(system="x"), _request(model="x"), _request(version="v2")):
        assert cache_key(changed) != base
    assert cache_key(_request(tokens=5)) == base  # the output limit does not change the answer's identity


def test_a_cache_miss_calls_the_client_once_and_a_hit_does_not():
    conn = _db(reconcile=False)
    inner = Scripted(_response("first"))
    client = CachingLLM(conn, inner)
    assert client.mode == "live"
    one = client.complete(_request())
    two = client.complete(_request())
    assert (one.text, one.cached) == ("first", False)
    assert (two.text, two.cached, two.tokens_in) == ("first", True, 0)
    assert inner.calls == 1
    assert conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0] == 1


def test_replay_mode_answers_only_from_the_cache():
    conn = _db(reconcile=False)
    CachingLLM(conn, Scripted(_response("stored"))).complete(_request())
    replay = CachingLLM(conn, None)
    assert replay.mode == "replay"
    assert replay.complete(_request()).text == "stored"
    with pytest.raises(ReplayMissError):
        replay.complete(_request(user="something new"))


def test_a_failed_call_is_not_cached():
    conn = _db(reconcile=False)
    client = CachingLLM(conn, Scripted(LLMError("boom"), _response("fine")))
    with pytest.raises(LLMError):
        client.complete(_request())
    assert client.complete(_request()).text == "fine"
    assert conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0] == 1


def test_temporary_errors_are_retried_with_growing_pauses():
    sleeps = []
    client = Scripted(LLMTransientError("rate"), LLMTransientError("rate"), _response("ok"))
    assert complete_with_retries(client, _request(), 3, sleeps.append).text == "ok"
    assert sleeps == [1.0, 2.0] and client.calls == 3


def test_retries_give_up_after_the_last_attempt():
    sleeps = []
    client = Scripted(*[LLMTransientError("rate")] * 3)
    with pytest.raises(LLMTransientError):
        complete_with_retries(client, _request(), 3, sleeps.append)
    assert sleeps == [1.0, 2.0] and client.calls == 3


def test_permanent_errors_are_not_retried():
    sleeps = []
    client = Scripted(LLMError("bad key"))
    with pytest.raises(LLMError):
        complete_with_retries(client, _request(), 3, sleeps.append)
    assert client.calls == 1 and sleeps == []


def test_one_attempt_means_no_waiting():
    sleeps = []
    with pytest.raises(LLMTransientError):
        complete_with_retries(Scripted(LLMTransientError("x")), _request(), 1, sleeps.append)
    assert sleeps == []


class _FakeSDK:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.kwargs = result, error, None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.result


def _api_result(text="{}", prompt=1200, completion=300):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion))


def test_the_openai_adapter_sends_the_expected_call_and_reads_the_usage():
    sdk = _FakeSDK(_api_result('{"a": 1}'))
    response = OpenAILLM("key", sdk_client=sdk).complete(_request(user="data", system="rules", tokens=777))
    assert (response.text, response.tokens_in, response.tokens_out) == ('{"a": 1}', 1200, 300)
    assert response.mode == "live" and not response.cached
    kwargs = sdk.kwargs
    assert kwargs["model"] == "m" and kwargs["max_completion_tokens"] == 777
    assert kwargs["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in kwargs["messages"]] == ["system", "user"]
    assert kwargs["messages"][1]["content"] == "data"


def test_provider_errors_are_sorted_into_temporary_and_permanent():
    class RateLimitError(Exception):
        pass

    class APITimeoutError(Exception):
        pass

    class AuthenticationError(Exception):
        pass

    for error in (RateLimitError("slow down"), APITimeoutError("late")):
        with pytest.raises(LLMTransientError):
            OpenAILLM("k", sdk_client=_FakeSDK(error=error)).complete(_request())
    with pytest.raises(LLMError) as caught:
        OpenAILLM("k", sdk_client=_FakeSDK(error=AuthenticationError("bad key"))).complete(_request())
    assert not isinstance(caught.value, LLMTransientError)


def test_empty_or_malformed_api_answers_are_errors():
    with pytest.raises(LLMError):
        OpenAILLM("k", sdk_client=_FakeSDK(_api_result("   "))).complete(_request())
    with pytest.raises(LLMError):
        OpenAILLM("k", sdk_client=_FakeSDK(SimpleNamespace(choices=[]))).complete(_request())


def test_the_openai_adapter_needs_a_key():
    with pytest.raises(LLMNotConfiguredError):
        OpenAILLM("")


def test_the_factory_builds_the_client_for_each_mode():
    conn = _db(reconcile=False)
    base = {"BASE_DIR": str(ROOT)}
    assert isinstance(build_llm_client(load_settings(env=base), conn), MockLLM)
    replay = build_llm_client(load_settings(env={**base, "LLM_MODE": "replay"}), conn)
    assert replay.mode == "replay"


def test_live_mode_refuses_a_model_without_a_price():
    conn = _db(reconcile=False)
    live = {"BASE_DIR": str(ROOT), "LLM_MODE": "live", "LLM_MODEL": "unlisted", "OPENAI_API_KEY": "sk-test"}
    with pytest.raises(PriceNotConfigured):
        build_llm_client(load_settings(env=live), conn)


def test_live_mode_builds_a_cached_openai_client_when_everything_is_set():
    conn = _db(reconcile=False)
    live = {"BASE_DIR": str(ROOT), "LLM_MODE": "live", "LLM_MODEL": "gpt-5.4-mini",
            "OPENAI_API_KEY": "sk-test-1234567890"}
    try:
        client = build_llm_client(load_settings(env=live), conn)
    except LLMNotConfiguredError:
        return  # the openai package is not installed here; the error is the correct behaviour
    assert client.mode == "live"
