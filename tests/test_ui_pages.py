"""Day 12: what each screen does, with Streamlit replaced by a recorder (so no browser is needed).

This tests the logic of the pages (which data they read, which service calls a click makes). It cannot show how the
screens look: run `streamlit run app.py` for that.
"""
import importlib
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from reconmind.db.connection import connect, init_db


class RerunSignal(BaseException):
    pass


class StopSignal(BaseException):
    pass


class FakeSt:
    """Just enough of the streamlit module: widgets return stored inputs, buttons 'click' when asked to."""

    def __init__(self, clicks=(), inputs=None):
        self.session_state = {}
        self.clicks = set(clicks)
        self.inputs = dict(inputs or {})
        self.calls = []
        self.sidebar = self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __getattr__(self, name):  # any other drawing call (header, caption, dataframe, ...) is just recorded
        def record(*args, **kwargs):
            self.calls.append((name, args))
        return record

    def texts(self, name):
        return [" ".join(str(a) for a in args) for call, args in self.calls if call == name]

    def columns(self, spec, **kwargs):
        return [self] * (spec if isinstance(spec, int) else len(spec))

    def tabs(self, labels):
        return [self] * len(labels)

    def expander(self, *args, **kwargs):
        self.calls.append(("expander", args))
        return self

    def spinner(self, *args, **kwargs):
        return self

    def metric(self, label, value, **kwargs):
        self.calls.append(("metric", (label, value)))

    def button(self, label, key=None, on_click=None, args=(), disabled=False, **kwargs):
        self.calls.append(("button", (label, key)))
        hit = (key in self.clicks or label in self.clicks) and not disabled
        if hit and on_click:
            on_click(*args)
        return hit

    def _value(self, key, default):
        if key in self.inputs:
            return self.inputs[key]
        return self.session_state.get(key, default)

    def text_input(self, label, value="", key=None, **kwargs):
        return self._value(key, value)

    text_area = text_input

    def checkbox(self, label, value=False, key=None, **kwargs):
        return self._value(key, value)

    def selectbox(self, label, options, index=0, key=None, **kwargs):
        return self._value(key, options[index] if options else None)

    radio = selectbox

    def number_input(self, label, min_value=None, value="min", key=None, **kwargs):
        return self._value(key, min_value if value == "min" else value)

    def file_uploader(self, label, key=None, **kwargs):
        return self.inputs.get(key)

    def rerun(self):
        raise RerunSignal()

    def stop(self):
        raise StopSignal()


@pytest.fixture
def ui():
    """Install the fake streamlit, import the pages module fresh, and restore everything afterwards."""
    fake = FakeSt()
    saved = {name: sys.modules.get(name) for name in ("streamlit", "reconmind.ui.pages")}
    sys.modules["streamlit"] = fake
    sys.modules.pop("reconmind.ui.pages", None)
    pages = importlib.import_module("reconmind.ui.pages")
    yield fake, pages
    for name, module in saved.items():
        if module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = module


LEASE_KEY = "1001|26001000|VOLVO XC90"
INVOICE_KEY = "1001|26001000|PO4500456/2026"


@pytest.fixture
def db():
    conn = connect(":memory:")
    init_db(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO reconciliation_runs (id) VALUES (1)")
    conn.commit()
    return conn


def add_tx(conn, doc, role, amount, assignment, status="OPEN"):
    cur = conn.execute(
        "INSERT INTO transactions (batch_id, row_no, fingerprint, company_code, gl_account, document_number, "
        "document_type, role, posting_date, assignment, text, currency, amount_column, amount_minor, currency_exponent, "
        "effective_status, raw_json) VALUES (1, ?, ?, '1001', '26001000', ?, 'XX', ?, '2026-05-01', ?, 't', 'EUR', "
        "'Amount in Local Currency', ?, 2, ?, '{}')", (int(doc[-3:]), "fp" + doc, doc, role, assignment, amount, status))
    conn.commit()
    return cur.lastrowid


def add_exc(conn, group_key, assignment, tx_ids, candidate=None, status="AWAITING_SME", category="E01", key=None,
            corr="c1", evidence=None, loop=0):
    cands = json.dumps([{"basis": "AMOUNT", "group_key": candidate}] if candidate else [])
    cur = conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, rule_reason, "
        "suggested_category, currency_exponent, candidates_json, lines_sig, first_run_id, last_run_id, status, "
        "category_code, confidence, final_score, proposed_group_key, loop_count, evidence_json, rationale) "
        "VALUES (?, ?, '1001', '26001000', ?, 'EXACT_UNCORROBORATED', 'E01', 2, ?, 'sig', 1, 1, ?, ?, 0.9, 0.8, ?, ?, ?, 'because')",
        (corr, group_key, assignment, cands, status, category, key, loop, json.dumps(evidence) if evidence else None))
    exc_id = cur.lastrowid
    for tx in tx_ids:
        conn.execute("INSERT INTO exception_lines VALUES (?, ?)", (exc_id, tx))
    conn.commit()
    return exc_id


@pytest.fixture
def pair(db):
    lease = add_tx(db, "1000000017", "LEASING", -75000, "VOLVO XC90")
    invoice = add_tx(db, "5100000018", "INVOICE", 75000, "PO4500456/2026")
    evidence = {"flags": ["PROPOSED_SET_DOES_NOT_NET", "LOW_CONFIDENCE"],
                "netting": {INVOICE_KEY: {"valid": True, "total": "0.00", "currency": "EUR"}},
                "evidence": [{"fact": "Rule reason is EXACT_UNCORROBORATED", "supports": True}]}
    first = add_exc(db, LEASE_KEY, "VOLVO XC90", [lease], candidate=INVOICE_KEY, key=INVOICE_KEY, corr="c1",
                    evidence=evidence)
    second = add_exc(db, INVOICE_KEY, "PO4500456/2026", [invoice], candidate=LEASE_KEY, key=LEASE_KEY, corr="c2")
    return db, first, second


def make_ctx(pages, db, llm_mode="mock", root=None):
    settings = SimpleNamespace(llm_mode=llm_mode, mcp_mode="local", llm_budget_usd=4.0)
    return pages.Ctx(db, settings, root, "tester", "typed")


def render(fn, ctx):
    try:
        fn(ctx)
    except RerunSignal:
        return "rerun"
    return "done"


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()


# ---------------------------------------------------------------- reviewer name
def test_reviewer_name_rules(ui):
    _, pages = ui
    assert pages.resolve_reviewer("", "RJGN", "os_login") == ("RJGN", "os_login")
    assert pages.resolve_reviewer("RJGN", "RJGN", "os_login") == ("RJGN", "os_login")
    assert pages.resolve_reviewer(" Anita ", "RJGN", "os_login") == ("Anita", "typed")


# ---------------------------------------------------------------- screen 1
def test_dashboard_shows_the_counts(ui, pair):
    fake, pages = ui
    db = pair[0]
    assert render(pages.page_dashboard, make_ctx(pages, db)) == "done"
    metrics = dict(args for name, args in fake.calls if name == "metric")
    assert metrics["Open lines"] == 2 and metrics["Waiting for the SME"] == 2


def test_import_button_runs_the_import_and_reconcile(ui, db, monkeypatch):
    fake, pages = ui
    seen = []
    upload = SimpleNamespace(name="sample.csv", getvalue=lambda: b"data")
    monkeypatch.setattr(pages.pipeline, "save_upload", lambda name, content, root: seen.append(("save", name)) or Path("sample.csv"))
    monkeypatch.setattr(pages.pipeline, "import_file", lambda path, root: seen.append(("import", path)) or (0, "done"))
    monkeypatch.setattr(pages.pipeline, "reconcile",
                        lambda conn: seen.append(("reconcile",)) or {"run_id": 3, "rows_cleared": 23, "exceptions_created": 15})
    fake.clicks, fake.inputs = {"import_btn"}, {"upload": upload}
    assert render(pages.page_dashboard, make_ctx(pages, db)) == "rerun"
    assert [s[0] for s in seen] == ["save", "import", "reconcile"]
    assert "23 rows cleared" in fake.session_state["flash"][1]


def test_a_failed_import_is_reported_and_not_reconciled(ui, db, monkeypatch):
    fake, pages = ui
    upload = SimpleNamespace(name="bad.csv", getvalue=lambda: b"x")
    monkeypatch.setattr(pages.pipeline, "save_upload", lambda *a: Path("bad.csv"))
    monkeypatch.setattr(pages.pipeline, "import_file", lambda *a: (1, "boom"))
    monkeypatch.setattr(pages.pipeline, "reconcile", lambda conn: pytest.fail("must not reconcile"))
    fake.clicks, fake.inputs = {"import_btn"}, {"upload": upload}
    render(pages.page_dashboard, make_ctx(pages, db))
    assert fake.session_state["flash"][0] == "error" and fake.session_state["import_log"] == "boom"


# ---------------------------------------------------------------- screen 2
def test_open_button_jumps_to_the_detail_screen(ui, pair):
    fake, pages = ui
    fake.clicks, fake.inputs = {"open_btn"}, {"queue_pick": pair[2]}
    render(pages.page_queue, make_ctx(pages, pair[0]))
    assert fake.session_state["page"] == pages.PAGE_DETAIL and fake.session_state["selected_exception"] == pair[2]


def test_analyse_new_runs_the_agent_for_new_exceptions(ui, db, monkeypatch):
    fake, pages = ui
    add_exc(db, "1001|26001000|A", "A", [], status="NEW", category=None, corr="n1")
    add_exc(db, "1001|26001000|B", "B", [], status="NEW", category=None, corr="n2")
    ran = []
    monkeypatch.setattr(pages.pipeline, "analyse", lambda conn, settings, ids: ran.append(ids) or [(i, "SAVED", {}) for i in ids])
    fake.clicks = {"analyse_new_btn"}
    assert render(pages.page_queue, make_ctx(pages, db)) == "rerun"
    assert ran == [[1, 2]] and "SAVED" in fake.session_state["flash"][1]


def test_a_live_model_needs_a_tick_before_the_agent_runs(ui, db, monkeypatch):
    fake, pages = ui
    add_exc(db, "1001|26001000|A", "A", [], status="NEW", category=None)
    monkeypatch.setattr(pages.pipeline, "analyse", lambda *a: pytest.fail("must not run without the tick"))
    fake.clicks = {"analyse_new_btn"}
    assert render(pages.page_queue, make_ctx(pages, db, llm_mode="live")) == "done"


def test_with_the_tick_a_live_model_runs(ui, db, monkeypatch):
    fake, pages = ui
    add_exc(db, "1001|26001000|A", "A", [], status="NEW", category=None)
    ran = []
    monkeypatch.setattr(pages.pipeline, "analyse", lambda conn, settings, ids: ran.append(ids) or [])
    fake.clicks, fake.inputs = {"analyse_new_btn"}, {"live_ok_queue": True}
    assert render(pages.page_queue, make_ctx(pages, db, llm_mode="live")) == "rerun" and ran == [[1]]


# ---------------------------------------------------------------- screen 3
def test_detail_shows_flags_preview_and_evidence(ui, pair):
    fake, pages = ui
    fake.session_state["selected_exception"] = pair[1]
    assert render(pages.page_detail, make_ctx(pages, pair[0])) == "done"
    assert any("PROPOSED_SET_DOES_NOT_NET" in t for t in fake.texts("error"))      # hard flag
    assert any("LOW_CONFIDENCE" in t for t in fake.texts("warning"))               # soft flag
    assert any("clear 2 lines" in t for t in fake.texts("success"))                # what approving will do
    assert ("button", ("Approve and clear", f"approve_{pair[1]}")) in fake.calls
    assert any("add up to zero" in t for t in fake.texts("markdown"))
    assert any("Netting only proves the arithmetic" in t for t in fake.texts("caption"))


def test_approve_click_clears_both_lines(ui, pair):
    fake, pages = ui
    db, first, second = pair
    fake.session_state["selected_exception"] = first
    fake.clicks = {f"approve_{first}"}
    assert render(pages.page_detail, make_ctx(pages, db)) == "rerun"
    assert one(db, "SELECT COUNT(*) FROM transactions WHERE cleared_by = 'SME'")[0] == 2
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", second)[0] == "RESOLVED_BY_MATCH"
    kind, message = fake.session_state["flash"]
    assert kind == "success" and "Cleared 2 lines" in message and "resolved" in message
    assert one(db, "SELECT responder FROM approvals")[0] == "tester"


def test_stale_approval_shows_an_error_and_clears_nothing(ui, pair):
    fake, pages = ui
    db, first, _ = pair
    db.execute("UPDATE transactions SET amount_minor = 74000 WHERE document_number = '5100000018'")
    db.commit()
    fake.session_state["selected_exception"] = first
    fake.clicks = {f"approve_{first}"}
    assert render(pages.page_detail, make_ctx(pages, db)) == "rerun"
    assert fake.session_state["flash"][0] == "error" and "nothing was cleared" in fake.session_state["flash"][1]
    assert one(db, "SELECT COUNT(*) FROM transactions WHERE cleared_by = 'SME'")[0] == 0
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", first)[0] == "NEW"


def test_reject_click_closes_the_exception(ui, pair):
    fake, pages = ui
    db, first, _ = pair
    fake.session_state["selected_exception"] = first
    fake.clicks, fake.inputs = {f"reject_{first}"}, {f"comment_{first}": "wrong contract"}
    assert render(pages.page_detail, make_ctx(pages, db)) == "rerun"
    row = one(db, "SELECT status, close_reason FROM exceptions WHERE id = ?", first)
    assert (row["status"], row["close_reason"]) == ("CLOSED_REJECTED", "wrong contract")


def test_more_information_stores_the_instruction_and_runs_the_agent(ui, pair, monkeypatch):
    fake, pages = ui
    db, first, _ = pair
    ran = []
    monkeypatch.setattr(pages.pipeline, "analyse", lambda conn, settings, ids: ran.append(ids) or [(ids[0], "SAVED", {"category_code": "E01"})])
    fake.session_state["selected_exception"] = first
    fake.clicks, fake.inputs = {f"info_{first}"}, {f"instruction_{first}": "the contract number is in the PO text"}
    assert render(pages.page_detail, make_ctx(pages, db)) == "rerun"
    row = one(db, "SELECT status, sme_instruction, loop_count FROM exceptions WHERE id = ?", first)
    assert tuple(row) == ("INFO_REQUESTED", "the contract number is in the PO text", 1)
    assert ran == [[first]] and "Round 1 of 2" in fake.session_state["flash"][1]


def test_an_empty_instruction_is_refused(ui, pair, monkeypatch):
    fake, pages = ui
    db, first, _ = pair
    monkeypatch.setattr(pages.pipeline, "analyse", lambda *a: pytest.fail("must not run"))
    fake.session_state["selected_exception"] = first
    fake.clicks = {f"info_{first}"}
    render(pages.page_detail, make_ctx(pages, db))
    assert fake.session_state["flash"][0] == "error" and "instruction" in fake.session_state["flash"][1]


def test_the_ask_again_button_is_disabled_after_two_rounds(ui, pair):
    fake, pages = ui
    db, first, _ = pair
    db.execute("UPDATE exceptions SET loop_count = 2 WHERE id = ?", (first,))
    db.commit()
    fake.session_state["selected_exception"] = first
    fake.clicks, fake.inputs = {f"info_{first}"}, {f"instruction_{first}": "again"}
    assert render(pages.page_detail, make_ctx(pages, db)) == "done"  # a disabled button cannot be clicked
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", first)[0] == "AWAITING_SME"


def test_a_new_exception_offers_to_run_the_agent(ui, db, monkeypatch):
    fake, pages = ui
    exc = add_exc(db, "1001|26001000|A", "A", [], status="NEW", category=None)
    ran = []
    monkeypatch.setattr(pages.pipeline, "analyse", lambda conn, settings, ids: ran.append(ids) or [(ids[0], "SAVED", {})])
    fake.session_state["selected_exception"] = exc
    fake.clicks = {f"run_agent_{exc}"}
    assert render(pages.page_detail, make_ctx(pages, db)) == "rerun" and ran == [[exc]]


def test_a_closed_exception_shows_its_outcome_without_buttons(ui, pair):
    fake, pages = ui
    db, first, _ = pair
    db.execute("UPDATE exceptions SET status = 'CLOSED_REJECTED', close_reason = 'nope' WHERE id = ?", (first,))
    db.commit()
    fake.session_state["selected_exception"] = first
    render(pages.page_detail, make_ctx(pages, db))
    assert any("CLOSED_REJECTED: nope" in t for t in fake.texts("success"))
    assert not [c for c in fake.calls if c[0] == "button" and str(c[1][1]).startswith("approve_")]


def test_unknown_exception_id_is_handled(ui, db):
    fake, pages = ui
    fake.session_state["selected_exception"] = 999
    assert render(pages.page_detail, make_ctx(pages, db)) == "done"
    assert any("no exception" in t for t in fake.texts("warning"))


def test_detail_picks_the_first_waiting_exception_by_default(ui, pair):
    fake, pages = ui
    render(pages.page_detail, make_ctx(pages, pair[0]))
    assert fake.session_state["selected_exception"] == pair[1]


# ---------------------------------------------------------------- screen 4
def test_held_line_decision_from_the_screen(ui, db):
    fake, pages = ui
    held = add_tx(db, "1000000001", "LEASING", -100, "A", status="HELD")
    fake.clicks, fake.inputs = {"held_apply"}, {"held_pick": held, "held_decision": "RELEASE_OPEN"}
    assert render(pages.page_held, make_ctx(pages, db)) == "rerun"
    assert one(db, "SELECT effective_status FROM transactions WHERE id = ?", held)[0] == "OPEN"
    assert fake.session_state["flash"][0] == "success"


def test_audit_and_history_tabs_render(ui, pair):
    fake, pages = ui
    db, first, _ = pair
    from reconmind.review import service
    service.reject(db, first, "tester", "no")
    fake.inputs = {"history_query": "5100000018"}
    assert render(pages.page_held, make_ctx(pages, db)) == "done"
    assert any("Line 2" in t for t in fake.texts("markdown"))


# ---------------------------------------------------------------- screen 5
def _result(mode, ok=True, cost=0.0):
    from reconmind.evaluation.scoring import summarise

    items = [
        {"set": "hard", "case": "H01", "tags": ["format", "e01"], "documents": ["1"], "expected_category": "E01",
         "expected_group_key": "1001|26001000|PO1", "answer_category": "E01" if ok else "E03",
         "answer_group_key": "1001|26001000|PO1" if ok else None, "ok": ok, "found": True, "route": "AWAITING_SME",
         "exception_id": 1, "flags": [], "cost_usd": cost, "problems": []},
        {"set": "baseline", "case": None, "tags": ["baseline"], "documents": [], "expected_category": "E03",
         "expected_group_key": None, "answer_category": "E03", "ok": True, "found": True, "route": "AWAITING_SME",
         "exception_id": 2, "flags": [], "cost_usd": cost, "problems": []},
    ]
    return {"mode": mode, "model": "m", "created_at": "now", "items": items, "summary": summarise(items), "cost_usd": cost}


def _write_results(folder, **files):
    target = Path(folder) / "data" / "eval"
    target.mkdir(parents=True)
    for name, content in files.items():
        (target / f"{name}.json").write_text(json.dumps(content), encoding="utf-8")


def test_the_evaluation_screen_explains_how_to_run_when_there_are_no_results(ui, db):
    fake, pages = ui
    with tempfile.TemporaryDirectory() as folder:
        assert render(pages.page_eval, make_ctx(pages, db, root=Path(folder))) == "done"
    assert any("No evaluation has been run" in t for t in fake.texts("info"))
    assert any("run_eval.py --mode mock" in t for t in fake.texts("code"))


def test_the_evaluation_screen_shows_both_modes_and_adds_up_the_spend(ui, db):
    fake, pages = ui
    with tempfile.TemporaryDirectory() as folder:
        _write_results(folder, latest_mock=_result("mock"), latest_live=_result("live", ok=False, cost=0.05),
                       run_live_20261213_100000=_result("live", cost=0.05))
        assert render(pages.page_eval, make_ctx(pages, db, root=Path(folder))) == "done"
    metrics = [args for name, args in fake.calls if name == "metric"]
    assert ("Spent by evaluation runs", "$0.0500") in metrics and ("Left", "$3.9500") in metrics
    assert ("Hard cases right", "1 of 1") in metrics and ("Hard cases right", "0 of 1") in metrics
    assert any(name == "dataframe" for name, _ in fake.calls)
    assert any("Wrong or missing answers (live)" in str(args) for name, args in fake.calls if name == "expander")


# ---- Day 13C: flag help --------------------------------------------------------------------------------------------------
def test_every_serious_flag_has_a_help_text_on_screen_3(ui):
    from reconmind.agent.guards import HARD_FLAGS

    _, pages = ui
    assert [flag for flag in HARD_FLAGS if flag not in pages.FLAG_HELP] == []
