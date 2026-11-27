"""Tests for reconmind.logging_setup: correlation IDs, redaction and idempotent setup."""

import logging

import pytest

from reconmind.logging_setup import (
    LOG_FILE_NAME,
    configure_logging,
    correlation_scope,
    get_correlation_id,
    redact,
    reset_logging,
)


def _owned_handlers():
    return [h for h in logging.getLogger().handlers if getattr(h, "_reconmind_owned", False)]


def _read_log(log_dir):
    for handler in logging.getLogger().handlers:
        handler.flush()
    return (log_dir / LOG_FILE_NAME).read_text(encoding="utf-8")


def test_log_line_contains_logger_name_and_correlation_id(tmp_path):
    configure_logging(level="INFO", log_dir=tmp_path, to_file=True, console=False)
    try:
        with correlation_scope("case-001"):
            logging.getLogger("reconmind.demo").info("matched %s groups", 3)
        text = _read_log(tmp_path)
    finally:
        reset_logging()
    assert "cid=case-001" in text
    assert "reconmind.demo" in text
    assert "matched 3 groups" in text


def test_outside_a_scope_the_correlation_id_is_a_dash(tmp_path):
    configure_logging(level="INFO", log_dir=tmp_path, to_file=True, console=False)
    try:
        logging.getLogger("reconmind.demo").info("no scope here")
        text = _read_log(tmp_path)
    finally:
        reset_logging()
    assert "cid=-" in text


def test_configure_twice_does_not_duplicate_handlers(tmp_path):
    try:
        configure_logging(level="INFO", log_dir=tmp_path, to_file=True, console=False)
        configure_logging(level="INFO", log_dir=tmp_path, to_file=True, console=False)
        assert len(_owned_handlers()) == 1
    finally:
        reset_logging()
    assert _owned_handlers() == []


def test_secrets_are_masked_in_the_log_file(tmp_path):
    configure_logging(level="INFO", log_dir=tmp_path, to_file=True, console=False)
    try:
        logging.getLogger("reconmind.demo").info(
            "key=%s header=Authorization: Bearer abcdef1234567890", "sk-abcdefgh12345678"
        )
        text = _read_log(tmp_path)
    finally:
        reset_logging()
    assert "sk-abcdefgh12345678" not in text
    assert "abcdef1234567890" not in text
    assert "sk-***" in text


def test_redact_leaves_normal_text_unchanged():
    assert redact("Document 1900001234 netted to 0.00") == "Document 1900001234 netted to 0.00"


def test_correlation_scope_restores_the_previous_value():
    assert get_correlation_id() == "-"
    with correlation_scope("outer"):
        with correlation_scope("inner"):
            assert get_correlation_id() == "inner"
        assert get_correlation_id() == "outer"
    assert get_correlation_id() == "-"


def test_scope_without_argument_creates_an_id():
    with correlation_scope() as generated:
        assert generated and generated != "-"
        assert get_correlation_id() == generated


def test_unknown_level_and_missing_log_dir_are_rejected(tmp_path):
    with pytest.raises(ValueError):
        configure_logging(level="LOUD", log_dir=tmp_path)
    with pytest.raises(ValueError):
        configure_logging(level="INFO", log_dir=None, to_file=True)
