"""The three MCP tools, as plain Python functions.

Purpose:
    All the logic of the server lives here, in ordinary functions that take plain values and
    return plain dictionaries. ``server.py`` only registers them with the MCP library. The
    same functions are called directly when the remote server is unavailable (Day 9), so the
    agent works the same either way.

Tools:
    search_policy_kb      find the policy text that answers a question, with citations, or say
                          that the documents do not cover it
    get_category_catalog  the exception categories E01 to E10 with their signals and comments
    validate_netting      check that a proposed set of documents nets to exactly zero

Concepts used (good interview topics):
    * Least privilege: all three tools are read-only and stateless. None can read the
      transaction database or change anything.
    * Tool descriptions are part of the prompt: a model chooses a tool from its description
      and input schema, so they are written carefully.
    * Input validation at the tool boundary: every argument is checked, and errors are
      returned as clear messages the agent can act on.
    * Exact money again: ``validate_netting`` uses the same integer minor-unit arithmetic as
      the rule engine and refuses amounts with too many decimals.
    * Minimal data: the netting check receives only document numbers, roles, amounts and
      currencies, nothing else from the ledger.

Finance example:
    The agent proposes that lease BMW X3 (-1,200.00) and invoice PO4500123 (+1,200.00) belong
    together. It calls validate_netting with both documents and gets valid=true, total 0.00.

Used by:
    ``reconmind.mcp_server.server`` and, from Day 9, the local fallback client.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from reconmind.mcp_server.config import ServerConfig
from reconmind.mcp_server.embeddings import EmbeddingError
from reconmind.mcp_server.rag import IndexError_, KnowledgeBase
from reconmind.rules.money import decimal_to_minor, minor_to_decimal
from reconmind.rules.netting import match_type_for

logger = logging.getLogger(__name__)

TOP_K_MIN = 1
TOP_K_MAX = 8
QUERY_MAX_CHARS = 500
MAX_LINES = 200
MAX_PER_SIDE_LIMIT = 20
LEASING_ROLE = "LEASING"
ROLES = ("LEASING", "INVOICE", "CREDIT", "ADJUSTMENT", "GOODSRECEIPT")
_CATEGORY_CODE = re.compile(r"^E(0[1-9]|10)$")


class ToolInputError(ValueError):
    """Raised when a tool receives an invalid argument."""


@dataclass
class ToolContext:
    """What the tools need: the knowledge base, the catalog and the currency table.

    Attributes:
        knowledge_base: The searchable policy index.
        catalog: The exception catalog entries.
        currency_exponents: Decimal places per currency code.
    """

    knowledge_base: KnowledgeBase
    catalog: list[dict[str, Any]] = field(default_factory=list)
    currency_exponents: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: ServerConfig, sdk_client: Any | None = None) -> ToolContext:
        """Load everything the tools need from the configured files.

        Args:
            config: Server settings.
            sdk_client: Injected SDK client for an OpenAI-built index (tests).

        Returns:
            The context.

        Raises:
            reconmind.mcp_server.rag.IndexError_: If the index file is missing or damaged.
            reconmind.mcp_server.embeddings.EmbeddingError: If the embedder cannot be created.
            FileNotFoundError: If the catalog or currency file is missing.
        """
        knowledge_base = KnowledgeBase.load(config.index_path, config.openai_api_key, sdk_client)
        return cls(knowledge_base, load_catalog(config.catalog_path), load_currencies(config.currencies_path))


def load_catalog(path: Path) -> list[dict[str, Any]]:
    """Read the exception catalog YAML.

    Args:
        path: The catalog file.

    Returns:
        One dictionary per category (code, name, signals, detectable, force_sme,
        default_action, expected_comment).

    Raises:
        FileNotFoundError: If the file is missing.
    """
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        {"code": str(e["code"]), "name": e["name"], "signals": e["signals"],
         "detectable": bool(e["detectable"]), "force_sme": bool(e["force_sme"]),
         "default_action": e["default_action"], "expected_comment": e.get("expected_comment", "")}
        for e in data["catalog"]
    ]


def load_currencies(path: Path) -> dict[str, int]:
    """Read the currency decimals YAML.

    Args:
        path: The currencies file.

    Returns:
        Mapping of currency code to decimal places.

    Raises:
        FileNotFoundError: If the file is missing.
    """
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {str(e["currency"]).upper(): int(e["exponent"]) for e in data["currencies"]}


def search_policy_kb(
    context: ToolContext, query: str, top_k: int = 4, category: str | None = None
) -> dict[str, Any]:
    """Find the policy text that answers a question.

    Args:
        context: Tool context.
        query: The question, in plain English (1 to 500 characters).
        top_k: How many passages to return (1 to 8).
        category: Optional exception category (E01 to E10) to restrict the search to passages
            about that category.

    Returns:
        ``{"query", "found", "results", "message", "min_score"}``. Each result has a
        ``citation`` (file#section), a ``score`` and the passage ``text``. If ``found`` is
        false, the documents do not cover the question and the agent must say so.

    Raises:
        ToolInputError: If an argument is invalid.
    """
    text = (query or "").strip() if isinstance(query, str) else ""
    if not text:
        raise ToolInputError("query must be a non-empty text")
    if len(text) > QUERY_MAX_CHARS:
        raise ToolInputError(f"query must have at most {QUERY_MAX_CHARS} characters")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not TOP_K_MIN <= top_k <= TOP_K_MAX:
        raise ToolInputError(f"top_k must be a whole number from {TOP_K_MIN} to {TOP_K_MAX}")
    if category is not None and not (isinstance(category, str) and _CATEGORY_CODE.match(category)):
        raise ToolInputError("category must be a code from E01 to E10")
    try:
        return context.knowledge_base.search(text, top_k, category).as_dict()
    except EmbeddingError as error:
        raise ToolInputError(f"The search could not embed the query: {error}") from error


def get_category_catalog(context: ToolContext, code: str | None = None) -> dict[str, Any]:
    """Return the exception categories E01 to E10.

    Args:
        context: Tool context.
        code: Optional single category code (for example "E03").

    Returns:
        ``{"categories": [...]}`` with code, name, signals, detectable, force_sme,
        default_action and expected_comment. Categories with ``detectable`` false (E04, E05,
        E10) may be chosen only when the SME instruction says so.

    Raises:
        ToolInputError: If the code is not a known category.
    """
    if code is None:
        return {"categories": context.catalog}
    if not (isinstance(code, str) and _CATEGORY_CODE.match(code)):
        raise ToolInputError("code must be a category from E01 to E10")
    found = [c for c in context.catalog if c["code"] == code]
    if not found:
        raise ToolInputError(f"Category {code} is not in the catalog")
    return {"categories": found}


def _parse_lines(context: ToolContext, lines: Any) -> list[dict[str, Any]]:
    """Validate the lines of a netting check and convert amounts to minor units."""
    if not isinstance(lines, list) or not lines:
        raise ToolInputError("lines must be a non-empty list")
    if len(lines) > MAX_LINES:
        raise ToolInputError(f"lines must have at most {MAX_LINES} entries")
    parsed = []
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, dict):
            raise ToolInputError(f"line {index} must be an object")
        doc_no = str(line.get("doc_no", "")).strip()
        role = str(line.get("role", "")).strip().upper()
        currency = str(line.get("currency", "")).strip().upper()
        if not doc_no:
            raise ToolInputError(f"line {index}: doc_no is required")
        if role not in ROLES:
            raise ToolInputError(f"line {index}: role must be one of {list(ROLES)}")
        if not currency:
            raise ToolInputError(f"line {index}: currency is required")
        exponent = line.get("exponent", context.currency_exponents.get(currency))
        if isinstance(exponent, bool) or not isinstance(exponent, int) or not 0 <= exponent <= 4:
            raise ToolInputError(f"line {index}: unknown decimal places for currency {currency}")
        amount = line.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (str, int, float)):
            raise ToolInputError(f"line {index}: amount must be a number or a decimal text")
        try:
            minor = decimal_to_minor(Decimal(str(amount).strip()), exponent)
        except (InvalidOperation, ValueError) as error:
            raise ToolInputError(f"line {index}: invalid amount {amount!r} ({error})") from error
        parsed.append({"doc_no": doc_no, "role": role, "currency": currency,
                       "exponent": exponent, "minor": minor})
    return parsed


def validate_netting(
    context: ToolContext, lines: list[dict[str, Any]], max_per_side: int = 8
) -> dict[str, Any]:
    """Check that a proposed set of documents nets to exactly zero.

    Lines of the same document are added up first. The set is valid when it has at least one
    leasing and one invoice-side document, one currency, at most ``max_per_side`` documents
    on each side, and the amounts add up to exactly zero.

    Args:
        context: Tool context.
        lines: List of ``{"doc_no": text, "role": LEASING|INVOICE|CREDIT|ADJUSTMENT|GOODSRECEIPT,
            "amount": decimal text or number (leasing is negative), "currency": "EUR"}``. An
            optional ``"exponent"`` overrides the currency's decimal places.
        max_per_side: Largest allowed number of documents per side (1 to 20).

    Returns:
        ``{"valid": bool, "reasons": [...], "total": "0.00", "currency": "EUR",
        "match_type": "1:N", "lease_documents": [...], "invoice_documents": [...]}``. When the
        set is not valid, ``reasons`` explains why.

    Raises:
        ToolInputError: If the arguments are malformed (as opposed to a valid check that
            finds the set does not net).
    """
    if isinstance(max_per_side, bool) or not isinstance(max_per_side, int) or not 1 <= max_per_side <= MAX_PER_SIDE_LIMIT:
        raise ToolInputError(f"max_per_side must be a whole number from 1 to {MAX_PER_SIDE_LIMIT}")
    parsed = _parse_lines(context, lines)

    documents: dict[str, dict[str, Any]] = {}
    for line in parsed:
        doc = documents.setdefault(line["doc_no"], {"role": line["role"], "currency": line["currency"],
                                                    "exponent": line["exponent"], "minor": 0})
        if doc["role"] != line["role"]:
            raise ToolInputError(f"document {line['doc_no']} has lines with different roles")
        if doc["currency"] != line["currency"] or doc["exponent"] != line["exponent"]:
            raise ToolInputError(f"document {line['doc_no']} has lines in different currencies")
        doc["minor"] += line["minor"]

    reasons: list[str] = []
    lease = sorted(d for d, v in documents.items() if v["role"] == LEASING_ROLE)
    invoice = sorted(d for d, v in documents.items() if v["role"] != LEASING_ROLE)
    currencies = sorted({v["currency"] for v in documents.values()})
    if not lease:
        reasons.append("no leasing document in the set")
    if not invoice:
        reasons.append("no invoice-side document in the set")
    for side, label in ((lease, "leasing"), (invoice, "invoice-side")):
        if len(side) > max_per_side:
            reasons.append(f"{len(side)} {label} documents exceed the limit of {max_per_side}")
    if len(currencies) > 1:
        reasons.append(f"documents are in different currencies: {currencies}")
        return {"valid": False, "reasons": reasons, "total": None, "currency": None,
                "match_type": None, "lease_documents": lease, "invoice_documents": invoice}
    exponent = next(iter(documents.values()))["exponent"]
    total_minor = sum(v["minor"] for v in documents.values())
    if total_minor != 0:
        reasons.append(f"the documents add up to {minor_to_decimal(total_minor, exponent)}, not zero")
    valid = not reasons
    return {
        "valid": valid,
        "reasons": reasons,
        "total": format(minor_to_decimal(total_minor, exponent), "f"),
        "currency": currencies[0],
        "match_type": match_type_for(len(lease), len(invoice)) if lease and invoice else None,
        "lease_documents": lease,
        "invoice_documents": invoice,
    }


@dataclass(frozen=True)
class ToolSpec:
    """Description of one tool.

    Attributes:
        name: Tool name.
        description: What the tool does and when to use it (read by the model).
        input_schema: JSON Schema of the arguments.
        handler: Function ``handler(context, **arguments)``.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., dict[str, Any]]


TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "search_policy_kb",
        "Search the ReconMind policy documents (matching rules, sign conventions, clearing, "
        "repeat imports, cross-assignment, SME review, currencies, responsible AI, exception "
        "catalog). Returns the best passages with citations. If found is false, the documents "
        "do not cover the question: say so and do not invent a rule. Use the category argument "
        "to restrict the search to one exception category.",
        {"type": "object", "properties": {
            "query": {"type": "string", "description": "The question in plain English"},
            "top_k": {"type": "integer", "minimum": TOP_K_MIN, "maximum": TOP_K_MAX, "default": 4},
            "category": {"type": ["string", "null"], "description": "Optional exception category E01 to E10"}},
         "required": ["query"]},
        search_policy_kb,
    ),
    ToolSpec(
        "get_category_catalog",
        "Return the exception categories E01 to E10 with their signals, whether they can be "
        "detected from data (E04, E05 and E10 cannot) and the expected comment. Optionally "
        "return a single category by code.",
        {"type": "object", "properties": {"code": {"type": ["string", "null"], "description": "Optional code such as E03"}}},
        get_category_catalog,
    ),
    ToolSpec(
        "validate_netting",
        "Check, with exact arithmetic, whether a proposed set of documents nets to zero. Give "
        "one entry per document line with doc_no, role (LEASING negative; INVOICE, CREDIT, "
        "ADJUSTMENT or GOODSRECEIPT positive), amount and currency. Returns valid true or false "
        "with the reasons, the total and the match type. Use it to verify an E01 proposal "
        "before suggesting it.",
        {"type": "object", "properties": {
            "lines": {"type": "array", "items": {"type": "object", "properties": {
                "doc_no": {"type": "string"},
                "role": {"type": "string", "enum": list(ROLES)},
                "amount": {"type": ["string", "number"]},
                "currency": {"type": "string"},
                "exponent": {"type": "integer"}},
                "required": ["doc_no", "role", "amount", "currency"]}},
            "max_per_side": {"type": "integer", "minimum": 1, "maximum": MAX_PER_SIDE_LIMIT, "default": 8}},
         "required": ["lines"]},
        validate_netting,
    ),
)


def invoke(context: ToolContext, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call a tool by name, as a client would, and turn input errors into a result.

    Args:
        context: Tool context.
        name: Tool name.
        arguments: Tool arguments.

    Returns:
        The tool's result, or ``{"error": "..."}`` for an unknown tool, a missing or
        unexpected argument, or invalid input.
    """
    spec = next((s for s in TOOL_SPECS if s.name == name), None)
    if spec is None:
        return {"error": f"Unknown tool {name!r}. Available: {[s.name for s in TOOL_SPECS]}"}
    arguments = dict(arguments or {})
    allowed = set(spec.input_schema["properties"])
    unexpected = sorted(set(arguments) - allowed)
    if unexpected:
        return {"error": f"Unexpected argument(s) {unexpected} for {name}"}
    missing = [r for r in spec.input_schema.get("required", []) if r not in arguments]
    if missing:
        return {"error": f"Missing argument(s) {missing} for {name}"}
    try:
        return spec.handler(context, **arguments)
    except ToolInputError as error:
        return {"error": str(error)}
    except (IndexError_, EmbeddingError) as error:
        return {"error": f"The knowledge base is unavailable: {error}"}
