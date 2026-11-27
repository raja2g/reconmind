"""Tests for reconmind.settings: defaults, validation, precedence and secret safety."""

import pytest

from reconmind.settings import SettingsError, load_settings


def test_defaults_run_without_any_secret(tmp_path):
    settings = load_settings(env={"BASE_DIR": str(tmp_path)})
    base = tmp_path.resolve()
    assert settings.app_env == "dev"
    assert settings.llm_mode == "mock"
    assert settings.mcp_mode == "local"
    assert settings.log_level == "INFO"
    assert settings.db_path == base / "data" / "reconmind.db"
    assert settings.log_dir == base / "logs"


def test_all_invalid_values_are_reported_together(tmp_path):
    env = {
        "BASE_DIR": str(tmp_path),
        "APP_ENV": "staging",
        "LOG_LEVEL": "LOUD",
        "LLM_BUDGET_USD": "abc",
    }
    with pytest.raises(SettingsError) as excinfo:
        load_settings(env=env)
    joined = " ".join(excinfo.value.problems)
    assert len(excinfo.value.problems) == 3
    assert "APP_ENV" in joined and "LOG_LEVEL" in joined and "LLM_BUDGET_USD" in joined


def test_budget_must_be_positive(tmp_path):
    with pytest.raises(SettingsError) as excinfo:
        load_settings(env={"BASE_DIR": str(tmp_path), "LLM_BUDGET_USD": "0"})
    assert "LLM_BUDGET_USD" in " ".join(excinfo.value.problems)


def test_live_mode_requires_model_and_key(tmp_path):
    with pytest.raises(SettingsError) as excinfo:
        load_settings(env={"BASE_DIR": str(tmp_path), "LLM_MODE": "live"})
    joined = " ".join(excinfo.value.problems)
    assert "LLM_MODEL" in joined and "OPENAI_API_KEY" in joined


def test_remote_mcp_requires_url_and_token(tmp_path):
    with pytest.raises(SettingsError) as excinfo:
        load_settings(env={"BASE_DIR": str(tmp_path), "MCP_MODE": "remote"})
    joined = " ".join(excinfo.value.problems)
    assert "MCP_URL" in joined and "MCP_TOKEN" in joined


def test_secret_never_appears_in_repr_or_describe(tmp_path):
    key = "sk-test-1234567890abcdef"
    settings = load_settings(
        env={
            "BASE_DIR": str(tmp_path),
            "LLM_MODE": "live",
            "LLM_MODEL": "some-model",
            "OPENAI_API_KEY": key,
        }
    )
    assert key not in repr(settings)
    assert key not in str(settings.describe())
    assert settings.describe()["openai_api_key"] == "set"
    assert settings.openai_api_key.reveal() == key


def test_process_env_overrides_dotenv_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LOG_LEVEL=DEBUG\nAPP_ENV=test\n", encoding="utf-8")
    settings = load_settings(
        env={"BASE_DIR": str(tmp_path), "LOG_LEVEL": "ERROR"},
        env_file=env_file,
    )
    assert settings.log_level == "ERROR"  # process environment wins
    assert settings.app_env == "test"  # taken from the file


def test_boolean_words_are_understood(tmp_path):
    for word, expected in [("true", True), ("YES", True), ("0", False), ("off", False)]:
        settings = load_settings(env={"BASE_DIR": str(tmp_path), "LOG_TO_FILE": word})
        assert settings.log_to_file is expected
    with pytest.raises(SettingsError):
        load_settings(env={"BASE_DIR": str(tmp_path), "LOG_TO_FILE": "maybe"})
