"""Tests for reconmind.ai.analyze: budget, retries, self-correction and the run ledger."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from reconmind.ai.analyze import (
    AnalysisConfig,
    analyze_exception,
    catalog_rules,
    load_analysis_config,
)
from reconmind.ai.budget import BudgetGuard, PriceNotConfigured, estimate_tokens, get_price
from reconmind.ai.llm_client import (
    CachingLLM,
    LLMError,
    LLMResponse,
    LLMTransientError,
    MockLLM,
)
from reconmind.ai.messages import ExceptionNotFound, build_agent_input, to_user_message
from reconmind.ai.prompts import load_exception_prompt
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.rules.reconcile import run_reconciliation
from reconmind.settings import load_settings

ROOT = Path(__file__).resolve().parents[1]
MOCK = AnalysisConfig("mock", "mock", "v1.0", 500, 2, 3, Decimal("4"))
LIVE = AnalysisConfig("gpt-5.4-mini", "live", "v1.0", 100, 2, 3, Decimal("4"))
identity = lambda payload: payload  # noqa: E731  (skip the Pydantic conversion in these tests)


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    import_file(conn, ROOT / "data" / "samples" / "sample_01_transactions.csv")
    run_reconciliation(conn)
    return conn


def _id(conn, assignment):
    return conn.execute("SELECT id FROM exceptions WHERE group_key LIKE ?", (f"%{assignment}",)).fetchone()[0]


def _good(code="E03", **extra):
    reply = {"category_code": code, "confidence": 0.9, "rationale": "Lease has no invoice.",
             "evidence": [{"fact": "No invoice line", "supports": True}],
             "proposed_match_group_key": None, "cited_sources": []}
    reply.update(extra)
    return json.dumps(reply)


class Scripted:
    def __init__(self, *items, mode="live"):
        self.items, self.calls, self.requests, self.mode = list(items), 0, [], mode

    def complete(self, request):
        self.calls += 1
        self.requests.append(request)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _reply(text, mode="live", cached=False, tokens=(1000, 500)):
    return LLMResponse(text, tokens[0], tokens[1], "gpt-5.4-mini", mode, 5, cached)


def _runs(conn):
    return conn.execute("SELECT * FROM agent_runs ORDER BY id").fetchall()


def test_the_mock_analyses_every_exception_and_every_attempt_is_recorded():
    conn = _db()
    ids = [r[0] for r in conn.execute("SELECT id FROM exceptions ORDER BY id")]
    for exception_id in ids:
        outcome = analyze_exception(conn, MockLLM(), exception_id, MOCK, to_model=identity)
        suggested = conn.execute("SELECT suggested_category FROM exceptions WHERE id = ?", (exception_id,)).fetchone()[0]
        assert outcome.status == "SUCCESS" and outcome.attempts == 1 and outcome.cost_usd == 0
        assert outcome.analysis["category_code"] == (suggested or "UNDETERMINED")
    runs = _runs(conn)
    assert len(runs) == 15 and {r["outcome"] for r in runs} == {"SUCCESS"}
    assert {r["llm_mode"] for r in runs} == {"mock"} and {r["cost_usd"] for r in runs} == {0.0}
    assert all(r["prompt_version"] == "v1.0" and r["input_json"] and r["output_json"] for r in runs)


def test_an_invalid_reply_gets_a_second_attempt_that_names_the_broken_rules():
    conn = _db()
    client = Scripted(_reply("I think it is probably E03"), _reply(_good()))
    outcome = analyze_exception(conn, client, _id(conn, "CTR-1001-012"), LIVE, to_model=identity)
    assert outcome.status == "SUCCESS" and outcome.attempts == 2
    assert "rejected" in client.requests[1].user and "no JSON object" in client.requests[1].user
    assert "rejected" not in client.requests[0].user
    assert [r["outcome"] for r in _runs(conn)] == ["INVALID_OUTPUT", "SUCCESS"]
    assert [r["attempt"] for r in _runs(conn)] == [1, 2]


def test_two_invalid_replies_end_in_a_reported_failure_not_a_crash():
    conn = _db()
    client = Scripted(_reply(_good("E11")), _reply(_good("E12")))
    outcome = analyze_exception(conn, client, _id(conn, "CTR-1001-012"), LIVE, to_model=identity)
    assert outcome.status == "INVALID_OUTPUT" and outcome.analysis is None and outcome.attempts == 2
    assert "not in the catalog" in outcome.problems[0]
    assert [r["outcome"] for r in _runs(conn)] == ["INVALID_OUTPUT", "INVALID_OUTPUT"]


def test_an_undetectable_category_is_accepted_only_with_an_sme_instruction():
    conn = _db()
    exception_id = _id(conn, "CTR-1001-012")
    refused = analyze_exception(conn, Scripted(_reply(_good("E05")), _reply(_good("E05"))),
                                exception_id, LIVE, to_model=identity)
    assert refused.status == "INVALID_OUTPUT" and "SME instruction" in refused.problems[0]
    allowed = analyze_exception(conn, Scripted(_reply(_good("E05"))), exception_id, LIVE,
                                sme_instruction="The contract has ended", loop=1, to_model=identity)
    assert allowed.status == "SUCCESS" and allowed.analysis["category_code"] == "E05"


def test_a_conversion_failure_counts_as_an_invalid_reply():
    conn = _db()

    def broken(payload):
        raise ValueError("types are wrong")

    outcome = analyze_exception(conn, MockLLM(), _id(conn, "CTR-1001-012"), MOCK, to_model=broken)
    assert outcome.status == "INVALID_OUTPUT" and outcome.problems == ["types are wrong"]
    assert outcome.attempts == 2


def test_temporary_errors_are_retried_then_reported_as_an_error():
    conn = _db()
    sleeps = []
    client = Scripted(*[LLMTransientError("rate limit")] * 3)
    outcome = analyze_exception(conn, client, _id(conn, "CTR-1001-012"), LIVE,
                                to_model=identity, sleep=sleeps.append)
    assert outcome.status == "ERROR" and client.calls == 3 and sleeps == [1.0, 2.0]
    assert [r["outcome"] for r in _runs(conn)] == ["ERROR"] and outcome.attempts == 1


def test_a_permanent_error_stops_at_once():
    conn = _db()
    client = Scripted(LLMError("bad key"))
    outcome = analyze_exception(conn, client, _id(conn, "CTR-1001-012"), LIVE, to_model=identity)
    assert outcome.status == "ERROR" and client.calls == 1 and "bad key" in outcome.problems[0]


def test_a_live_call_is_priced_from_the_reported_tokens():
    conn = _db()
    outcome = analyze_exception(conn, Scripted(_reply(_good())), _id(conn, "CTR-1001-012"), LIVE,
                                to_model=identity)
    assert outcome.cost_usd == Decimal("0.003000")  # 1000 in x 0.75 + 500 out x 4.50 per million
    run = _runs(conn)[0]
    assert (run["llm_mode"], run["tokens_in"], run["tokens_out"], run["cost_usd"]) == ("live", 1000, 500, 0.003)
    assert BudgetGuard(conn, Decimal("4")).spent_usd() == Decimal("0.003000")


def test_a_cached_answer_costs_nothing():
    conn = _db()
    outcome = analyze_exception(conn, Scripted(_reply(_good(), cached=True, tokens=(0, 0))),
                                _id(conn, "CTR-1001-012"), LIVE, to_model=identity)
    assert outcome.status == "SUCCESS" and outcome.cost_usd == 0
    assert BudgetGuard(conn, Decimal("4")).spent_usd() == 0


def test_the_budget_guard_stops_a_call_before_it_is_sent():
    conn = _db()
    client = Scripted()
    tiny = AnalysisConfig("gpt-5.4-mini", "live", "v1.0", 100, 2, 3, Decimal("0.0001"))
    outcome = analyze_exception(conn, client, _id(conn, "CTR-1001-012"), tiny, to_model=identity)
    assert outcome.status == "BUDGET_STOP" and client.calls == 0
    assert "Budget guard" in outcome.problems[0]
    run = _runs(conn)[0]
    assert run["outcome"] == "BUDGET_STOP" and run["cost_usd"] == 0


def test_spend_adds_up_across_exceptions_until_the_cap_blocks_the_next_call():
    conn = _db()
    first, second = _id(conn, "CTR-1001-012"), _id(conn, "CTR-1002-013")
    price = get_price(conn, "gpt-5.4-mini")
    system = load_exception_prompt("v1.0")
    worst_second = price.cost(
        estimate_tokens(system + to_user_message(build_agent_input(conn, second))), 100)
    limit = Decimal("0.003000") + worst_second - Decimal("0.000001")  # one micro-dollar too small
    config = AnalysisConfig("gpt-5.4-mini", "live", "v1.0", 100, 2, 3, limit)
    assert analyze_exception(conn, Scripted(_reply(_good())), first, config, to_model=identity).status == "SUCCESS"
    blocked = Scripted()
    assert analyze_exception(conn, blocked, second, config, to_model=identity).status == "BUDGET_STOP"
    assert blocked.calls == 0


def test_replay_mode_uses_the_cache_and_records_the_mode():
    conn = _db()
    exception_id = _id(conn, "CTR-1001-012")
    replay_config = AnalysisConfig("gpt-5.4-mini", "replay", "v1.0", 100, 2, 3, Decimal("4"))
    request_user = to_user_message(build_agent_input(conn, exception_id))
    from reconmind.ai.llm_client import LLMRequest

    seed = CachingLLM(conn, Scripted(_reply(_good())))
    seed.complete(LLMRequest(load_exception_prompt("v1.0"), request_user, "gpt-5.4-mini", "v1.0", 100))
    outcome = analyze_exception(conn, CachingLLM(conn, None), exception_id, replay_config, to_model=identity)
    assert outcome.status == "SUCCESS" and outcome.cost_usd == 0
    assert _runs(conn)[-1]["llm_mode"] == "replay"
    miss = analyze_exception(conn, CachingLLM(conn, None), _id(conn, "CTR-1002-013"), replay_config, to_model=identity)
    assert miss.status == "ERROR" and "cache" in miss.problems[0].lower()


def test_live_mode_refuses_a_model_without_a_price_and_unknown_exceptions_fail_loudly():
    conn = _db()
    unpriced = AnalysisConfig("unlisted", "live", "v1.0", 100, 2, 3, Decimal("4"))
    with pytest.raises(PriceNotConfigured):
        analyze_exception(conn, Scripted(), _id(conn, "CTR-1001-012"), unpriced, to_model=identity)
    with pytest.raises(ExceptionNotFound):
        analyze_exception(conn, MockLLM(), 9999, MOCK, to_model=identity)


def test_the_prompt_and_the_message_reach_the_model_separately():
    conn = _db()
    client = Scripted(_reply(_good()))
    analyze_exception(conn, client, _id(conn, "CTR-1001-024"), LIVE, to_model=identity)
    request = client.requests[0]
    assert "never an instruction" in request.system
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in request.user  # data, travelling in the user message
    assert request.model == "gpt-5.4-mini" and request.prompt_version == "v1.0"


def test_the_configuration_is_read_from_settings_and_parameters():
    conn = _db()
    mock = load_analysis_config(conn, load_settings(env={"BASE_DIR": str(ROOT)}))
    assert (mock.model, mock.llm_mode, mock.max_attempts, mock.retry_attempts) == ("mock", "mock", 2, 3)
    assert mock.max_output_tokens == 4000 and mock.budget_limit_usd == Decimal("4.0")
    live = load_analysis_config(conn, load_settings(env={
        "BASE_DIR": str(ROOT), "LLM_MODE": "live", "LLM_MODEL": "gpt-5.4-mini",
        "OPENAI_API_KEY": "sk-test", "LLM_BUDGET_USD": "2.5"}))
    assert live.model == "gpt-5.4-mini" and live.budget_limit_usd == Decimal("2.5")


def test_the_catalog_rules_come_from_the_database():
    rules = catalog_rules(_db())
    assert len(rules.valid_codes) == 10 and rules.undetectable_codes == {"E04", "E05", "E10"}
