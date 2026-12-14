"""Day 14: the generated evaluation report and the reasoning saved with every evaluated item."""
from reconmind.evaluation.report import build_report, group_full_runs, label
from reconmind.evaluation.scoring import score_item, summarise


def make_run(mode, prompt, created, answers, cost=0.0, partial=False):
    items = []
    for case, expected, answer, rationale in answers:
        items.append(score_item({
            "set": "hard", "case": case, "tags": ["t"], "documents": [case], "found": True, "exception_id": 1,
            "expected_category": expected, "answer_category": answer, "expected_group_key": None, "answer_group_key": None,
            "check_match": True, "route": "AWAITING_SME", "cost_usd": cost / max(1, len(answers)), "flags": ["X"],
            "confidence": 0.9, "rationale": rationale}))
    return {"mode": mode, "model": "m", "prompt_version": prompt, "created_at": created, "partial": partial,
            "items": items, "summary": summarise(items), "cost_usd": cost}


def runs():
    return [
        make_run("mock", "v1.0", "2026-12-13 10:00", [("H1", "E01", "E01", ""), ("H2", "E04", "E08", "")]),
        make_run("live", "v2.0", "2026-12-13 11:00", [("H1", "E01", "E01", "ok"), ("H2", "E04", "E04", "ok")], cost=0.06),
        make_run("live", "v2.0", "2026-12-13 12:00", [("H1", "E01", "E01", "ok"), ("H2", "E04", "E08", "It said a | pipe\nand a new line")], cost=0.07),
        make_run("live", "v2.0", "2026-12-13 13:00", [("H2", "E04", "E04", "")], cost=0.01, partial=True),
    ]


def test_labels_and_grouping_ignore_partial_runs():
    assert label(runs()[0]) == "mock" and label(runs()[1]) == "live v2.0"
    groups = group_full_runs(runs())
    assert list(groups) == ["mock", "live v2.0"] and len(groups["live v2.0"]) == 2


def test_the_report_has_every_section_and_the_variation():
    text = build_report(runs(), "2026-12-13 14:00 UTC")
    for heading in ("# Evaluation report", "## 1. What was measured", "## 2. Every saved run", "## 3. How much the results vary",
                    "## 4. Hard cases, per setting", "## 5. Wrong or missing answers", "## 6. Cost", "## 7. How to read these numbers"):
        assert heading in text
    assert "2, 1 of 2" in text                      # hard cases right in each of the two full live runs
    assert "partial" in text and "full" in text      # the partial run is listed but not grouped


def test_the_case_matrix_shows_how_often_each_setting_was_right():
    text = build_report(runs(), "now")
    assert "1/2 ok, last E08" in text and "2/2 ok, last E01" in text and "0/1 ok, last E08" in text


def test_wrong_answers_carry_the_models_reasoning_and_tables_stay_valid():
    text = build_report(runs(), "now")
    assert "It said a \\| pipe and a new line" in text          # pipes escaped, newlines removed
    assert "### live v2.0 (run 2026-12-13 12:00): 1 wrong or missing" in text


def test_cost_adds_up_live_runs_including_partial_ones():
    assert "**$0.1400**" in build_report(runs(), "now")


def test_an_empty_set_of_runs_still_produces_a_readable_report():
    text = build_report([], "now")
    assert "No full run saved yet." in text and "No live run saved yet." in text


def test_long_reasoning_is_clipped():
    long_run = make_run("live", "v2.0", "2026-12-13 10:00", [("H1", "E01", "E03", "x" * 1000)])
    assert "x" * 300 not in build_report([long_run], "now")


# ---- reasoning is saved with each evaluated item ---------------------------------------------------------------------
def test_evaluate_keeps_the_models_reasoning_in_each_item():
    from reconmind.db.connection import connect, init_db
    from reconmind.evaluation import runner

    conn = connect(":memory:")
    init_db(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    tx = conn.execute("INSERT INTO transactions (batch_id, row_no, fingerprint, company_code, gl_account, document_number, document_type, "
                      "posting_date, currency, amount_column, amount_minor, currency_exponent, effective_status, raw_json) "
                      "VALUES (1, 1, 'f', '1001', '26001000', 'D1', 'KR', '2026-05-01', 'EUR', 'a', 100, 2, 'OPEN', '{}')").lastrowid
    exc = conn.execute("INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, rule_reason, suggested_category, "
                       "lines_sig) VALUES ('c', 'k', '1001', '26001000', 'A', 'NO_LEASING_SIDE', 'E08', 's')").lastrowid
    conn.execute("INSERT INTO exception_lines VALUES (?, ?)", (exc, tx))
    conn.commit()
    golden = {"company_code": "1001", "gl_account": "26001000", "currency": "EUR", "cases": [
        {"id": "H1", "tags": ["x"], "instruction": "", "description": "d", "lines": [],
         "expect": [{"documents": ["D1"], "category": "E08", "proposes_assignment": None}]}]}

    def agent(deps, exception_id, instruction="", loop=0):
        return {"route": "AWAITING_SME", "status": "SUCCESS", "tool_calls": 2, "cost_usd": "0.001", "problems": [],
                "analysis": {"rationale": "no lease in the group", "evidence": [{"fact": "f", "supports": True}],
                             "cited_sources": ["exception_catalog.md"], "proposed_match_group_key": None},
                "policy": {"sources": ["exception_catalog.md"]},
                "final": {"category_code": "E08", "confidence": 0.9, "proposed_match_group_key": None, "flags": []}}

    item = runner.evaluate(conn, golden, agent, None, include_baseline=False)[0]
    assert item["rationale"] == "no lease in the group" and item["cited_sources"] == ["exception_catalog.md"]
    assert item["evidence"][0]["fact"] == "f" and item["policy_sources"] == ["exception_catalog.md"]
