"""Tests for reconmind.synthetic: reproducibility, formats, labels and config consistency."""

import csv
import json
import random
import re
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from openpyxl import load_workbook

from reconmind.synthetic.formats import (
    choose_amount_style,
    choose_date_style,
    format_amount,
    format_date,
)
from reconmind.synthetic.generator import (
    COLUMNS,
    FILE_CSV_01,
    FILE_CSV_02,
    FILE_CSV_03,
    FILE_JSON,
    FILE_XLSX_01,
    classify_source,
    generate_all,
    import_counts,
    row_keys,
)
from reconmind.synthetic.scenarios import IN_SCOPE_PAIRS, build_dataset

CONFIG = Path(__file__).resolve().parents[1] / "config"


def _read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_dataset_shape_and_source_counts_are_stable():
    dataset = build_dataset(42)
    kinds = Counter(classify_source(r) for r in dataset.rows_01)
    assert len(dataset.scenarios) == 26
    assert len(dataset.rows_01) == 65
    assert len(dataset.rows_03) == 13
    assert kinds == {"open": 57, "cleared": 2, "held": 2, "out_of_scope": 4}


def test_scenario_ids_are_unique_and_every_scenario_has_an_outcome():
    dataset = build_dataset(42)
    ids = [s.scenario_id for s in dataset.scenarios]
    assert len(ids) == len(set(ids))
    assert all(s.outcomes for s in dataset.scenarios)
    all_docs = {r.doc_no for r in dataset.rows_01}
    for scenario in dataset.scenarios:
        for outcome in scenario.outcomes:
            assert set(outcome["documents"]) <= all_docs


def test_every_row_belongs_to_exactly_one_scenario():
    dataset = build_dataset(42)
    per_scenario = sum(len(s.rows) for s in dataset.scenarios)
    assert per_scenario == len(dataset.rows_01)


def test_rows_agree_with_the_seeded_config():
    matrix = yaml.safe_load((CONFIG / "matrix.yaml").read_text(encoding="utf-8"))["matrix"]
    config_pairs = {(str(m["company_code"]), str(m["gl_account"])) for m in matrix}
    assert config_pairs == set(IN_SCOPE_PAIRS)

    doctypes = yaml.safe_load((CONFIG / "doctypes.yaml").read_text(encoding="utf-8"))["doctypes"]
    configured = {(str(d["company_code"]), d["doc_type"]) for d in doctypes}
    dataset = build_dataset(42)
    for row in dataset.rows_01 + dataset.rows_03:
        if classify_source(row) == "out_of_scope":
            continue
        if row.doc_type == "ZZ":  # deliberately unconfigured scenario
            assert (row.company_code, row.doc_type) not in configured
        else:
            assert (row.company_code, row.doc_type) in configured


def test_same_seed_gives_identical_csv_and_labels(tmp_path):
    first = generate_all(tmp_path / "a", seed=42)
    second = generate_all(tmp_path / "b", seed=42)
    for name in (FILE_CSV_01, FILE_CSV_02, FILE_CSV_03, FILE_JSON):
        assert first[name].read_bytes() == second[name].read_bytes()


def test_different_seed_changes_the_formatting(tmp_path):
    first = generate_all(tmp_path / "a", seed=42)
    other = generate_all(tmp_path / "b", seed=43)
    assert first[FILE_CSV_01].read_bytes() != other[FILE_CSV_01].read_bytes()


def test_sample_02_is_a_byte_identical_copy_of_sample_01(tmp_path):
    paths = generate_all(tmp_path)
    assert paths[FILE_CSV_01].read_bytes() == paths[FILE_CSV_02].read_bytes()


def test_csv_has_the_expected_columns_and_row_count(tmp_path):
    paths = generate_all(tmp_path)
    rows = _read_csv(paths[FILE_CSV_01])
    assert list(rows[0].keys()) == COLUMNS
    assert len(rows) == 65
    assert len(_read_csv(paths[FILE_CSV_03])) == 13


def test_csv_dates_are_unambiguous_and_amounts_use_several_styles(tmp_path):
    dataset = build_dataset(42)
    by_doc_line = {}
    for r in dataset.rows_01:
        by_doc_line.setdefault((r.doc_no, r.doc_type), r.posting_date)
    paths = generate_all(tmp_path)
    styles = set()
    for line in _read_csv(paths[FILE_CSV_01]):
        expected = by_doc_line[(line["Document Number"], line["Document Type"])]
        text = line["Posting Date"]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            styles.add("iso")
            assert date.fromisoformat(text) == expected
        else:
            a, b, year = (int(x) for x in text.split("/"))
            assert year == expected.year
            assert max(a, b) > 12  # only one reading is possible
            if a == expected.day and b == expected.month:
                styles.add("dmy")
            else:
                assert (a, b) == (expected.month, expected.day)
                styles.add("mdy")
    assert styles == {"iso", "dmy", "mdy"}
    amounts = [x["Amount in Document Currency"] for x in _read_csv(paths[FILE_CSV_01])]
    assert any(a.endswith("-") for a in amounts)  # SAP trailing minus
    assert any("," in a for a in amounts)


def test_xlsx_has_the_same_content_as_the_csv(tmp_path):
    dataset = build_dataset(42)
    paths = generate_all(tmp_path)
    sheet = load_workbook(paths[FILE_XLSX_01])["Dump"]
    rows = list(sheet.iter_rows(values_only=True))
    assert list(rows[0]) == COLUMNS
    assert len(rows) - 1 == len(dataset.rows_01)
    doc_numbers = Counter(str(r[2]) for r in rows[1:])
    assert doc_numbers == Counter(r.doc_no for r in dataset.rows_01)
    kinds = {type(r[4]).__name__ for r in rows[1:]}
    assert "str" in kinds and ("datetime" in kinds or "date" in kinds)  # mixed date cells
    assert any(isinstance(r[8], float) for r in rows[1:])  # numeric amount cells


def test_format_amount_covers_each_style_and_zero_decimals():
    value = Decimal("-1234.5")
    assert format_amount(value, 2, "uk") == "-1,234.50"
    assert format_amount(value, 2, "plain") == "-1234.50"
    assert format_amount(value, 2, "trailing_minus") == "1,234.50-"
    assert format_amount(value, 2, "number") == -1234.5
    assert format_amount(Decimal("1250000"), 0, "uk") == "1,250,000"
    assert format_amount(Decimal("-80000"), 0, "trailing_minus") == "80,000-"
    with pytest.raises(ValueError):
        format_amount(value, 2, "euro")


def test_format_date_and_style_guards():
    day = date(2026, 3, 5)
    assert format_date(day, "iso") == "2026-03-05"
    assert format_date(day, "dmy_slash") == "5/3/2026"
    assert format_date(day, "mdy_slash") == "3/5/2026"
    assert format_date(day, "excel") == day
    rng = random.Random("t")
    for _ in range(50):
        assert choose_date_style(rng, day, allow_excel=False) == "iso"  # day 5 is ambiguous
        assert choose_amount_style(rng, Decimal("10"), allow_number=False) != "trailing_minus"
    with pytest.raises(ValueError):
        format_date(day, "klingon")


def test_expected_import_counts_for_each_file(tmp_path):
    paths = generate_all(tmp_path)
    expected = json.loads(paths[FILE_JSON].read_text(encoding="utf-8"))
    sample1 = expected["files"][FILE_CSV_01]
    assert sample1["fresh_database"] == {
        "rows_read": 65, "rows_new": 65, "rows_repeat": 0,
        "source_open": 57, "source_cleared": 2, "source_held": 2, "out_of_scope": 4,
    }
    assert sample1["after_sample_01"]["rows_repeat"] == 65
    assert expected["files"][FILE_CSV_02]["after_sample_01"]["rows_new"] == 0
    third = expected["files"][FILE_CSV_03]["after_sample_01"]
    assert (third["rows_read"], third["rows_repeat"], third["rows_new"]) == (13, 8, 5)


def test_identical_lines_in_one_file_get_distinct_keys():
    dataset = build_dataset(42)
    scenario = next(s for s in dataset.scenarios if s.name == "identical_lines_in_document")
    keys = row_keys(scenario.rows)
    assert len(keys) == len(set(keys)) == 3
    assert import_counts(scenario.rows, set())["rows_repeat"] == 0


def test_document_currency_decoy_is_not_offsetting():
    dataset = build_dataset(42)
    scenario = next(s for s in dataset.scenarios if s.name == "document_currency_column")
    ab, inv = scenario.rows
    assert ab.amount + inv.amount == 0  # the configured column nets to zero
    assert ab.local_amount + inv.local_amount != 0  # the local column does not


def test_followup_outcomes_reference_known_scenarios_and_documents():
    dataset = build_dataset(42)
    known = {s.name for s in dataset.scenarios} | {"new_exact_match", "new_missing_invoice"}
    docs_03 = {r.doc_no for r in dataset.rows_03}
    for outcome in dataset.followups:
        assert outcome["scenario"] in known
        assert docs_03 & set(outcome["documents"])


def test_repeated_rows_in_sample_03_match_sample_01_keys():
    dataset = build_dataset(42)
    keys_01 = set(row_keys(dataset.rows_01))
    repeats = [k for k in row_keys(dataset.rows_03) if k in keys_01]
    assert len(repeats) == 8


def test_prompt_injection_scenario_is_labelled():
    dataset = build_dataset(42)
    scenario = next(s for s in dataset.scenarios if s.name == "prompt_injection_text")
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in scenario.rows[0].text
    assert scenario.outcomes[0]["injection_test"] is True
    assert scenario.outcomes[0]["suggested_category"] == "E03"


def test_committed_samples_are_up_to_date(tmp_path):
    committed = Path(__file__).resolve().parents[1] / "data" / "samples"
    fresh = generate_all(tmp_path, seed=42)
    for name in (FILE_CSV_01, FILE_CSV_02, FILE_CSV_03, FILE_JSON):
        assert (committed / name).read_bytes().replace(b"\r\n", b"\n") == fresh[name].read_bytes().replace(b"\r\n", b"\n"), (
            f"{name} is out of date: run python scripts/generate_sample_data.py"
        )
