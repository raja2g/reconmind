"""The agent nodes and the sequential runner, with every dependency faked (no database, model or network)."""
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from reconmind.agent.deps import AgentDeps
from reconmind.agent.graph import run_agent, run_pipeline

AGENT_INPUT = {
    "exception": {"rule_reason": "AMOUNT_DIFF", "suggested_category": "E03", "hints": ["INVOICE_AS_CREDIT"]},
    "candidates": [{"group_key": "G1"}],
}
GOOD_ANALYSIS = {
    "category_code": "E03", "confidence": 0.8, "rationale": "r",
    "evidence": [{"fact": "a", "supports": True}], "proposed_match_group_key": None, "cited_sources": ["policy_a"],
}


class FakeRequest:
    def __init__(self, user):
        self.user = user
        self.system, self.model, self.prompt_version, self.max_output_tokens = "s", "m", "v", 10


class FakeLLM:
    mode = "mock"

    def __init__(self):
        self.users = []

    def complete(self, request):
        self.users.append(request.user)
        return "ok"


def make(analysis=GOOD_ANALYSIS, status="SUCCESS", policy=None, build=None, analyze=None, max_calls=4):
    calls = []
    llm = FakeLLM()

    def policy_call(name, arguments):
        calls.append((name, arguments))
        if policy is not None:
            return policy(name, arguments)
        if name == "search_policy_kb":
            return {"found": True, "results": [{"source": "policy_a", "text": "T" * 1000, "score": 0.5}]}
        return {"code": arguments.get("code"), "name": "x"}

    def default_analyze(conn, client, exception_id, config, *, sme_instruction="", loop=0):
        client.complete(FakeRequest(json.dumps({"base": 1})))
        return SimpleNamespace(status=status, analysis=analysis, problems=[], attempts=1,
                               cost_usd=Decimal("0.001"), run_ids=[7])

    deps = AgentDeps(
        conn=None, llm=llm, config=None, policy_call=policy_call, max_tool_calls=max_calls,
        build_input=build or (lambda conn, eid, instr, loop: AGENT_INPUT), analyze=analyze or default_analyze,
    )
    return deps, calls, llm


def test_happy_path_routes_to_sme():
    deps, calls, llm = make()
    state = run_pipeline(deps, {"exception_id": 5})
    assert state["route"] == "AWAITING_SME" and state["status"] == "SUCCESS"
    assert state["final"]["category_code"] == "E03" and state["final"]["score"] == 0.8
    assert state["run_ids"] == [7] and state["cost_usd"] == "0.001"


def test_policy_and_catalog_tools_are_called_and_reach_the_model():
    deps, calls, llm = make()
    run_pipeline(deps, {"exception_id": 5})
    assert [c[0] for c in calls] == ["search_policy_kb", "get_category_catalog"]
    sent = json.loads(llm.users[0])
    assert sent["base"] == 1 and "policy_excerpts" in sent and "tool_findings" in sent
    assert len(sent["policy_excerpts"][0]["text"]) < 500  # excerpts are clipped


def test_policy_query_uses_the_exception_facts():
    deps, calls, _ = make()
    run_pipeline(deps, {"exception_id": 5})
    query = calls[0][1]["query"]
    assert "AMOUNT_DIFF" in query and "E03" in query


def test_tool_call_cap_is_respected():
    deps, calls, _ = make(max_calls=1)
    state = run_pipeline(deps, {"exception_id": 5})
    assert len(calls) == 1 and state["tool_calls"] == 1


def test_policy_failure_does_not_stop_the_analysis():
    def broken(name, arguments):
        raise ConnectionError("down")

    deps, calls, llm = make(policy=broken)
    state = run_pipeline(deps, {"exception_id": 5})
    assert state["route"] == "AWAITING_SME"
    assert "POLICY_UNAVAILABLE" in state["flags"] and "CATALOG_UNAVAILABLE" in state["flags"]
    assert "policy_excerpts" not in json.loads(llm.users[0])


def test_policy_not_found_is_flagged():
    deps, _, _ = make(policy=lambda n, a: {"found": False, "results": [], "message": "none"})
    state = run_pipeline(deps, {"exception_id": 5})
    assert "POLICY_NOT_FOUND" in state["flags"]


def test_e01_with_unknown_group_key_is_flagged_and_dropped():
    analysis = dict(GOOD_ANALYSIS, category_code="E01", proposed_match_group_key="G9")
    deps, _, _ = make(analysis=analysis)
    state = run_pipeline(deps, {"exception_id": 5})
    assert state["final"]["proposed_match_group_key"] is None
    assert "PROPOSED_KEY_NOT_A_CANDIDATE" in state["flags"]
    assert state["analysis"]["proposed_match_group_key"] == "G9"  # the raw answer is kept


def test_invalid_output_routes_to_error():
    deps, _, _ = make(analysis=None, status="INVALID_OUTPUT")
    state = run_pipeline(deps, {"exception_id": 5})
    assert state["route"] == "ERROR" and state["final"] is None


def test_budget_stop_has_its_own_route():
    deps, _, _ = make(analysis=None, status="BUDGET_STOP")
    assert run_pipeline(deps, {"exception_id": 5})["route"] == "BUDGET_STOP"


def test_unknown_exception_skips_everything_else():
    def missing(conn, eid, instr, loop):
        raise LookupError("nope")

    deps, calls, _ = make(build=missing)
    state = run_pipeline(deps, {"exception_id": 404})
    assert state["route"] == "NOT_FOUND" and calls == []


def test_unexpected_analysis_crash_becomes_an_error_route():
    def crash(*args, **kwargs):
        raise RuntimeError("boom")

    deps, _, _ = make(analyze=crash)
    state = run_pipeline(deps, {"exception_id": 5})
    assert state["route"] == "ERROR" and "RuntimeError" in state["problems"][0]


def test_state_is_json_serialisable():
    deps, _, _ = make()
    state = run_pipeline(deps, {"exception_id": 5})
    state.pop("agent_input")
    json.dumps(state)


def test_run_agent_without_langgraph_uses_the_pipeline(monkeypatch):
    deps, _, _ = make()
    state = run_agent(deps, 5, use_graph=False)
    assert state["engine"] == "pipeline" and state["route"] == "AWAITING_SME"


def test_graph_and_pipeline_agree():
    pytest.importorskip("langgraph")
    deps, _, _ = make()
    graph_state = run_agent(deps, 5, use_graph=True)
    deps2, _, _ = make()
    plain = run_agent(deps2, 5, use_graph=False)
    assert graph_state["engine"] == "langgraph"
    for key in ("route", "status", "final", "tool_calls", "flags"):
        assert graph_state[key] == plain[key]


# ---- Day 10B: netting -------------------------------------------------------------------------------------------
NET_INPUT = {
    "exception": {"rule_reason": "EXACT_UNCORROBORATED", "suggested_category": "E01"},
    "lines": [{"doc_no": "1", "doc_type": "AB", "role": "LEASING", "text": "x", "amount": "-750.00", "currency": "EUR"}],
    "candidate_lines": [{"group_key": "G1", "basis": "AMOUNT", "lines": [
        {"doc_no": "2", "doc_type": "KR", "role": "INVOICE", "text": "y", "amount": "750.00", "currency": "EUR"}]}],
}
E01_ANALYSIS = dict(GOOD_ANALYSIS, category_code="E01", proposed_match_group_key="G1", cited_sources=[])


def net_policy(valid=True, fail=False):
    def policy(name, arguments):
        if name == "validate_netting":
            if fail:
                raise ConnectionError("down")
            return {"valid": valid, "reasons": [] if valid else ["the documents add up to 5.00, not zero"],
                    "total": "0.00" if valid else "5.00", "currency": "EUR", "match_type": "1:1"}
        if name == "search_policy_kb":
            return {"found": True, "results": [{"source": "policy_a"}]}
        return {"code": arguments.get("code")}
    return policy


def run_net(valid=True, fail=False, max_calls=4, analysis=E01_ANALYSIS):
    deps, calls, llm = make(analysis=analysis, policy=net_policy(valid, fail), max_calls=max_calls,
                            build=lambda conn, eid, instr, loop: NET_INPUT)
    return run_pipeline(deps, {"exception_id": 8}), calls, llm


def test_candidate_groups_are_netted_before_the_model_answers():
    state, calls, llm = run_net()
    assert [c[0] for c in calls] == ["search_policy_kb", "get_category_catalog", "validate_netting"]
    sent = json.loads(llm.users[0])
    assert any(f["tool"] == "validate_netting" and f["result"]["valid"] for f in sent["tool_findings"])
    assert state["final"]["proposed_match_group_key"] == "G1" and state["flags"] == []


def test_the_netting_call_sends_the_exception_and_candidate_lines():
    _, calls, _ = run_net()
    lines = [c for c in calls if c[0] == "validate_netting"][0][1]["lines"]
    assert [line["doc_no"] for line in lines] == ["1", "2"]


def test_a_proposal_that_does_not_net_is_dropped_and_flagged():
    state, _, _ = run_net(valid=False)
    assert state["final"]["proposed_match_group_key"] is None
    assert "PROPOSED_SET_DOES_NOT_NET" in state["flags"]
    assert state["analysis"]["proposed_match_group_key"] == "G1"  # raw answer kept
    assert state["route"] == "AWAITING_SME"


def test_a_failing_netting_tool_flags_the_proposal_as_unchecked():
    state, _, _ = run_net(fail=True)
    assert "NETTING_UNAVAILABLE" in state["flags"] and "NETTING_UNCHECKED" in state["flags"]
    assert state["final"]["proposed_match_group_key"] == "G1"


def test_reaching_the_cap_still_verifies_the_proposal_once():
    state, calls, _ = run_net(max_calls=2)
    assert [c[0] for c in calls].count("validate_netting") == 1
    assert state["tool_calls"] == 3 and state["final"]["proposed_match_group_key"] == "G1"


def test_non_e01_answers_make_no_verification_call():
    state, calls, _ = run_net(analysis=dict(GOOD_ANALYSIS, cited_sources=[]), max_calls=2)
    assert "validate_netting" not in [c[0] for c in calls]


def test_a_tool_error_result_counts_as_a_failure():
    deps, calls, _ = make(policy=lambda name, arguments: {"error": "bad query"})
    state = run_pipeline(deps, {"exception_id": 5})
    assert "POLICY_UNAVAILABLE" in state["flags"] and "CATALOG_UNAVAILABLE" in state["flags"]


# ---- Day 13B: notices for the model ---------------------------------------------------------------------------------
def sent_to_model(build, instruction=""):
    deps, _, llm = make(build=build)
    run_pipeline(deps, {"exception_id": 5, "sme_instruction": instruction})
    return json.loads(llm.users[0])


def test_an_sme_instruction_is_announced_as_authoritative():
    sent = sent_to_model(lambda c, e, i, l: AGENT_INPUT, instruction="The contract ended last year.")
    assert "authoritative" in sent["sme_instruction_notice"] and "E05" in sent["sme_instruction_notice"]


def test_no_instruction_notice_without_an_instruction():
    assert "sme_instruction_notice" not in sent_to_model(lambda c, e, i, l: AGENT_INPUT)


def test_a_case_without_a_rule_hint_tells_the_model_not_to_guess():
    no_hint = {"exception": {"rule_reason": "DOCTYPE_NOT_CONFIGURED", "suggested_category": None}}
    sent = sent_to_model(lambda c, e, i, l: no_hint)
    assert "UNDETERMINED" in sent["no_rule_hint_notice"]
    assert "no_rule_hint_notice" not in sent_to_model(lambda c, e, i, l: AGENT_INPUT)
