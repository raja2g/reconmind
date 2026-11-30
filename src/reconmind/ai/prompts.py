"""Load versioned prompt files.

Purpose:
    Keep prompts as readable text files in ``ai/prompts/``, one per version, instead of
    long strings inside code. The version label is stored with every LLM call, so any answer
    can be traced to the exact prompt that produced it.

Concepts used:
    * Prompt versioning: changing a prompt means adding ``exception_analysis_v2.md`` and
      raising ``prompt_version`` in the config, never editing history.
    * Prompts as reviewable artefacts: a finance reviewer can read the rules in plain text.

Used by:
    ``reconmind.ai.analyze``.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

PROMPT_DIR = Path(__file__).with_name("prompts")
_VERSION = re.compile(r"^v?(\d+)(?:\.\d+)*$")


def load_exception_prompt(prompt_version: str) -> str:
    """Return the system prompt for a version label such as "v1.0".

    The file is chosen by the major number: "v1.0" and "v1.3" both read
    ``exception_analysis_v1.md``.

    Args:
        prompt_version: Version label from the config.

    Returns:
        The prompt text.

    Raises:
        ValueError: If the label is not like "v1" or "v1.0".
        FileNotFoundError: If no prompt file exists for that major version.
    """
    found = _VERSION.match(prompt_version.strip())
    if not found:
        raise ValueError(f"Prompt version {prompt_version!r} must look like 'v1' or 'v1.0'")
    path = PROMPT_DIR / f"exception_analysis_v{found.group(1)}.md"
    return path.read_text(encoding="utf-8")
