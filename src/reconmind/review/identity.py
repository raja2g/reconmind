"""Who is making a decision.

The name comes from the operating-system login (Windows user name). For a demo it can be overridden by typing a name
or by setting the RECONMIND_REVIEWER environment variable. The source is recorded next to the name in the audit log.
This identifies the person; it does not authenticate them (anyone at the machine can type any name).
"""
from __future__ import annotations

import getpass
import os

ENV_NAME = "RECONMIND_REVIEWER"


def reviewer_identity(override: str | None = None) -> tuple[str, str]:
    """Return (name, source). Source is 'typed', 'environment', 'os_login' or 'unavailable'."""
    if override and override.strip():
        return override.strip(), "typed"
    from_env = os.environ.get(ENV_NAME, "").strip()
    if from_env:
        return from_env, "environment"
    try:
        return getpass.getuser(), "os_login"
    except Exception:  # noqa: BLE001 - no login name available (rare)
        return "unknown", "unavailable"
