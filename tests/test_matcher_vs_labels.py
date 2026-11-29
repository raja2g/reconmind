"""The Day 5 matcher must agree with the expected outcomes written on Day 2."""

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


def _expected_one_to_one():
    return {
        frozenset(outcome["documents"])
        for scenario in LABELS["scenarios"]
        for outcome in scenario["outcomes"]
        if outcome["outcome"] == "AUTO_CLEARED" and outcome["match_type"] == "1:1"
    }


def test_the_matcher_finds_exactly_the_labelled_one_to_one_matches():
    found = {frozenset(m.documents) for r in _results() for m in r.matches}
    assert found == _expected_one_to_one()
    assert len(found) == 5


def test_no_match_is_found_for_any_other_labelled_situation():
    # Netting, cross-assignment and exception scenarios must not produce a 1:1 match.
    one_to_one = _expected_one_to_one()
    for result in _results():
        for match in result.matches:
            assert frozenset(match.documents) in one_to_one


def test_the_labelled_reversal_pair_is_set_aside_not_matched():
    scenario = next(s for s in LABELS["scenarios"] if s["name"] == "reversal_pair_no_lease")
    docs = set(scenario["outcomes"][0]["documents"])
    result = next(r for r in _results() if {u.document_number for u in r.reversal_units} == docs)
    assert result.matches == [] and "REVERSAL_PAIR" in result.flags


def test_leftover_groups_match_the_labelled_exceptions_and_netting_cases():
    leftovers = {r.group_key for r in _results() if r.has_leftovers}
    labelled = set()
    for scenario in LABELS["scenarios"]:
        for outcome in scenario["outcomes"]:
            if outcome["outcome"] == "EXCEPTION":
                labelled.add(outcome["group_key"])
            if outcome["outcome"] == "AUTO_CLEARED" and outcome["match_type"] != "1:1":
                first = scenario["rows"][0]  # netting groups are still unmatched on Day 5
                labelled.add(f"{scenario['company_code']}|26001000|{first['assignment'].upper()}")
    assert labelled <= leftovers  # everything labelled for later days is left over today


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
