"""Adds retrieved policy text and tool findings to the model input without touching the Day 7 analysis code.

The Day 7 analyze_exception builds its own request. This wrapper sits in front of the LLM client, parses the request's
JSON user message, adds the extra keys (never overwriting an existing one) and passes the request on.
Because the text changes, replay-mode caches recorded before Day 10 will not match; record again.
"""
from __future__ import annotations

import copy
import dataclasses
import json
from typing import Any


class EnrichedLLM:
    def __init__(self, inner: Any, extras: dict[str, Any]):
        self._inner = inner
        self._extras = dict(extras)

    @property
    def mode(self) -> str:
        return self._inner.mode

    def complete(self, request: Any) -> Any:
        return self._inner.complete(self._enrich(request))

    def _enrich(self, request: Any) -> Any:
        if not self._extras:
            return request
        try:
            data = json.loads(request.user)
        except (ValueError, TypeError):
            return request
        if not isinstance(data, dict):
            return request
        for key, value in self._extras.items():
            data.setdefault(key, value)
        user = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if dataclasses.is_dataclass(request):
            return dataclasses.replace(request, user=user)
        clone = copy.copy(request)  # any other class: copy it and set one field (also works if it is frozen)
        object.__setattr__(clone, "user", user)
        return clone
