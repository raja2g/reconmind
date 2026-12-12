"""Application settings loaded from environment variables and an optional .env file.

Purpose:
    One place that answers "how is this app configured?". Every other module asks
    this module for settings instead of reading os.environ itself.

Concepts used (good interview topics):
    * Twelve-factor configuration: config lives in the environment, not in code.
    * Secrets handling: API keys are wrapped in ``Secret`` so they never reach logs.
    * Fail fast: all problems are reported together at startup, not later at 2 a.m.
    * Dependency injection for tests: ``load_settings`` accepts a plain dict.

Finance example:
    LLM_BUDGET_USD is a hard spending cap. If it were hard-coded in the agent, nobody
    could change it without editing code, and tests could not set it to 0.01.

Used by:
    ``reconmind.__main__`` now; the database, LLM client, agent and MCP client later.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

logger = logging.getLogger(__name__)

APP_ENVS = ("dev", "test", "prod")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LLM_MODES = ("live", "replay", "mock")
MCP_MODES = ('auto', 'local', 'remote')

_TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
_FALSE_WORDS = frozenset({"0", "false", "no", "off"})


class SettingsError(ValueError):
    """Raised when one or more settings are missing or invalid.

    Attributes:
        problems: One human-readable message per problem found.
    """

    def __init__(self, problems: list[str]) -> None:
        """Store the problems and build a single readable message.

        Args:
            problems: List of messages, one per invalid or missing setting.
        """
        self.problems = problems
        super().__init__("Invalid settings: " + "; ".join(problems))


class Secret:
    """Wrap a sensitive string so it is not printed or logged by accident.

    ``repr`` and ``str`` always show masked text. The real value is only available
    through ``reveal()``, so a leak needs a deliberate call that is easy to spot in
    code review.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        """Hold the secret value.

        Args:
            value: The sensitive text, for example an API key. May be empty.
        """
        self._value = value

    def reveal(self) -> str:
        """Return the real secret value. Call only where it is truly needed."""
        return self._value

    def __bool__(self) -> bool:
        """Return True when a non-empty secret is set."""
        return bool(self._value)

    def __repr__(self) -> str:
        """Return masked text, never the value."""
        return "Secret('***')" if self._value else "Secret('')"

    __str__ = __repr__


@dataclass(frozen=True)
class Settings:
    """Immutable, validated application settings.

    ``frozen=True`` means no code can change a setting after startup, which removes
    a whole class of "who changed the threshold?" bugs.
    """

    app_env: str
    log_level: str
    log_to_file: bool
    base_dir: Path
    data_dir: Path
    db_path: Path
    log_dir: Path
    llm_provider: str
    llm_model: str
    llm_mode: str
    llm_budget_usd: float
    openai_api_key: Secret
    mcp_mode: str
    mcp_url: str
    mcp_token: Secret

    def describe(self) -> dict[str, object]:
        """Return a log-safe dictionary of the settings.

        Secrets are shown only as "set" or "not set".

        Returns:
            Mapping of setting name to a printable value.
        """
        view: dict[str, object] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, Secret):
                view[item.name] = "set" if value else "not set"
            elif isinstance(value, Path):
                view[item.name] = str(value)
            else:
                view[item.name] = value
        return view


def load_settings(
    env: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> Settings:
    """Read, validate and return the application settings.

    Precedence, highest first: process environment (or the ``env`` argument), then
    the .env file, then built-in defaults.

    Args:
        env: Variables to use instead of the real process environment. Tests pass a
            dict here so they never depend on the machine they run on. When given,
            the .env file is read only if ``env_file`` is also given.
        env_file: Path of a .env file. When ``env`` is None and this is None, the
            file ".env" in the current folder is used if it exists.

    Returns:
        A validated, immutable ``Settings`` object.

    Raises:
        SettingsError: If any value is invalid or a required value is missing.
            The error lists every problem, not just the first.
    """
    using_process_env = env is None
    environ: Mapping[str, str] = os.environ if env is None else env
    if env_file is None and using_process_env:
        env_file = Path(".env")

    file_values: dict[str, str] = {}
    if env_file is not None and env_file.is_file():
        file_values = {k: v for k, v in dotenv_values(env_file).items() if v is not None}
        logger.debug("Read %d values from %s", len(file_values), env_file)
    merged = {**file_values, **environ}

    problems: list[str] = []

    def text(name: str, default: str = "") -> str:
        return str(merged.get(name, default)).strip()

    def choice(name: str, default: str, allowed: tuple[str, ...], upper: bool = False) -> str:
        value = text(name, default)
        value = value.upper() if upper else value.lower()
        if value not in allowed:
            problems.append(f"{name} must be one of {list(allowed)}, got {value!r}")
        return value

    def flag(name: str, default: bool) -> bool:
        raw = text(name, "true" if default else "false").lower()
        if raw in _TRUE_WORDS:
            return True
        if raw in _FALSE_WORDS:
            return False
        problems.append(f"{name} must be true or false, got {raw!r}")
        return default

    def number(name: str, default: float) -> float:
        raw = text(name, str(default))
        try:
            return float(raw)
        except ValueError:
            problems.append(f"{name} must be a number, got {raw!r}")
            return default

    base_dir = Path(text("BASE_DIR") or Path.cwd()).expanduser().resolve()

    def path(name: str, default: Path) -> Path:
        raw = text(name)
        chosen = Path(raw).expanduser() if raw else default
        return chosen if chosen.is_absolute() else base_dir / chosen

    data_dir = path("DATA_DIR", base_dir / "data")

    app_env = choice("APP_ENV", "dev", APP_ENVS)
    log_level = choice("LOG_LEVEL", "INFO", LOG_LEVELS, upper=True)
    log_to_file = flag("LOG_TO_FILE", True)
    db_path = path("DB_PATH", data_dir / "reconmind.db")
    log_dir = path("LOG_DIR", base_dir / "logs")

    llm_provider = text("LLM_PROVIDER", "openai").lower()
    llm_model = text("LLM_MODEL")
    llm_mode = choice("LLM_MODE", "mock", LLM_MODES)
    llm_budget_usd = number("LLM_BUDGET_USD", 4.0)
    openai_api_key = Secret(text("OPENAI_API_KEY"))
    if llm_budget_usd <= 0:
        problems.append("LLM_BUDGET_USD must be greater than 0")
    if llm_mode == "live":
        if not llm_model:
            problems.append("LLM_MODEL is required when LLM_MODE=live")
        if not openai_api_key:
            problems.append("OPENAI_API_KEY is required when LLM_MODE=live")

    mcp_mode = choice("MCP_MODE", "local", MCP_MODES)
    mcp_url = text("MCP_URL")
    mcp_token = Secret(text("MCP_TOKEN"))
    if mcp_mode == "remote":
        if not mcp_url:
            problems.append("MCP_URL is required when MCP_MODE=remote")
        if not mcp_token:
            problems.append("MCP_TOKEN is required when MCP_MODE=remote")

    if problems:
        raise SettingsError(problems)

    settings = Settings(
        app_env=app_env,
        log_level=log_level,
        log_to_file=log_to_file,
        base_dir=base_dir,
        data_dir=data_dir,
        db_path=db_path,
        log_dir=log_dir,
        llm_provider=llm_provider,
        llm_model=llm_model,
        llm_mode=llm_mode,
        llm_budget_usd=llm_budget_usd,
        openai_api_key=openai_api_key,
        mcp_mode=mcp_mode,
        mcp_url=mcp_url,
        mcp_token=mcp_token,
    )
    logger.debug("Settings loaded: %s", settings.describe())
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loading them once.

    ``lru_cache`` makes later calls free. Tests that change the environment should
    call ``get_settings.cache_clear()`` or use ``load_settings`` directly.

    Returns:
        The cached ``Settings`` object.
    """
    return load_settings()
