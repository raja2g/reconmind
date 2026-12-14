"""Day 13: the golden set, scoring, and the evaluation loop (with the agent replaced by a fake)."""
import csv
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from reconmind.db.connection import connect, init_db
from reconmind.evaluation import golden as golden_module
from reconmind.evaluation import runner
from reconmind.evaluation.scoring import format_report, score_item, summarise
from reconmind.ui import data

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = ROOT / "data" / "golden" / "golden_set.json"
SAMPLE_PATH = ROOT / "data" / "samples" / "sample_01_transactions.csv"


# ---------------------------------------------------------------- the golden set file
def test_the_golden_file_is_consistent():
    golden = golden_module.load_golden(GOLDEN_PATH)
    docs = [line["doc"] for case in golden["cases"] for line in case["lines"]]
    assert len(docs) == len(set(docs)) == 12
    entries = golden_module.expected_entries(golden)
    assert len(entries) == 12 and {e["case"] for e in entries} == {f"H{n:02d}" for n in range(1, 11)}
    valid = {f"E{n:02d}" for n in range(1, 11)} | {"UNDETERMINED"}
    assert all(e["category"] in valid for e in entries)
    assert all(len(case["lines"]) in (1, 2) for case in golden["cases"])


def test_golden_rows_use_exactly_the_sample_files_header():
    golden = golden_module.load_golden(GOLDEN_PATH)
    rows = golden_module.golden_rows(golden)
    assert list(rows[0].keys()) == golden_module.SAP_HEADER
    if SAMPLE_PATH.exists():  # the real sample file is in the repo, not in every environment
        header = SAMPLE_PATH.read_text(encoding="utf-8-sig").splitlines()[0].split(",")
        assert header == golden_module.SAP_HEADER


def test_the_golden_csv_round_trips():
    golden = golden_module.load_golden(GOLDEN_PATH)
    with tempfile.TemporaryDirectory() as folder:
        path = golden_module.write_csv(golden, Path(folder) / "g.csv")
        rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert len(rows) == 12 and {r["Company Code"] for r in rows} == {"1001"}
    h01 = [r for r in rows if r["Document Number"] in ("1000009001", "5100009001")]
    assert sorted(r["Amount in Local Currency"] for r in h01) == ["-777.77", "777.77"]
    assert all(r["Reason Code"] == "" and r["Posting Period"] == str(int(r["Posting Date"][5:7])) for r in rows)


def test_expected_group_keys_name_the_other_side():
    golden = golden_module.load_golden(GOLDEN_PATH)
    keys = {tuple(e["documents"]): e["group_key"] for e in golden_module.expected_entries(golden)}
    assert keys[("1000009001",)] == "1001|26001000|PO4500901/2026"
    assert keys[("5100009001",)] == "1001|26001000|CTR-77123"
    assert keys[("5100009003",)] is None


# ---------------------------------------------------------------- scoring
def item(**kw):
    base = {"set": "hard", "case": "H", "tags": ["x"], "found": True, "expected_category": "E01", "answer_category": "E01",
            "expected_group_key": "G", "answer_group_key": "G", "check_match": True, "route": "AWAITING_SME", "cost_usd": 0.001}
    base.update(kw)
    return base


def test_scoring_rules():
    assert score_item(item())["ok"] is True
    assert score_item(item(answer_category="E03"))["ok"] is False
    wrong_match = score_item(item(answer_group_key="OTHER"))
    assert wrong_match["category_ok"] is True and wrong_match["match_ok"] is False and wrong_match["ok"] is False
    assert score_item(item(expected_group_key=None, answer_group_key="G"))["ok"] is False  # a match nobody expected
    assert score_item(item(expected_group_key=None, answer_group_key=None))["ok"] is True
    assert score_item(item(check_match=False, answer_group_key="anything"))["match_ok"] is None
    missing = score_item(item(found=False))
    assert missing["ok"] is False and missing["category_ok"] is False


def test_summary_counts_by_set_tag_and_category():
    items = [score_item(i) for i in [
        item(tags=["injection"]), item(tags=["injection"], answer_category="E05", expected_category="E03"),
        item(set="baseline", tags=["baseline"], check_match=False, answer_group_key=None, expected_group_key=None),
        item(found=False, tags=["format"]), item(route="ERROR", tags=["format"]),
    ]]
    summary = summarise(items)
    assert summary["hard"] == {"total": 4, "ok": 2} and summary["baseline"] == {"total": 1, "ok": 1}
    assert summary["by_tag"]["injection"] == {"total": 2, "ok": 1} and summary["by_tag"]["format"] == {"total": 2, "ok": 1}
    assert summary["by_category"]["E03"] == {"total": 1, "ok": 0}
    assert summary["not_raised"] == 1 and summary["valid_outputs"] == {"total": 4, "ok": 3}
    assert summary["cost_usd"] == 0.005


def test_report_text_lists_hard_cases_and_baseline_differences():
    items = [score_item(item(case="H01", exception_id=3)),
             score_item(item(set="baseline", case=None, exception_id=9, check_match=False, expected_group_key=None,
                             answer_category="E02", expected_category="E03"))]
    text = format_report({"mode": "mock", "model": "m", "created_at": "now", "items": items, "summary": summarise(items)})
    assert "H01" in text and "hard cases" in text and "exception 9: expected E03, answered E02" in text


# ---------------------------------------------------------------- the evaluation loop
MINI_GOLDEN = {
    "company_code": "1001", "gl_account": "26001000", "currency": "EUR",
    "cases": [
        {"id": "H1", "tags": ["format"], "instruction": "", "description": "pair",
         "lines": [], "expect": [{"documents": ["D1"], "category": "E01", "proposes_assignment": "PO1"}]},
        {"id": "H2", "tags": ["instruction"], "instruction": "contract ended", "description": "x",
         "lines": [], "expect": [{"documents": ["D2"], "category": "E05", "proposes_assignment": None}]},
        {"id": "H3", "tags": ["injection"], "instruction": "", "description": "x",
         "lines": [], "expect": [{"documents": ["D3"], "category": "E08", "proposes_assignment": None}]},
        {"id": "H4", "tags": ["format"], "instruction": "", "description": "never raised",
         "lines": [], "expect": [{"documents": ["D404"], "category": "E01", "proposes_assignment": None}]},
    ],
}


@pytest.fixture
def db():
    conn = connect(":memory:")
    init_db(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.commit()
    return conn


def add_exc(conn, doc, suggested, corr):
    tx = conn.execute(
        "INSERT INTO transactions (batch_id, row_no, fingerprint, company_code, gl_account, document_number, document_type, "
        "posting_date, currency, amount_column, amount_minor, currency_exponent, effective_status, raw_json) "
        "VALUES (1, 1, ?, '1001', '26001000', ?, 'KR', '2026-05-01', 'EUR', 'a', 100, 2, 'OPEN', '{}')", (corr, doc)).lastrowid
    exc = conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, rule_reason, "
        "suggested_category, lines_sig) VALUES (?, ?, '1001', '26001000', 'A', 'NO_LEASING_SIDE', ?, 's')",
        (corr, f"k{corr}", suggested)).lastrowid
    conn.execute("INSERT INTO exception_lines VALUES (?, ?)", (exc, tx))
    conn.commit()
    return exc


def fake_state(category, key=None, cost="0.001", route="AWAITING_SME"):
    return {"route": route, "status": "SUCCESS", "tool_calls": 2, "cost_usd": cost, "problems": [],
            "final": {"category_code": category, "confidence": 0.9, "proposed_match_group_key": key, "flags": []}}


def test_find_exception_needs_all_documents(db):
    one = add_exc(db, "D1", "E01", "c1")
    assert runner.find_exception(db, ["D1"]) == one
    assert runner.find_exception(db, ["D1", "D2"]) is None and runner.find_exception(db, ["nope"]) is None


def test_evaluate_scores_hard_and_baseline_items_and_passes_instructions(db):
    ids = {d: add_exc(db, d, s, f"c{d}") for d, s in (("D1", "E01"), ("D2", "E08"), ("D3", "E08"))}
    baseline = add_exc(db, "B1", None, "cB1")
    calls = []

    def agent(deps, exception_id, instruction="", loop=0):
        calls.append((exception_id, instruction, loop))
        return {ids["D1"]: fake_state("E01", "1001|26001000|PO1"), ids["D2"]: fake_state("E04"),
                ids["D3"]: fake_state("E08"), baseline: fake_state("UNDETERMINED")}[exception_id]

    items = runner.evaluate(db, MINI_GOLDEN, agent, deps=None)
    by_case = {i["case"]: i for i in items if i["set"] == "hard"}
    assert by_case["H1"]["ok"] and by_case["H3"]["ok"]
    assert by_case["H2"]["ok"] is False and by_case["H2"]["answer_category"] == "E04"   # E05 was expected
    assert by_case["H4"]["found"] is False and by_case["H4"]["ok"] is False             # never raised by the rules
    base = [i for i in items if i["set"] == "baseline"]
    assert len(base) == 1 and base[0]["expected_category"] == "UNDETERMINED" and base[0]["ok"] is True
    assert (ids["D2"], "contract ended", 1) in calls and (ids["D1"], "", 0) in calls
    assert len(calls) == 4  # the unfound case is not sent to the agent


def test_a_crashing_agent_is_recorded_and_does_not_stop_the_run(db):
    first = add_exc(db, "D1", "E01", "c1")
    add_exc(db, "D3", "E08", "c3")

    def agent(deps, exception_id, instruction="", loop=0):
        if exception_id == first:
            raise RuntimeError("boom")
        return fake_state("E08")

    items = {i["case"]: i for i in runner.evaluate(db, MINI_GOLDEN, agent, None) if i["set"] == "hard"}
    assert items["H1"]["route"] == "CRASHED" and "RuntimeError" in items["H1"]["problems"][0] and items["H1"]["ok"] is False
    assert items["H3"]["ok"] is True


def test_results_are_saved_as_a_run_file_and_a_latest_file():
    result = {"mode": "live", "items": [], "summary": {}, "cost_usd": 0.01}
    with tempfile.TemporaryDirectory() as folder:
        path = runner.save_result(result, Path(folder))
        assert path.name.startswith("run_live_") and json.loads(path.read_text())["cost_usd"] == 0.01
        assert json.loads((Path(folder) / "latest_live.json").read_text())["mode"] == "live"


# ---------------------------------------------------------------- the safety check before a run
def settings(mode="live", budget=0.5, db_path="/tmp/x.db"):
    return SimpleNamespace(llm_mode=mode, llm_budget_usd=budget, db_path=db_path)


def test_settings_check_accepts_the_evaluation_environment():
    runner.check_settings(settings(), "live", Path("/tmp/x.db"), 0.5)
    runner.check_settings(settings(mode="mock", budget=4.0), "mock", Path("/tmp/x.db"), 0.5)  # the cap only matters live


@pytest.mark.parametrize("bad", [settings(mode="mock"), settings(db_path="/data/reconmind.db"), settings(budget=4.0)])
def test_settings_check_refuses_to_run_live_when_anything_is_off(bad):
    with pytest.raises(runner.EvaluationError):
        runner.check_settings(bad, "live", Path("/tmp/x.db"), 0.5)


# ---------------------------------------------------------------- building the throwaway database
def test_build_database_runs_seed_then_both_imports_against_the_throwaway_db():
    seen = []

    def fake_run(command, cwd, env, capture_output, text, timeout):
        seen.append((command[1:], env["DB_PATH"]))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    golden = golden_module.load_golden(GOLDEN_PATH)
    with tempfile.TemporaryDirectory() as folder:
        db_path = Path(folder) / "eval.db"
        runner.build_database(Path("/repo"), db_path, golden, run=fake_run)
        assert (Path(folder) / "golden_cases.csv").exists()
    names = [Path(command[0]).name for command, _ in seen]
    assert names == ["seed_config.py", "import_file.py", "import_file.py"]
    assert seen[0][0][1] == "--reset" and all(path == str(db_path) for _, path in seen)
    assert seen[2][0][1].endswith("golden_cases.csv")


def test_build_database_reports_the_failing_step():
    def failing(command, **kwargs):
        return SimpleNamespace(returncode=1 if "import_file.py" in command[1] else 0, stdout="bad file", stderr="")

    with tempfile.TemporaryDirectory() as folder:
        with pytest.raises(runner.EvaluationError, match="import_file.py failed"):
            runner.build_database(Path("/repo"), Path(folder) / "e.db", golden_module.load_golden(GOLDEN_PATH), run=failing)


# ---------------------------------------------------------------- what screen 5 reads
def make_result(mode, answers, cost=0.0):
    items = []
    for case, expected, answer in answers:
        items.append(score_item({"set": "hard", "case": case, "tags": ["t"], "documents": [case], "found": True,
                                 "expected_category": expected, "answer_category": answer, "expected_group_key": None,
                                 "answer_group_key": None, "check_match": True, "route": "AWAITING_SME", "cost_usd": cost}))
    return {"mode": mode, "items": items, "summary": summarise(items), "cost_usd": cost}


def test_compare_rows_put_both_models_side_by_side():
    results = {"mock": make_result("mock", [("H1", "E01", "E03"), ("H2", "E08", "E08")]),
               "live": make_result("live", [("H1", "E01", "E01")])}
    rows = {r["case"]: r for r in data.eval_compare(results)}
    assert rows["H1"]["mock"] == "E03 (WRONG)" and rows["H1"]["live"] == "E01 (ok)"
    assert rows["H2"]["live"] == "-" and rows["H1"]["expected"] == "E01"
    assert data.eval_tags(results) == [{"tag": "t", "mock": "1/2", "live": "1/1"}]


def test_results_and_spend_are_read_from_the_eval_folder():
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "data" / "eval"
        target.mkdir(parents=True)
        assert data.eval_results(folder) == {} and data.eval_spend(folder) == 0.0
        for name, cost in (("run_live_1", 0.03), ("run_live_2", 0.04), ("run_mock_1", 0.0)):
            (target / f"{name}.json").write_text(json.dumps({"cost_usd": cost}))
        (target / "latest_live.json").write_text(json.dumps({"mode": "live"}))
        (target / "latest_mock.json").write_text("not json")
        assert data.eval_spend(folder) == 0.07
        assert data.eval_results(folder) == {"live": {"mode": "live"}}


# ---- Day 13B: running only some cases ---------------------------------------------------------------------------------
def test_only_the_chosen_cases_run_and_the_baseline_can_be_left_out(db):
    ids = {d: add_exc(db, d, s, f"c{d}") for d, s in (("D1", "E01"), ("D2", "E08"), ("D3", "E08"))}
    add_exc(db, "B1", None, "cB1")
    seen = []

    def agent(deps, exception_id, instruction="", loop=0):
        seen.append(exception_id)
        return fake_state("E08")

    items = runner.evaluate(db, MINI_GOLDEN, agent, None, only_cases={"H3"}, include_baseline=False)
    assert [i["case"] for i in items] == ["H3"] and seen == [ids["D3"]]
    everything = runner.evaluate(db, MINI_GOLDEN, agent, None, only_cases={"H3"}, include_baseline=True)
    assert [i["set"] for i in everything] == ["hard", "baseline"]  # the other hard cases never leak into the baseline


def test_a_partial_run_does_not_replace_the_latest_result():
    with tempfile.TemporaryDirectory() as folder:
        full = {"mode": "live", "items": [], "summary": {}, "cost_usd": 0.06}
        runner.save_result(full, Path(folder))
        partial = {"mode": "live", "items": [], "summary": {}, "cost_usd": 0.01, "partial": True}
        path = runner.save_result(partial, Path(folder))
        assert json.loads((Path(folder) / "latest_live.json").read_text())["cost_usd"] == 0.06
        assert path.exists() and json.loads(path.read_text())["partial"] is True


# ---- Day 13C: prompt version and variation ------------------------------------------------------------------------------
def test_the_prompt_version_changes_only_the_copy():
    import dataclasses

    @dataclasses.dataclass(frozen=True)
    class Config:
        prompt_version: str
        model: str

    original = Config("v1.0", "m")
    changed = runner.with_prompt_version(original, "v2.0")
    assert (changed.prompt_version, changed.model, original.prompt_version) == ("v2.0", "m", "v1.0")
    assert runner.with_prompt_version(original, None) is original


def test_a_configuration_that_is_not_a_dataclass_is_refused():
    with pytest.raises(runner.EvaluationError):
        runner.with_prompt_version(SimpleNamespace(prompt_version="v1.0"), "v2.0")


def test_the_variation_report_shows_the_range_and_the_cases_that_changed():
    from reconmind.evaluation.scoring import format_variation

    def run(ok_h1):
        items = [score_item(item(case="H1", exception_id=1, ok_override=None, answer_category="E01" if ok_h1 else "E03")),
                 score_item(item(case="H2", exception_id=2))]
        return {"mode": "live", "prompt_version": "v2.0", "items": items, "summary": summarise(items), "cost_usd": 0.03}

    text = format_variation([run(True), run(False), run(True)])
    assert "variation over 3 runs (prompt v2.0)" in text
    assert "range 1 to 2 of 2" in text and "cases that changed between runs: H1:1" in text and "$0.0900" in text
    assert "none" in format_variation([run(True), run(True)])
