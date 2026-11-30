"""Tests for reconmind.db.seed and reconmind.db.repo using the real config files."""

from pathlib import Path

import pytest

from reconmind.db import repo
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import ConfigError, seed_config

REAL_CONFIG = Path(__file__).resolve().parents[1] / "config"


def _seeded():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, REAL_CONFIG)
    return conn


def _write_config(folder: Path, **overrides: str) -> Path:
    defaults = {
        "matrix.yaml": 'matrix:\n  - {company_code: "1001", gl_account: "1", amount_column: "A"}\n',
        "doctypes.yaml": 'doctypes:\n  - {company_code: "1001", doc_type: "AB", role: "LEASING"}\n',
        "currencies.yaml": 'currencies:\n  - {currency: "EUR", exponent: 2}\n',
        "params.yaml": "params:\n  - {key: loop_cap, value: 2}\n",
        "exception_catalog.yaml": (
            "catalog:\n  - {code: E01, name: n, signals: s, detectable: true, force_sme: false,"
            " default_action: WaitDocs, base_evidence: 0.5}\n"),
        "llm_prices.yaml": "prices:\n  - {model: m, input_per_million: '1', output_per_million: '2'}\n",
    }
    defaults.update(overrides)
    for name, content in defaults.items():
        (folder / name).write_text(content, encoding="utf-8")
    return folder


def test_seed_loads_every_file():
    conn = connect(":memory:")
    init_db(conn)
    counts = seed_config(conn, REAL_CONFIG)
    assert counts == {"matrix": 4, "doctypes": 12, "currencies": 6, "params": 11,
                      "catalog": 10, "llm_prices": 1}


def test_seeding_twice_creates_no_duplicates():
    conn = _seeded()
    seed_config(conn, REAL_CONFIG)
    assert conn.execute("SELECT COUNT(*) FROM config_matrix").fetchone()[0] == 4
    assert conn.execute("SELECT COUNT(*) FROM config_doctype").fetchone()[0] == 12


def test_changing_the_file_updates_the_row(tmp_path):
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, _write_config(tmp_path))
    changed = _write_config(
        tmp_path,
        **{"matrix.yaml": 'matrix:\n  - {company_code: "1001", gl_account: "1", amount_column: "B"}\n'},
    )
    seed_config(conn, changed)
    assert repo.get_scenario(conn, 1001, "1")["amount_column"] == "B"


def test_invalid_role_rejects_everything(tmp_path):
    conn = connect(":memory:")
    init_db(conn)
    bad = _write_config(
        tmp_path,
        **{"doctypes.yaml": 'doctypes:\n  - {company_code: "1001", doc_type: "AB", role: "BOSS"}\n'},
    )
    with pytest.raises(ConfigError):
        seed_config(conn, bad)
    assert conn.execute("SELECT COUNT(*) FROM config_matrix").fetchone()[0] == 0  # rolled back


def test_missing_file_and_missing_key_are_reported(tmp_path):
    conn = connect(":memory:")
    init_db(conn)
    with pytest.raises(ConfigError):
        seed_config(conn, tmp_path)  # no files at all
    bad = _write_config(tmp_path, **{"currencies.yaml": "currencies:\n  - {currency: EUR}\n"})
    with pytest.raises(ConfigError):
        seed_config(conn, bad)


def test_numeric_company_code_in_yaml_is_normalised(tmp_path):
    conn = connect(":memory:")
    init_db(conn)
    cfg = _write_config(
        tmp_path,
        **{"matrix.yaml": "matrix:\n  - {company_code: 4, gl_account: 9, amount_column: A}\n"},
    )
    seed_config(conn, cfg)
    assert repo.get_scenario(conn, "0004", "9") is not None


def test_scenario_lookup_and_out_of_scope():
    conn = _seeded()
    assert repo.get_scenario(conn, "1003", "26001000")["amount_column"] == "Amount in Document Currency"
    assert repo.get_scenario(conn, "9999", "26001000") is None
    assert len(repo.get_active_matrix(conn)) == 4


def test_doctype_roles_mapping():
    conn = _seeded()
    roles = repo.get_doctype_roles(conn)
    assert roles[("1001", "AB")] == "LEASING"
    assert roles[("1003", "WE")] == "GOODSRECEIPT"
    assert ("1001", "ZZ") not in roles


def test_currency_exponent_and_unknown_currency():
    conn = _seeded()
    assert repo.get_currency_exponent(conn, "eur") == 2
    assert repo.get_currency_exponent(conn, "JPY") == 0
    assert repo.get_currency_exponent(conn, "KWD") == 3
    with pytest.raises(repo.ConfigLookupError):
        repo.get_currency_exponent(conn, "XXX")


def test_typed_parameters():
    conn = _seeded()
    assert repo.get_int_param(conn, "netting_max_lines_per_side") == 8
    assert repo.get_float_param(conn, "confidence_threshold") == 0.9
    assert repo.get_bool_param(conn, "require_text_corroboration") is True
    assert repo.get_param(conn, "duplicate_policy") == "flag_and_exclude"
    with pytest.raises(repo.ConfigLookupError):
        repo.get_param(conn, "nope")
    with pytest.raises(repo.ConfigLookupError):
        repo.get_int_param(conn, "prompt_version")


def test_all_currency_exponents_at_once():
    conn = _seeded()
    assert repo.get_currency_exponents(conn) == {
        "EUR": 2, "USD": 2, "INR": 2, "DKK": 2, "JPY": 0, "KWD": 3
    }
    assert repo.get_param(conn, "default_amount_column") == "Amount in Local Currency"
    assert repo.get_param(conn, "date_order") == "dmy"


def test_the_catalog_and_prices_are_seeded_and_validated(tmp_path):
    conn = _seeded()
    rows = {r["code"]: r for r in conn.execute("SELECT * FROM config_exception_catalog")}
    assert sorted(rows) == [f"E{n:02d}" for n in range(1, 11)]
    assert [c for c, r in rows.items() if not r["detectable"]] == ["E04", "E05", "E10"]
    assert all(r["signals"] for r in rows.values())
    price = conn.execute("SELECT * FROM config_llm_prices").fetchone()
    assert (price["model"], price["input_per_million"], price["output_per_million"]) == (
        "gpt-5.4-mini", "0.75", "4.50")

    bad_action = _write_config(tmp_path, **{"exception_catalog.yaml":
        "catalog:\n  - {code: E01, name: n, signals: s, detectable: true, force_sme: false,"
        " default_action: Nope, base_evidence: 0.5}\n"})
    with pytest.raises(ConfigError):
        seed_config(conn, bad_action)
    bad_price = _write_config(tmp_path, **{"llm_prices.yaml":
        "prices:\n  - {model: m, input_per_million: cheap, output_per_million: '2'}\n"})
    with pytest.raises(ConfigError):
        seed_config(conn, bad_price)
