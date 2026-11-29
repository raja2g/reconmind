"""The matcher (1:1 pairing plus netting) must agree with the expected outcomes from Day 2."""

import json
from pathlib import Path

from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.rules.matcher import match_all
from reconmind.rules.scope import load_open_lines

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"
LABELS = json.loads((SAMPLES / "expected_outcomes.json").read_text(encoding="utf-8"))


def _results():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    return match_all(load_open_lines(conn))


def _expected(match_types):
    return {
        frozenset(outcome["documents"])
        for scenario in LABELS["scenarios"]
        for outcome in scenario["outcomes"]
        if outcome["outcome"] == "AUTO_CLEARED" and outcome["match_type"] in match_types
    }


def _found(match_types):
    return {frozenset(m.documents) for r in _results() for m in r.matches
            if m.match_type in match_types}


def test_the_matcher_finds_exactly_the_labelled_one_to_one_matches():
    assert _found({"1:1"}) == _expected({"1:1"})
    assert len(_found({"1:1"})) == 5


def test_the_matcher_finds_exactly_the_labelled_netting_matches():
    assert _found({"1:N", "N:1", "N:M"}) == _expected({"1:N", "N:1", "N:M"})
    assert len(_found({"1:N", "N:1", "N:M"})) == 2


def test_cross_assignment_scenarios_are_left_for_the_cross_assignment_step():
    results = _results()
    cross_docs = _expected({"CROSS_ASSIGNMENT"})
    in_group_docs = {frozenset(m.documents) for r in results for m in r.matches}
    assert len(cross_docs) == 2
    for docs in cross_docs:
        assert not any(docs & found for found in in_group_docs)


def test_the_labelled_reversal_pair_is_set_aside_not_matched():
    scenario = next(s for s in LABELS["scenarios"] if s["name"] == "reversal_pair_no_lease")
    docs = set(scenario["outcomes"][0]["documents"])
    result = next(r for r in _results() if {u.document_number for u in r.reversal_units} == docs)
    assert result.matches == [] and "REVERSAL_PAIR" in result.flags


def test_every_labelled_exception_group_has_leftovers_at_matcher_level():
    leftovers = {r.group_key for r in _results() if r.has_leftovers}
    labelled = {o["group_key"] for s in LABELS["scenarios"] for o in s["outcomes"]
                if o["outcome"] == "EXCEPTION"}
    assert labelled <= leftovers


def test_the_labelled_netting_issues_are_reported():
    issues = {r.group_key: r.netting_issue for r in _results() if r.netting_issue}
    labelled = {o["group_key"]: o["rule_reason"] for s in LABELS["scenarios"]
                for o in s["outcomes"] if o.get("rule_reason") in ("MULTI_SOLUTION", "TOO_LARGE")}
    assert issues == labelled


def test_the_document_currency_company_matches_on_its_configured_column():
    result = next(r for r in _results() if r.company_code == "1003" and r.matches)
    assert result.matches[0].amount_minor == 100000  # 1,000.00 EUR, not 7,460.00 DKK


def test_the_yen_match_has_no_decimals():
    result = next(r for r in _results() if r.company_code == "1004" and r.matches)
    assert result.matches[0].amount_minor == 1250000
    assert result.matches[0].lease_units[0].currency_exponent == 0


def test_the_unconfigured_document_type_group_is_flagged_as_a_problem():
    problems = [r for r in _results() if r.problem]
    assert [r.problem for r in problems] == ["DOCTYPE_NOT_CONFIGURED"]
