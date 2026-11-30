"""Tests for reconmind.ai.budget: prices, exact cost arithmetic and the hard spending cap."""

from decimal import Decimal
from pathlib import Path

import pytest

from reconmind.ai.budget import (
    BudgetExceeded,
    BudgetGuard,
    Price,
    PriceNotConfigured,
    estimate_tokens,
    get_price,
)
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config

ROOT = Path(__file__).resolve().parents[1]
PRICE = Price("m", Decimal("0.75"), Decimal("4.50"))


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, "
        "rule_reason, lines_sig) VALUES ('c', 'g', '1001', '1', 'A', 'AMOUNT_DIFF', 's')")
    conn.commit()
    return conn


def _spend(conn, cost, mode="live"):
    conn.execute(
        "INSERT INTO agent_runs (exception_id, llm_mode, cost_usd, outcome) VALUES (1, ?, ?, 'SUCCESS')",
        (mode, cost))
    conn.commit()


def test_cost_is_exact_decimal_arithmetic():
    assert PRICE.cost(1000, 500) == Decimal("0.003000")
    assert PRICE.cost(0, 0) == Decimal("0.000000")
    assert PRICE.cost(2_000_000, 1_000_000) == Decimal("6.000000")


def test_cost_rounds_up_so_the_ledger_never_under_counts():
    assert PRICE.cost(1, 0) == Decimal("0.000001")  # 0.00000075 rounds up


def test_token_estimate_is_generous():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abc") == 1
    assert estimate_tokens("abcd") == 2
    assert estimate_tokens("x" * 3000) == 1000


def test_the_seeded_price_is_read_as_exact_decimals():
    price = get_price(_db(), "gpt-5.4-mini")
    assert price.input_per_million == Decimal("0.75") and price.output_per_million == Decimal("4.50")
    assert price.verified_on == "2026-11-29"


def test_a_model_without_a_price_is_refused():
    with pytest.raises(PriceNotConfigured):
        get_price(_db(), "some-unlisted-model")


def test_spend_counts_live_calls_only():
    conn = _db()
    _spend(conn, 0.5, "live")
    _spend(conn, 0.25, "live")
    _spend(conn, 9.0, "mock")
    _spend(conn, 9.0, "replay")
    assert BudgetGuard(conn, Decimal("4")).spent_usd() == Decimal("0.750000")


def test_a_call_that_fits_is_approved_with_its_worst_case_cost():
    guard = BudgetGuard(_db(), Decimal("4"))
    worst = guard.check(PRICE, "x" * 3000, 4000)  # 1000 tokens in, 4000 out
    assert worst == Decimal("0.018750")


def test_a_call_that_could_cross_the_limit_is_refused():
    conn = _db()
    _spend(conn, 3.99)
    guard = BudgetGuard(conn, Decimal("4"))
    with pytest.raises(BudgetExceeded):
        guard.check(PRICE, "x" * 3000, 4000)  # worst case 0.01875 > 0.01 left


def test_spending_exactly_up_to_the_limit_is_allowed():
    conn = _db()
    guard = BudgetGuard(conn, Decimal("0.018750"))
    assert guard.check(PRICE, "x" * 3000, 4000) == Decimal("0.018750")
    _spend(conn, 0.000001)
    with pytest.raises(BudgetExceeded):
        guard.check(PRICE, "x" * 3000, 4000)


def test_remaining_budget_is_never_negative():
    conn = _db()
    _spend(conn, 5.0)
    guard = BudgetGuard(conn, Decimal("4"))
    assert guard.remaining_usd() == Decimal(0)
    assert BudgetGuard(_db(), Decimal("4")).remaining_usd() == Decimal("4")
