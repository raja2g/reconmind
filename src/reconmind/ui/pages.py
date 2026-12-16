"""The four Streamlit screens. Thin on purpose: queries come from ui.data, decisions from review.service."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import streamlit as st

from reconmind.agent.guards import HARD_FLAGS
from reconmind.review import service
from reconmind.review.identity import reviewer_identity
from reconmind.ui import data, pipeline

PAGE_DASHBOARD = "1. Import and dashboard"
PAGE_QUEUE = "2. Exception queue"
PAGE_DETAIL = "3. Exception detail and decision"
PAGE_HELD = "4. Held lines and audit"
PAGE_EVAL = "5. Evaluation and cost"
PAGES = (PAGE_DASHBOARD, PAGE_QUEUE, PAGE_DETAIL, PAGE_HELD, PAGE_EVAL)

FLAG_HELP = {
    "UNDETERMINED": "The agent could not decide on a category.",
    "LOW_CONFIDENCE": "The agent was not confident.",
    "NO_SUPPORTING_EVIDENCE": "The answer lists no supporting evidence.",
    "CONTRADICTING_EVIDENCE": "Some evidence argues against the answer.",
    "E01_NO_MATCH_PROPOSED": "E01 was chosen but no match was proposed.",
    "PROPOSED_KEY_NOT_A_CANDIDATE": "The proposed match is not one of the candidates the rules found.",
    "PROPOSED_SET_DOES_NOT_NET": "The proposed documents do not add up to zero.",
    "KEY_ON_NON_E01": "A match was proposed for a category that does not use one.",
    "NETTING_UNCHECKED": "The proposed match could not be checked for netting.",
    "NETTING_UNAVAILABLE": "The netting tool did not answer.",
    "CANDIDATES_UNCHECKED": "The candidate list was not available to check the proposal.",
    "CITATION_NOT_RETRIEVED": "The answer cites a policy document that was not retrieved.",
    "POLICY_UNAVAILABLE": "The policy search did not answer.",
    "POLICY_NOT_FOUND": "The policy documents do not cover this case.",
    "CATALOG_UNAVAILABLE": "The category catalog did not answer.",
    "NO_RULE_HINT_BUT_CLASSIFIED": "The rule engine could not suggest a category, but the agent chose one.",
    "CATEGORY_NOT_SUPPORTED_BY_LINES": "The chosen category does not fit the roles of the lines in this group.",
}
LINE_VIEW = ("document_number", "document_type", "role", "assignment", "amount", "currency", "effective_status",
             "cleared_by", "text", "posting_date")


@dataclass
class Ctx:
    conn: Any
    settings: Any
    root: Path
    reviewer_name: str
    reviewer_source: str


# ---------------------------------------------------------------------------- small helpers
def flash(kind: str, message: str) -> None:
    st.session_state["flash"] = (kind, message)


def open_exception(exception_id: int) -> None:
    """Button callback: jump to the detail screen for one exception."""
    st.session_state["page"] = PAGE_DETAIL
    st.session_state["selected_exception"] = int(exception_id)


def resolve_reviewer(typed: str, default_name: str, default_source: str) -> tuple[str, str]:
    typed = (typed or "").strip()
    if typed and typed != default_name:
        return typed, "typed"
    return default_name, default_source


def _line_rows(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: line.get(key) for key in LINE_VIEW} for line in lines]


def _bar(counts: dict[str, int]) -> None:
    if not counts:
        st.caption("nothing yet")
        return
    try:
        import pandas as pd

        st.bar_chart(pd.DataFrame({"count": list(counts.values())}, index=list(counts.keys())))
    except ImportError:
        st.write(counts)


def _live_ok(ctx: Ctx, key: str) -> bool:
    """With a live model, running the agent spends budget: ask for a tick first."""
    if ctx.settings.llm_mode != "live":
        return True
    return bool(st.checkbox("The model is live: this spends from the OpenAI budget. Go ahead.", key=key))


def _summarise(results: list[tuple[int, str, dict[str, Any]]]) -> str:
    parts = []
    for exception_id, outcome, final in results:
        extra = final.get("category_code") or final.get("error") or ""
        parts.append(f"{exception_id}: {outcome} {extra}".strip())
    return "; ".join(parts) if parts else "nothing to analyse"


# ---------------------------------------------------------------------------- 1. import and dashboard
def page_dashboard(ctx: Ctx) -> None:
    st.header("Import and dashboard")
    d = data.dashboard(ctx.conn)
    columns = st.columns(5)
    columns[0].metric("Open lines", d["lines"].get("OPEN", 0))
    columns[1].metric("Cleared lines", d["lines"].get("CLEARED", 0))
    columns[2].metric("Held lines", d["lines"].get("HELD", 0))
    columns[3].metric("Out of scope", d["lines"].get("OUT_OF_SCOPE", 0))
    columns[4].metric("Waiting for the SME", d["exceptions_by_status"].get("AWAITING_SME", 0))
    st.caption(f"Repeat rows (stored again, flagged, ignored by matching): {d['repeats']}")

    st.subheader("Import a file")
    upload = st.file_uploader("SAP FBL3N export (CSV or Excel)", type=["csv", "xlsx", "xls"], key="upload")
    run_after = st.checkbox("Run the reconciliation after the import", value=True, key="reconcile_after")
    if st.button("Import", key="import_btn", type="primary", disabled=upload is None):
        path = pipeline.save_upload(upload.name, upload.getvalue(), ctx.root)
        code, output = pipeline.import_file(path, ctx.root)
        st.session_state["import_log"] = output
        if code != 0:
            flash("error", f"The import of {path.name} failed. See the log below.")
        else:
            message = f"Imported {path.name}."
            if run_after:
                summary = pipeline.reconcile(ctx.conn)
                message += (f" Reconciliation run {summary.get('run_id', '?')}: {summary.get('rows_cleared', '?')} rows "
                            f"cleared, {summary.get('exceptions_created', '?')} exceptions created.")
            flash("success", message)
        st.rerun()
    if st.button("Run the reconciliation now", key="reconcile_btn"):
        summary = pipeline.reconcile(ctx.conn)
        flash("success", f"Reconciliation run {summary.get('run_id', '?')}: {summary}")
        st.rerun()
    if st.session_state.get("import_log"):
        with st.expander("Import log"):
            st.code(st.session_state["import_log"])

    st.subheader("Where things stand")
    left, middle, right = st.columns(3)
    with left:
        st.caption("Exceptions by status")
        _bar(d["exceptions_by_status"])
    with middle:
        st.caption("Unresolved exceptions by category")
        _bar(d["unresolved_by_category"])
    with right:
        st.caption("Cleared lines by who cleared them")
        _bar(d["cleared_by"])
    st.caption("SOURCE = already cleared in SAP (CLR). RULE_ENGINE = matched by the Python rules. SME = cleared by a person here.")
    batches = data.recent_batches(ctx.conn)
    if batches:
        st.subheader("Recent imports")
        st.dataframe(batches, hide_index=True)


# ---------------------------------------------------------------------------- 2. queue
def page_queue(ctx: Ctx) -> None:
    st.header("Exception queue")
    counts = data.status_counts(ctx.conn)
    shown = ("AWAITING_SME", "NEW", "INFO_REQUESTED", "ERROR")
    for column, status in zip(st.columns(len(shown)), shown, strict=False):
        column.metric(status.replace("_", " ").title(), counts.get(status, 0))
    status = st.selectbox("Show exceptions that are", list(data.STATUS_ORDER), key="queue_status")
    rows = data.queue_rows(ctx.conn, status)
    if not rows:
        st.info(f"No exceptions with status {status}.")
    else:
        st.dataframe(rows, hide_index=True)
        chosen = st.selectbox("Open exception", [r["id"] for r in rows], key="queue_pick")
        st.button("Open", key="open_btn", on_click=open_exception, args=(chosen,))

    new_ids = [r["id"] for r in data.queue_rows(ctx.conn, "NEW")]
    st.subheader("Let the agent analyse new exceptions")
    st.caption("The agent proposes a category and checks it; it never clears anything. You decide on screen 3.")
    if ctx.settings.llm_mode == "mock":
        st.info("The model is in mock mode: a rule-based baseline that mostly follows the rule engine's hint, not an AI.")
    allowed = _live_ok(ctx, "live_ok_queue")
    if st.button(f"Analyse {len(new_ids)} new exception(s)", key="analyse_new_btn", disabled=not new_ids or not allowed):
        with st.spinner("The agent is working..."):
            results = pipeline.analyse(ctx.conn, ctx.settings, new_ids)
        flash("success", "Analysed. " + _summarise(results))
        st.rerun()


# ---------------------------------------------------------------------------- 3. detail and decision
def _decide(ctx: Ctx, action: str, exception_id: int, text: str = "") -> None:
    name, source = ctx.reviewer_name, ctx.reviewer_source
    try:
        if action == "approve":
            result = service.approve(ctx.conn, exception_id, name, text, source)
            message = f"Exception {exception_id} approved."
            if result.cleared_transaction_ids:
                message += (f" Cleared {len(result.cleared_transaction_ids)} lines in match group {result.match_group_id}"
                            " (cleared by SME).")
            if result.resolved_exception_ids:
                message += f" Also resolved exception(s) {result.resolved_exception_ids}."
            flash("success", message)
        elif action == "reject":
            service.reject(ctx.conn, exception_id, name, text, source)
            flash("success", f"Exception {exception_id} rejected. Its lines stay open; clear them outside and a later "
                             "batch with CLR will mark them as cleared in the source.")
        else:  # more information
            round_no = service.request_info(ctx.conn, exception_id, name, text, source)
            with st.spinner("The agent is looking again..."):
                results = pipeline.analyse(ctx.conn, ctx.settings, [exception_id])
            flash("success", f"Round {round_no} of {service.MAX_INFO_ROUNDS}. " + _summarise(results))
    except service.DecisionError as exc:  # includes StaleApproval
        flash("error", str(exc))
    except Exception as exc:  # noqa: BLE001
        flash("error", f"Unexpected error: {type(exc).__name__}: {exc}")
    st.rerun()


def _decision_panel(ctx: Ctx, detail: dict[str, Any]) -> None:
    exc = detail["exception"]
    exception_id = exc["id"]
    status = exc["status"]
    st.subheader("Decision")
    if status in ("NEW", "ERROR", "INFO_REQUESTED"):
        st.info(f"Status {status}: the agent has not produced an answer to decide on yet.")
        allowed = _live_ok(ctx, f"live_ok_detail_{exception_id}")
        if st.button("Run the agent now", key=f"run_agent_{exception_id}", disabled=not allowed):
            with st.spinner("The agent is working..."):
                results = pipeline.analyse(ctx.conn, ctx.settings, [exception_id])
            flash("success", _summarise(results))
            st.rerun()
        return
    if status != "AWAITING_SME":
        st.success(f"This exception is {status}" + (f": {exc['close_reason']}" if exc.get("close_reason") else "."))
        return

    preview = detail["preview"]
    if preview is not None:
        if preview["ok"]:
            st.success(f"Approving will clear {len(preview['lines'])} lines together (total {preview['total']}), "
                       "cleared by SME. This cannot be undone.")
        else:
            st.error(f"Approving would clear nothing: {preview['reason']}. Approve is refused and the exception goes back "
                     "for a new analysis; or reject it.")
    elif exc.get("category_code") == "E01":
        st.warning("E01 without a valid proposed match: approving records the category only and clears nothing.")

    st.caption(f"Deciding as {ctx.reviewer_name} ({ctx.reviewer_source}). Change the name in the sidebar.")
    comment = st.text_input("Comment (optional)", key=f"comment_{exception_id}")
    will_clear = bool(preview and preview["ok"])
    left, right = st.columns(2)
    if left.button("Approve and clear" if will_clear else "Approve", key=f"approve_{exception_id}", type="primary"):
        _decide(ctx, "approve", exception_id, comment)
    if right.button("Reject", key=f"reject_{exception_id}"):
        _decide(ctx, "reject", exception_id, comment)

    st.markdown("**Request more information**")
    used = exc["loop_count"]
    st.caption(f"Rounds used: {used} of {service.MAX_INFO_ROUNDS}. The agent looks again with your instruction.")
    instruction = st.text_area("Instruction for the agent", key=f"instruction_{exception_id}")
    allowed = _live_ok(ctx, f"live_ok_info_{exception_id}")
    if st.button("Ask the agent again", key=f"info_{exception_id}",
                 disabled=used >= service.MAX_INFO_ROUNDS or not allowed):
        _decide(ctx, "info", exception_id, instruction)


def page_detail(ctx: Ctx) -> None:
    st.header("Exception detail and decision")
    if "selected_exception" not in st.session_state:
        queue = data.queue_rows(ctx.conn, "AWAITING_SME")
        st.session_state["selected_exception"] = queue[0]["id"] if queue else 1
    st.number_input("Exception id", min_value=1, step=1, key="selected_exception")
    detail = data.exception_detail(ctx.conn, int(st.session_state["selected_exception"]))
    if detail is None:
        st.warning("There is no exception with that id.")
        return
    exc, evidence = detail["exception"], detail["evidence"]
    st.markdown(f"**{exc['group_key']}**  |  status **{exc['status']}**  |  rule reason **{exc['rule_reason']}**")
    if detail["reason_help"]:
        st.caption(detail["reason_help"])

    columns = st.columns(4)
    columns[0].metric("Category", exc.get("category_code") or exc.get("suggested_category") or "-")
    columns[1].metric("Confidence", exc["confidence"] if exc.get("confidence") is not None else "-")
    columns[2].metric("Triage score", exc["final_score"] if exc.get("final_score") is not None else "-")
    columns[3].metric("Rounds used", f"{exc['loop_count']} of {service.MAX_INFO_ROUNDS}")
    for flag in evidence.get("flags") or []:
        text = f"{flag}: {FLAG_HELP.get(flag, '')}"
        (st.error if flag in HARD_FLAGS else st.warning)(text)

    st.subheader("Lines of this exception")
    st.dataframe(_line_rows(detail["lines"]), hide_index=True)

    if exc.get("proposed_group_key"):
        st.subheader("Proposed match")
        st.markdown(f"The agent proposes it belongs with **{exc['proposed_group_key']}**.")
        if detail["twin"]:
            st.caption(f"That group is exception {detail['twin']['id']} ({detail['twin']['status']}).")
        st.dataframe(_line_rows(detail["candidate_lines"]), hide_index=True)
        netting = (evidence.get("netting") or {}).get(exc["proposed_group_key"])
        if netting:
            verdict = "add up to zero" if netting.get("valid") else "do NOT add up to zero"
            st.markdown(f"Netting check: the two sides **{verdict}** (total {netting.get('total')} {netting.get('currency')}).")
            st.caption("Netting only proves the arithmetic. It does not prove that the documents belong together.")

    with st.expander("Why the agent decided this", expanded=True):
        st.write(exc.get("rationale") or "No analysis yet.")
        for item in evidence.get("evidence") or []:
            st.markdown(f"- **{'For' if item.get('supports') else 'Against'}**: {item.get('fact')}")
        if evidence.get("policy_sources"):
            st.caption("Policy documents retrieved: " + ", ".join(evidence["policy_sources"]))
        if evidence.get("cited_sources"):
            st.caption("Cited by the agent: " + ", ".join(evidence["cited_sources"]))
        if exc.get("sme_instruction"):
            st.caption(f"Latest instruction from the SME: {exc['sme_instruction']}")

    _decision_panel(ctx, detail)

    if detail["decisions"]:
        st.subheader("Decisions so far")
        st.dataframe(detail["decisions"], hide_index=True)
    with st.expander("Audit trail of this exception"):
        st.dataframe(detail["audit"], hide_index=True)


# ---------------------------------------------------------------------------- 4. held lines and audit
HELD_HELP = {
    "RELEASE_OPEN": "Release as open: the line joins the next reconciliation.",
    "MARK_CLEARED": "Mark cleared: the line is closed, cleared by SME.",
    "KEEP_HELD": "Keep held: record that you looked at it; nothing changes.",
}


def page_held(ctx: Ctx) -> None:
    st.header("Held lines and audit")
    tab_held, tab_audit, tab_history = st.tabs(["Held lines", "Audit trail", "Line history"])

    with tab_held:
        held = data.held_lines(ctx.conn)
        st.caption("Held lines came with a Reason Code other than blank or CLR. They wait for an SME decision.")
        if not held:
            st.info("No held lines.")
        else:
            st.dataframe(held, hide_index=True)
            transaction_id = st.selectbox("Line", [h["id"] for h in held], key="held_pick")
            decision = st.radio("Decision", list(service.HELD_DECISIONS), key="held_decision",
                                format_func=lambda d: HELD_HELP[d])
            comment = st.text_input("Comment (optional)", key="held_comment")
            if st.button("Apply decision", key="held_apply", type="primary"):
                try:
                    service.held_decision(ctx.conn, int(transaction_id), decision, ctx.reviewer_name, comment,
                                          ctx.reviewer_source)
                    flash("success", f"{decision} recorded for line {transaction_id}.")
                except service.DecisionError as exc:
                    flash("error", str(exc))
                st.rerun()

    with tab_audit:
        types = ["(all)"] + data.event_types(ctx.conn)
        event = st.selectbox("Event type", types, key="audit_type")
        correlation = st.text_input("Correlation id (optional)", key="audit_corr")
        limit = st.number_input("Rows", min_value=10, max_value=1000, value=100, step=10, key="audit_limit")
        events = data.audit_events(ctx.conn, None if event == "(all)" else event, correlation or None, int(limit))
        st.caption("The audit log is append-only: the database refuses updates and deletes.")
        st.dataframe(events, hide_index=True) if events else st.info("No events match.")

    with tab_history:
        query = st.text_input("Transaction id or document number", key="history_query")
        lines = data.find_lines(ctx.conn, query)
        if query and not lines:
            st.info("No line found.")
        for line in lines:
            st.markdown(f"**Line {line['id']}**: document {line['document_number']} ({line['document_type']}), "
                        f"{line['amount']} {line['currency']}, now {line['effective_status']}"
                        + (f" by {line['cleared_by']}" if line["cleared_by"] else ""))
            history = data.line_history(ctx.conn, int(line["id"]))
            st.dataframe(history["status_history"], hide_index=True)
            if history["decisions"]:
                st.caption("Decisions on this held line")
                st.dataframe(history["decisions"], hide_index=True)


# ---------------------------------------------------------------------------- 5. evaluation and cost
def page_eval(ctx: Ctx) -> None:
    st.header("Evaluation and cost")
    st.caption("Hard cases are built so that the right answer is not simply the rule engine's hint. The baseline set is the "
               "sample exceptions, where the expected answer is the rule engine's own hint, so it mostly shows that the "
               "agent follows the rules.")
    app_usd = data.live_spend(ctx.conn)["usd"]
    eval_usd = data.eval_spend(ctx.root) if ctx.root else 0.0
    budget = float(ctx.settings.llm_budget_usd or 0)
    columns = st.columns(4)
    columns[0].metric("Spent by the app (live)", f"${app_usd:.4f}")
    columns[1].metric("Spent by evaluation runs", f"${eval_usd:.4f}")
    columns[2].metric("Budget", f"${budget:.2f}")
    columns[3].metric("Left", f"${max(0.0, budget - app_usd - eval_usd):.4f}")
    results = data.eval_results(ctx.root) if ctx.root else {}
    if not results:
        st.info("No evaluation has been run yet. Run one in a terminal:")
        st.code("python scripts/run_eval.py --mode mock\npython scripts/run_eval.py --mode live --yes")
        return
    for mode in ("mock", "live"):
        result = results.get(mode)
        if not result:
            continue
        summary = result["summary"]
        st.subheader(f"{mode.title()} model")
        cols = st.columns(4)
        cols[0].metric("Hard cases right", f"{summary['hard']['ok']} of {summary['hard']['total']}")
        cols[1].metric("Baseline right", f"{summary['baseline']['ok']} of {summary['baseline']['total']}")
        cols[2].metric("Valid answers", f"{summary['valid_outputs']['ok']} of {summary['valid_outputs']['total']}")
        cols[3].metric("Cost of this run", f"${summary['cost_usd']:.4f}")
        st.caption(f"Model: {result.get('model')}   |   prompt {result.get('prompt_version') or 'unknown'}"
                   f"   |   run {result.get('created_at')}" + ("   |   partial run" if result.get("partial") else ""))
        if mode == "mock":
            st.caption("The mock is a rule-based baseline, not an AI. It shows what the rules alone would answer.")
    st.subheader("Hard cases side by side")
    st.dataframe(data.eval_compare(results), hide_index=True)
    tags = data.eval_tags(results)
    if tags:
        st.subheader("Accuracy by kind of case")
        st.dataframe(tags, hide_index=True)
    for mode in ("mock", "live"):
        wrong = [i for i in (results.get(mode) or {}).get("items", []) if not i.get("ok")]
        if wrong:
            with st.expander(f"Wrong or missing answers ({mode}): {len(wrong)}"):
                st.dataframe([{
                    "set": i["set"], "case": i.get("case"), "exception": i.get("exception_id"),
                    "expected": i["expected_category"], "answered": i.get("answer_category"),
                    "flags": ", ".join(i.get("flags") or []), "problems": "; ".join(i.get("problems") or []),
                    "the model's reasoning": (i.get("rationale") or "")[:300],
                } for i in wrong], hide_index=True)


PAGE_FUNCTIONS = {PAGE_DASHBOARD: page_dashboard, PAGE_QUEUE: page_queue, PAGE_DETAIL: page_detail, PAGE_HELD: page_held,
                  PAGE_EVAL: page_eval}


# ---------------------------------------------------------------------------- entry point
def main(root: Path) -> None:
    from reconmind.db.connection import connect
    from reconmind.settings import SettingsError, get_settings

    st.set_page_config(page_title="ReconMind AI", layout="wide")
    try:
        settings = get_settings()
    except SettingsError as exc:
        st.error(f"The settings are not valid: {exc}")
        st.stop()
        return
    conn = connect(settings.db_path)
    try:
        default_name, default_source = reviewer_identity()
        if "reviewer_name" not in st.session_state:
            st.session_state["reviewer_name"] = default_name
        if "page" not in st.session_state:
            st.session_state["page"] = PAGE_DASHBOARD

        st.sidebar.title("ReconMind AI")
        st.sidebar.radio("Screen", list(PAGES), key="page")
        typed = st.sidebar.text_input("Reviewer name", key="reviewer_name")
        name, source = resolve_reviewer(typed, default_name, default_source)
        st.sidebar.caption(f"Decisions are recorded as {name} ({source}).")
        st.sidebar.divider()
        st.sidebar.caption(f"Model mode: {settings.llm_mode}   |   MCP mode: {settings.mcp_mode}")
        spend = data.live_spend(conn)
        eval_usd = data.eval_spend(root)
        budget = float(settings.llm_budget_usd or 0)
        st.sidebar.caption(f"Live model spend: ${spend['usd']:.4f} app + ${eval_usd:.4f} evaluation, of ${budget:.2f}")
        if budget > 0:
            st.sidebar.progress(min(1.0, (spend["usd"] + eval_usd) / budget))
        if settings.llm_mode == "mock":
            st.sidebar.info("Mock model: a rule-based baseline, not an AI.")

        flash_message = st.session_state.pop("flash", None)
        if flash_message:
            getattr(st, flash_message[0], st.info)(flash_message[1])
        ctx = Ctx(conn, settings, root, name, source)
        PAGE_FUNCTIONS[st.session_state["page"]](ctx)
    finally:
        conn.close()
