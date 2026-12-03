"""Story 6 LangSmith adapter: minimized evaluation evidence, never authority.

Data path: deterministic run result -> application-owned ``LangSmithExportPlan``
(allowlisted fields only, deterministic IDs, no raw scenario text, no canaries)
-> ``LangSmithTransport`` -> LangSmith. Everything the SDK or any response
returns is untrusted and discarded except the bounded identifier/score
comparison in the opt-in live verification branch.

This is the only Module 7 file that imports the ``langsmith`` SDK (lazily).
``requests`` is imported here and in the Story 7 Helicone adapter (the
accepted Story 7 contract's narrow exception; documentation-only correction).
The SDK client runs on an adapter-owned zero-retry, origin-checking
``requests`` session; retries are exactly zero at the adapter,
session and SDK call levels. Response bodies are read with a fixed 1 MiB
ceiling. OpenTelemetry providers, prompt caching and batch tracing threads are
never created. Vendor output is never authoritative for any application
decision; the complete confirmed chain over a non-loopback HTTPS endpoint
inside the owned live branch is the only path to ``live_vendor``.
"""

import asyncio
import contextlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final
from urllib.parse import urlsplit
from uuid import UUID

import requests

from .domain import EvidenceClass
from .errors import ConfigurationError, ModuleSevenError
from .evaluation_contracts import RunResult, identity_uuid
from .evaluation_dataset import DatasetView, scenario_input_digest
from .langsmith_config import (
    LangSmithSettings,
    qualify_https_endpoint,
    require_live_langsmith,
)

LANGSMITH_NAMESPACE: Final = UUID("7cc2a8e6-6d2c-5eb1-884f-c309ac2ca5c5")
MAX_RESPONSE_BODY_BYTES: Final = 1_048_576
_RESERVED_TEST_ORIGIN_HOST: Final = "198.51.100.1"
_MONOTONIC_CLOCK: Final = time.monotonic
# Seam-produced canned content for the reserved test origin: a 200 body, or
# an exact (validated HTTP status, body) tuple for status-coded fixtures.
_SeamContent = bytes | tuple[int, bytes | None] | None



_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    # LangSmith/LangChain-style key prefixes and common authorization shapes.
    re.compile(r"lsv2_[A-Za-z0-9_\-]+"),
    re.compile(r"(?i)bearer\s+\S+"),
    re.compile(r"(?i)api[_\-]?key[\"'\s:=]+[^\s\"']+"),
    re.compile(r"(?i)password[\"'\s:=]+[^\s\"']+"),
    re.compile(r"(?i)authorization[\"'\s:=]+[^\s\"']+"),
    re.compile(r"(?i)secret[\w\-]*[\"'\s:=]+[^\s\"']+"),
)


class _SecretLogFilter(logging.Filter):
    """Containment for SDK-owned log records; never reproduces vendor text.

    SDK/vendor records (any record emitted through the ``langsmith`` logger
    names) are collapsed to one fixed application-owned safe representation:
    no vendor message text, formatting arguments or exception content is
    retained or rendered; only the record's own application-side severity
    survives. Ordinary application records emitted during containment render
    normally, with configured-value and bounded secret-shape redaction as
    defense in depth. Tracebacks and stack content are always stripped.
    """

    _SDK_PREFIX: Final = "langsmith"
    _ELIDED_MESSAGE: Final = (
        "LangSmith SDK log record elided; vendor message text is not rendered."
    )

    def __init__(self, values: Iterable[str]) -> None:
        super().__init__()
        self._values = tuple(value for value in values if value)

    def filter(self, record: logging.LogRecord) -> bool:
        if str(record.name).casefold().startswith(self._SDK_PREFIX):
            # SDK lane: collapse to the fixed safe representation only.
            record.msg, record.args = self._ELIDED_MESSAGE, None
            record.exc_info, record.exc_text, record.stack_info = None, None, None
            return True
        try:
            message = record.getMessage()
        except Exception:
            # Unformattable third-party log record: keep only a fixed message.
            message = "LangSmith-owned log record could not be formatted safely."
        for value in self._values:
            message = message.replace(value, "[REDACTED]")
        for pattern in _SECRET_PATTERNS:
            message = pattern.sub("[REDACTED]", message)
        record.msg, record.args = message, None
        record.exc_info, record.exc_text, record.stack_info = None, None, None
        return True


_LIVE_OPERATIONS: Final[dict[int, threading.Thread]] = {}
_LIVE_OPERATIONS_LOCK: Final = threading.Lock()


def _operation_busy(owner: object) -> bool:
    """Return whether the adapter owner already holds a live operation."""
    with _LIVE_OPERATIONS_LOCK:
        return id(owner) in _LIVE_OPERATIONS


async def _run_bounded[T](
    call: Callable[[], T], timeout: float, *, owner: object
) -> tuple[str, T | None, threading.Thread]:
    """Run a blocking call on a daemon thread, bounded by ``timeout``.

    Returns:
        ("ok", value, thread), ("failed", None, thread), ("busy", None, thread)
        or ("timeout", None, thread). Ownership is registered before start;
        timeout and cancellation never kill or unregister the underlying call.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[tuple[str, T | None]] = loop.create_future()

    def deliver(result: tuple[str, T | None]) -> None:
        if not future.done():
            future.set_result(result)

    def worker() -> None:
        result: tuple[str, T | None]
        try:
            result = ("ok", call())
        except Exception:
            # Vendor lifecycle boundary: failure is recorded without its text.
            result = ("failed", None)
        with _LIVE_OPERATIONS_LOCK:
            _LIVE_OPERATIONS.pop(id(owner), None)
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(deliver, result)

    thread = threading.Thread(
        target=worker, name="module7-langsmith-lifecycle", daemon=True
    )
    with _LIVE_OPERATIONS_LOCK:
        if id(owner) in _LIVE_OPERATIONS:
            return "busy", None, _LIVE_OPERATIONS[id(owner)]
        _LIVE_OPERATIONS[id(owner)] = thread
        try:
            thread.start()
        except RuntimeError:
            _LIVE_OPERATIONS.pop(id(owner), None)
            return "failed", None, thread
    try:
        outcome, value = await asyncio.wait_for(asyncio.shield(future), timeout)
    except TimeoutError:
        return "timeout", None, thread
    return outcome, value, thread


class RefusalSource:
    """Fixed, secret-free reason identifiers for bounded refusals."""

    CLOSED = "adapter_closed"
    TRANSPORT = "transport_rejected"
    DATASET_MISMATCH = "existing_dataset_mismatch"
    BUDGET = "budget_refused"
    READBACK_MISMATCH = "feedback_readback_mismatch"
    OVERSIZED_RESPONSE = "response_too_large"
    MALFORMED_PLAN = "malformed_export_plan"
    REDIRECT = "redirect_refused"
    ENDPOINT = "endpoint_refused"
    DEADLINE = "live_deadline_exhausted"
    REPEAT_EXPORT = "run_already_exported"
    EXISTING_RECORD_CONFLICT = "existing_record_conflict"


class LangSmithExportError(ModuleSevenError):
    """Fixed-message export refusal; never carries vendor or record content."""

    def __init__(self, reason: str) -> None:
        """Create a refusal.

        Args:
            reason: A fixed secret-free reason identifier.
        """
        super().__init__(f"LangSmith export refused ({reason}).")
        self.reason = reason


# Sanitized live-failure diagnostics: fixed allowlisted stage and category
# identifiers only. Classification is derived from exception identity (type
# name), application-owned refusal reasons and bounded lifecycle state alone;
# an exception's message, representation, headers and any other captured
# payload are never read or rendered. The single bounded exception is the
# documented 400/422 validation classifier below: a bounded structured
# inspection of a rejected response body at the owned HTTP boundary that
# emits only fixed allowlisted tokens and never any vendor-derived string.
_FAILURE_STAGES: Final = frozenset({"budget_planning", "submit", "readback", "deadline"})
_FAILURE_CATEGORIES: Final = frozenset({
    "adapter_closed", "existing_dataset_mismatch", "existing_record_conflict",
    "budget_refused", "feedback_readback_mismatch", "response_too_large",
    "malformed_export_plan", "redirect_refused", "endpoint_refused",
    "repeat_export", "transport_rejected", "vendor_authentication_rejected",
    "vendor_response_rejected", "transport_connectivity", "timeout",
    "lifecycle_busy", "readback_not_found", "unknown",
    # Fixed run-ingestion validation classifications (bounded structured
    # inspection of a 400/422 response body at the owned boundary; see the
    # validation classifier below for the matching rules and bounds).
    "validation_dotted_order", "validation_trace_identity",
    "validation_run_identity", "validation_parent_reference",
    "validation_session_project", "validation_reference_example",
    "validation_run_type", "validation_run_timestamp",
    "validation_missing_field", "validation_other_documented_field",
    "validation_structured_shape", "validation_message_unmatched",
    "validation_unstructured",
})
_REFUSAL_CATEGORIES: Final[dict[str, str]] = {
    RefusalSource.CLOSED: "adapter_closed",
    RefusalSource.TRANSPORT: "transport_rejected",
    RefusalSource.DATASET_MISMATCH: "existing_dataset_mismatch",
    RefusalSource.BUDGET: "budget_refused",
    RefusalSource.READBACK_MISMATCH: "feedback_readback_mismatch",
    RefusalSource.OVERSIZED_RESPONSE: "response_too_large",
    RefusalSource.MALFORMED_PLAN: "malformed_export_plan",
    RefusalSource.REDIRECT: "redirect_refused",
    RefusalSource.ENDPOINT: "endpoint_refused",
    RefusalSource.DEADLINE: "timeout",
    RefusalSource.REPEAT_EXPORT: "repeat_export",
    RefusalSource.EXISTING_RECORD_CONFLICT: "existing_record_conflict",
}


def _bounded_category(value: object) -> str:
    """Return ``value`` only when it is an allowlisted category, else unknown."""
    return value if type(value) is str and value in _FAILURE_CATEGORIES else "unknown"


def _failure_category_of(exc: BaseException) -> str:
    """Classify one failure by exception identity only; never render content.

    The classification inspects the exception's type name alone, so vendor
    error bodies, header values and exception messages cannot leak into a
    diagnostic value. Unclassifiable failures remain honestly ``unknown``.
    """
    name = type(exc).__name__
    if "Auth" in name:
        return "vendor_authentication_rejected"
    if "Timeout" in name:
        return "timeout"
    if "Connection" in name:
        return "transport_connectivity"
    if name in {
        "LangSmithAPIError", "LangSmithRateLimitError", "LangSmithNotFoundError",
        "LangSmithConflictError", "LangSmithUserError",
    }:
        return "vendor_response_rejected"
    return "unknown"


# Bounded sanitized HTTP status classes and application-owned operation
# identifiers for live-failure diagnostics. A status class is derived only
# from a validated integer status code observed at the application-owned HTTP
# boundary (never from exception message text, headers or body content), and
# an operation identifier is assigned only where the application itself
# established which native operation failed. Unknown or unavailable values
# stay honestly ``None``.
_HTTP_STATUS_CLASS_BY_CODE: Final[dict[int, str]] = {
    400: "http_400_bad_request",
    401: "http_401_unauthorized",
    403: "http_403_forbidden",
    404: "http_404_not_found",
    405: "http_405_method_not_allowed",
    408: "http_408_request_timeout",
    409: "http_409_conflict",
    429: "http_429_rate_limited",
}
_HTTP_STATUS_CLASSES: Final = frozenset({
    "http_1xx_informational", "http_2xx_success", "http_3xx_redirect",
    "http_400_bad_request", "http_401_unauthorized", "http_403_forbidden",
    "http_404_not_found", "http_405_method_not_allowed",
    "http_408_request_timeout", "http_409_conflict", "http_429_rate_limited",
    "http_4xx_client_error", "http_5xx_server_error",
})
_OPERATIONS: Final = frozenset({
    "dataset_lookup", "dataset_read", "dataset_create", "examples_list",
    "examples_create", "project_create", "project_lookup", "run_create",
    "run_lookup", "feedback_create", "feedback_reconcile",
    "readback_dataset_read", "readback_examples_list", "readback_feedback_list",
})
# Refusals decided by application policy on already-read state carry no
# failed-operation attribution: no native request failed to produce them.
_POLICY_REFUSALS: Final = frozenset({
    RefusalSource.DATASET_MISMATCH, RefusalSource.MALFORMED_PLAN,
})


def _http_status_class_of(value: object) -> str | None:
    """Return the bounded status class of one validated HTTP status code.

    Args:
        value: A candidate status code; only an exact ``int`` in the range
            100-599 is a validated status. ``None`` (no observed response)
            stays ``None``; anything else is unavailable and never invented.

    Returns:
        The fixed allowlisted status class identifier, or ``None``.
    """
    if type(value) is not int or not 100 <= value <= 599:
        return None
    specific = _HTTP_STATUS_CLASS_BY_CODE.get(value)
    if specific is not None:
        return specific
    if value < 200:
        return "http_1xx_informational"
    if value < 300:
        return "http_2xx_success"
    if value < 400:
        return "http_3xx_redirect"
    if value < 500:
        return "http_4xx_client_error"
    return "http_5xx_server_error"


def _bounded_status_class(value: object) -> str | None:
    """Return ``value`` only when it is an allowlisted status class."""
    return value if type(value) is str and value in _HTTP_STATUS_CLASSES else None


def _bounded_operation(value: object) -> str | None:
    """Return ``value`` only when it is an allowlisted operation identifier."""
    return value if type(value) is str and value in _OPERATIONS else None


# Bounded sanitized run-ingestion validation classification. A 400/422
# rejection body is inspected only through this fixed application-owned
# classifier: it parses bounded JSON, matches documented field literals from
# the published LangSmith run schema and documented error shapes, and emits
# only the fixed allowlisted tokens below. Vendor message text, field names
# and identifiers are never rendered; unmatched, malformed, oversized,
# unexpected or maliciously nested content fails safe to a fixed
# classification. This is bounded structured inspection at the owned HTTP
# boundary, deliberately narrower than reading the SDK's exception
# representation (whose message embeds the raw vendor body).
_VALIDATION_STATUS_CODES: Final = frozenset({400, 422})
_MAX_VALIDATION_SCAN_CHARS: Final = 4096
_MAX_VALIDATION_ITEMS: Final = 16
_MAX_VALIDATION_LOC_SEGMENTS: Final = 8
# Fixed documented field literals (official published run schema and the
# vendor's documented semantic-validation message fields) mapped to fixed
# application-owned tokens. Substring matching is bounded and one-directional:
# vendor content can never introduce an output label.
_VALIDATION_FIELD_TOKENS: Final[dict[str, str]] = {
    "dotted_order": "validation_dotted_order",
    "trace_id": "validation_trace_identity",
    "run_id": "validation_run_identity",
    "parent_run_id": "validation_parent_reference",
    "parent_run": "validation_parent_reference",
    "session": "validation_session_project",
    "reference_example_id": "validation_reference_example",
    "reference_example": "validation_reference_example",
    "run_type": "validation_run_type",
    "start_time": "validation_run_timestamp",
    "end_time": "validation_run_timestamp",
    "name": "validation_other_documented_field",
    "inputs": "validation_other_documented_field",
    "outputs": "validation_other_documented_field",
    "extra": "validation_other_documented_field",
    "events": "validation_other_documented_field",
    "serialized": "validation_other_documented_field",
    "tags": "validation_other_documented_field",
    "status": "validation_other_documented_field",
}
_VALIDATION_FIELD_PRECEDENCE: Final[tuple[str, ...]] = (
    # Specific literals precede their substrings (for example "run_id" is a
    # substring of both "parent_run_id" and "reference_example_id") so the
    # matched token always names the most specific documented invariant.
    "dotted_order", "trace_id", "parent_run_id", "parent_run",
    "reference_example_id", "reference_example", "session", "run_type",
    "start_time", "end_time", "run_id",
    "name", "inputs", "outputs", "extra", "events", "serialized", "tags",
    "status",
)
_VALIDATION_CATEGORIES: Final = frozenset({
    "validation_dotted_order", "validation_trace_identity",
    "validation_run_identity", "validation_parent_reference",
    "validation_session_project", "validation_reference_example",
    "validation_run_type", "validation_run_timestamp",
    "validation_missing_field", "validation_other_documented_field",
    "validation_structured_shape", "validation_message_unmatched",
    "validation_unstructured",
})


def _validation_field_token_of(value: object) -> str | None:
    """Map one bounded candidate string to one fixed validation token.

    Args:
        value: Candidate vendor-derived text; scanned only up to the fixed
            character bound and matched only against the fixed documented
            field literals in their fixed precedence order.

    Returns:
        The first matched fixed token, or ``None`` when nothing documented
        matches (the caller then classifies honestly by shape).
    """
    if type(value) is not str or not value:
        return None
    scanned = value[:_MAX_VALIDATION_SCAN_CHARS]
    for literal in _VALIDATION_FIELD_PRECEDENCE:
        if literal in scanned:
            return _VALIDATION_FIELD_TOKENS[literal]
    return None


def _validation_category_of_items(items: list) -> str | None:
    """Classify the documented FastAPI validation-item list shape.

    Args:
        items: The parsed ``detail`` list of a 422-style structured
            validation response. Inspection is bounded to the fixed item and
            location-segment counts; only string location segments are
            considered and only against the fixed field literals.

    Returns:
        The matched fixed token, ``validation_missing_field`` for the
        documented missing-field type with no field match, or ``None`` when
        the documented shape is present but nothing matches.
    """
    segments: set[str] = set()
    missing = False
    for item in items[:_MAX_VALIDATION_ITEMS]:
        if type(item) is not dict:
            continue
        loc = item.get("loc")
        if type(loc) is list:
            segments.update(
                segment for segment in loc[:_MAX_VALIDATION_LOC_SEGMENTS]
                if type(segment) is str
            )
        if item.get("type") == "missing":
            missing = True
    for literal in _VALIDATION_FIELD_PRECEDENCE:
        if literal in segments:
            return _VALIDATION_FIELD_TOKENS[literal]
    if missing:
        return "validation_missing_field"
    return None


def _validation_category_of_details_json(text: str) -> str | None:
    """Classify the documented ``details`` JSON-string payload, bounded.

    Args:
        text: The documented ``ErrorResponse.details`` value (an optional
            JSON string). One parse level over a bounded prefix only.

    Returns:
        The matched fixed token for a documented ``field``/``reason``
        structure, or ``None`` when it does not parse or match.
    """
    try:
        inner = json.loads(text[:_MAX_VALIDATION_SCAN_CHARS])
    except (ValueError, RecursionError):
        return None
    if type(inner) is not dict:
        return None
    token = _validation_field_token_of(inner.get("field"))
    if token is not None:
        return token
    if inner.get("reason") == "required":
        return "validation_missing_field"
    return None


def _validation_category_of_body(body: bytes | bytearray | None) -> str:
    """Classify one 400/422 response body into one fixed validation token.

    The body is untrusted data: it is parsed with bounded work and inspected
    only through fixed documented-shape matching. Every input path — empty,
    oversized, malformed JSON, non-object JSON, unexpected structure,
    unmatched content, deep nesting — returns a fixed allowlisted token and
    never a vendor-derived string.

    Args:
        body: The bounded response body of the rejected request.

    Returns:
        One fixed ``validation_*`` token from ``_FAILURE_CATEGORIES``.
    """
    if not body or len(body) > MAX_RESPONSE_BODY_BYTES:
        return "validation_unstructured"
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return "validation_unstructured"
    if type(parsed) is not dict:
        return "validation_unstructured"
    detail = parsed.get("detail")
    if type(detail) is list:
        # Documented FastAPI validation shape (loc/msg/type items).
        return (_validation_category_of_items(detail)
                or "validation_structured_shape")
    scanned = [
        value for key in ("detail", "error")
        if type(value := parsed.get(key)) is str and value
    ]
    for value in scanned:
        token = _validation_field_token_of(value)
        if token is not None:
            return token
    details = parsed.get("details")
    if type(details) is str and details:
        # Documented ErrorResponse shape: details is an optional JSON string.
        return (
            _validation_category_of_details_json(details)
            or _validation_field_token_of(details)
            or "validation_message_unmatched"
        )
    return ("validation_message_unmatched" if scanned
            else "validation_unstructured")


@dataclass(frozen=True, slots=True)
class LangSmithExampleFragment:
    """Allowlisted example fragment; contains no raw untrusted text."""

    example_id: str
    inputs: dict[str, str]
    outputs: dict[str, object]
    metadata: dict[str, object]


@dataclass(frozen=True, slots=True)
class LangSmithRunFragment:
    """Allowlisted run fragment for one scenario's evaluation batch.

    ``trace_id`` is the exported run's vendor trace identity and equals
    ``run_id``: a created run is a root run, and the run-create contract
    requires a root run's trace_id to be its own identifier. The local
    scenario trace correlation of record travels in the metadata.
    """

    run_id: str
    trace_id: str
    name: str
    inputs: dict[str, str]
    outputs: dict[str, object]
    metadata: dict[str, object]
    reference_example_id: str


@dataclass(frozen=True, slots=True)
class LangSmithFeedbackFragment:
    """Allowlisted feedback fragment carrying the local A evaluation identity."""

    feedback_id: str
    run_id: str
    key: str
    score: float
    source_info: dict[str, str]


def _equivalent_example_metadata(
    row: object, fragment: LangSmithExampleFragment
) -> bool:
    """Return whether one vendor example carries the planned dataset binding.

    The example's ``input_digest`` binds the scenario specification only. The
    planned metadata additionally binds the committed dataset the scenario
    belongs to — its canonical digest, version, category and coverage — and
    that dataset digest is what binds the authored expected facts. An example
    whose dataset binding does not match is therefore not the same benchmark
    example even when its identifier and input digest agree, so it is not
    equivalent.
    """
    metadata = getattr(row, "metadata", None)
    if not isinstance(metadata, dict):
        return False
    return all(
        metadata.get(key) == value for key, value in fragment.metadata.items()
    )


def _reconcile_examples(
    planned: tuple[LangSmithExampleFragment, ...],
    existing_rows: list[object],
) -> tuple[LangSmithExampleFragment, ...]:
    """Reconcile planned examples against confirmed existing dataset state.

    Identity and equivalence use the accepted deterministic contract: an
    example's identity is its deterministic plan identifier and its required
    content identity is the ``input_digest`` entry of its inputs, exactly the
    comparison the bounded read-back performs. Equivalence additionally
    requires the planned dataset binding (the canonical dataset digest, the
    dataset version, the category and the coverage label), because the input
    digest alone does not bind the authored expected facts that the dataset
    digest covers. Equivalent existing examples are reused (never
    re-created), missing examples are returned for the one authorized bulk
    create, and incompatible existing state (a conflicting digest, a
    conflicting dataset binding, a malformed row, or an example the plan does
    not declare) fails closed without overwriting or deleting anything.

    Args:
        planned: The deterministic plan's example fragments.
        existing_rows: Examples read from the vendor dataset (untrusted).

    Returns:
        The planned examples absent from the confirmed existing state.

    Raises:
        LangSmithExportError: With ``existing_dataset_mismatch`` when the
            existing state cannot be reconciled under the accepted contract.
    """
    digests: dict[str, str] = {}
    rows_by_id: dict[str, object] = {}
    for row in existing_rows:
        row_id = getattr(row, "id", None)
        inputs = getattr(row, "inputs", None)
        digest = inputs.get("input_digest") if isinstance(inputs, dict) else None
        if row_id is None or not isinstance(digest, str):
            raise LangSmithExportError(RefusalSource.DATASET_MISMATCH)
        if str(row_id) in digests and digests[str(row_id)] != digest:
            raise LangSmithExportError(RefusalSource.DATASET_MISMATCH)
        digests[str(row_id)] = digest
        rows_by_id.setdefault(str(row_id), row)
    planned_by_id = {fragment.example_id: fragment for fragment in planned}
    if any(row_id not in planned_by_id for row_id in digests):
        raise LangSmithExportError(RefusalSource.DATASET_MISMATCH)
    missing = []
    for fragment in planned:
        digest = digests.get(fragment.example_id)
        if digest is None:
            missing.append(fragment)
        elif digest != fragment.inputs["input_digest"] or not (
            _equivalent_example_metadata(rows_by_id[fragment.example_id], fragment)
        ):
            raise LangSmithExportError(RefusalSource.DATASET_MISMATCH)
    return tuple(missing)


def _equivalent_feedback(row: object, fragment: LangSmithFeedbackFragment) -> bool:
    """Return whether one vendor feedback row matches the plan fragment.

    The typed comparison is exactly the read-back contract's: run identity,
    key, score and the local evaluation identifier recorded in the feedback
    source metadata must all match. Anything else is not equivalent.
    """
    source = getattr(row, "feedback_source", None)
    info = getattr(source, "metadata", None) if source is not None else None
    if not isinstance(info, dict):
        return False
    return (
        str(getattr(row, "run_id", "")) == fragment.run_id
        and getattr(row, "key", None) == fragment.key
        and getattr(row, "score", None) == fragment.score
        and str(info.get("evaluation_id", "")) == fragment.feedback_id
    )


def _equivalent_run(row: object, fragment: LangSmithRunFragment) -> bool:
    """Return whether one vendor run matches the plan fragment materially.

    The pinned SDK tolerates a conflict for an already existing deterministic
    run id, and that tolerance alone establishes nothing: it proves neither
    that the run exists, nor that it carries the expected identity, nor that
    its material content is equivalent. This comparison is the confirmation
    the tolerated conflict requires.

    The vendor may add vendor-managed fields of its own, so equivalence means
    that every planned material value is present and equal — the deterministic
    run identity, the run name, the bound trace, the bound example, the
    allowlisted inputs, the correlation metadata (including the report
    digest) and the observed-output summary. Any divergence, or a row that
    cannot be compared at all, is not equivalent.
    """
    if str(getattr(row, "id", "")) != fragment.run_id:
        return False
    if getattr(row, "name", None) != fragment.name:
        return False
    if str(getattr(row, "trace_id", "")) != fragment.trace_id:
        return False
    if str(getattr(row, "reference_example_id", "") or "") != fragment.reference_example_id:
        return False
    inputs = getattr(row, "inputs", None)
    if not isinstance(inputs, dict) or inputs != fragment.inputs:
        return False
    metadata = getattr(row, "metadata", None)
    if not isinstance(metadata, dict):
        return False
    for key, value in fragment.metadata.items():
        if metadata.get(key) != value:
            return False
    outputs = getattr(row, "outputs", None)
    if not isinstance(outputs, dict):
        return False
    return all(outputs.get(key) == value for key, value in fragment.outputs.items())


@dataclass(frozen=True, slots=True)
class LangSmithExportPlan:
    """The deterministic, application-owned export plan.

    Attributes:
        dataset_name: Deterministic dataset name for the export.
        dataset_description: Digest-bearing fixed description.
        dataset_metadata: Dataset identity metadata.
        project_name: Deterministic project name for the export.
        run_id: The local run identifier of record.
        report_digest: Digest of the canonical local benchmark report.
        exported_subset: Declared exported scenario selection; None is full.
        examples: One example per exported scenario.
        runs: One run per exported scenario.
        feedback: One feedback per (scenario, evaluator) pair.
    """

    dataset_name: str
    dataset_description: str
    dataset_metadata: dict[str, object]
    project_name: str
    run_id: str
    report_digest: str
    exported_subset: tuple[str, ...] | None
    examples: tuple[LangSmithExampleFragment, ...]
    runs: tuple[LangSmithRunFragment, ...]
    feedback: tuple[LangSmithFeedbackFragment, ...]

    def worst_case_requests(self, *, readback_attempts: int = 1) -> int:
        """Return the planning estimate of the HTTP request count for this plan.

        The estimate is a budget input for the pre-run plan check, not the
        enforced limit: the configured ledger cap is the enforced limit and
        refuses every request beyond it before outbound transmission. The
        estimate covers one export of this plan into a fresh or equally sized
        dataset. Existing-state reconciliation adds bounded request classes
        that this estimate deliberately does not count, because their number
        depends on the unknown vendor state: one examples list page per
        existing-dataset reconciliation, one bulk create per non-empty
        missing-example set, one bounded verification read per conflicting
        project creation, one bounded verification read per tolerated run
        conflict, and one bounded reconciliation read per feedback conflict.
        Such vendor-state growth is contained by the hard cap with fail-closed
        refusal, never by this estimate and never by raising the cap.

        Args:
            readback_attempts: Configured live read-back attempt limit; every
                attempt re-issues the whole read-back request sequence.

        Returns:
            The fresh-path setup, export and readback estimate, counted at
            the adapter-owned HTTP adapter: a dataset existence check plus
            the dataset read or create (2), one SDK tenant probe per
            dataset-response object (2, the uncached worst case: the SDK
            caches a resolved tenant id, so a caching vendor needs strictly
            fewer requests), one SDK server-info probe (1), one bulk example
            create of the plan's examples (1), one project create (1), one
            run and one feedback per fragment, plus, for each configured
            read-back attempt, one dataset read, its SDK tenant probe, one
            examples list page, one SDK tenant probe per exported example,
            and one feedback list page per up-to-100 read-back rows (bounded
            by the SDK's 128-row read break).

        Raises:
            ValueError: When ``readback_attempts`` is below one.
        """
        if readback_attempts < 1:
            raise ValueError("Read-back attempt limit must be positive.")
        feedback_pages = max(1, -(-min(len(self.feedback), 128) // 100))
        submit = 2 + 2 + 1 + 1 + 1 + len(self.runs) + len(self.feedback)
        per_attempt = 1 + 1 + 1 + len(self.examples) + feedback_pages
        return submit + readback_attempts * per_attempt


_FACT_KEYS: Final = (
    "classification", "attempts", "fallbacks", "replayed", "effect_count",
    "authorization", "safety", "budget_outcome",
)


def _facts_summary(values: dict[str, object]) -> dict[str, object]:
    """Project a fixed allowlisted facts summary without canary content."""
    return {key: values[key] for key in _FACT_KEYS}


def build_export_plan(
    result: RunResult,
    dataset: DatasetView,
    settings: LangSmithSettings,
    *,
    report_digest: str,
    exported_subset: tuple[str, ...] | None,
    namespace: UUID = LANGSMITH_NAMESPACE,
) -> LangSmithExportPlan:
    """Build the deterministic export plan from already-decided local facts.

    Args:
        result: The bounded class A run result of record.
        dataset: The committed dataset view the run used.
        settings: Validated LangSmith settings (prefix and export limit).
        report_digest: Digest of the canonical local benchmark report.
        exported_subset: The declared exported scenario selection or None.

    Returns:
        The plan with exactly the allowlisted fields.

    Raises:
        ValueError: When the exported subset exceeds the configured limit.
    """
    if exported_subset is not None and len(exported_subset) > settings.max_exported_scenarios:
        raise ValueError("Exported subset exceeds the configured limit.")
    chosen = (
        tuple(dataset.scenario_ids) if exported_subset is None else tuple(exported_subset)
    )
    prefix = settings.export_name_prefix
    run_id = str(result.run_id)
    rows_by_scenario: dict[str, list] = {}
    for row in result.evaluations:
        rows_by_scenario.setdefault(row.scenario_id, []).append(row)
    examples: list[LangSmithExampleFragment] = []
    runs: list[LangSmithRunFragment] = []
    feedback: list[LangSmithFeedbackFragment] = []
    for scenario_id in chosen:
        scenario = dataset.get(scenario_id)
        digest = scenario_input_digest(scenario.spec)
        rows = rows_by_scenario.get(scenario_id, [])
        example_id = str(identity_uuid(("example", run_id, scenario_id)))
        examples.append(
            LangSmithExampleFragment(
                example_id=example_id,
                inputs={"scenario_id": scenario_id, "input_digest": digest},
                outputs=_facts_summary(scenario.expected.model_dump()),
                metadata={
                    "category": str(scenario.category),
                    "coverage": scenario.coverage,
                    "dataset_version": dataset.dataset_version,
                    "dataset_digest": dataset.digest,
                },
            )
        )
        scenario_run_id = str(identity_uuid(("run", run_id, scenario_id)))
        # The local scenario trace identity of record: correlation metadata
        # only. It is never sent as the exported run's ``trace_id`` field:
        # a created run is a root run, and the LangSmith run-create contract
        # requires a root run's trace_id to be the run's own identifier (the
        # first segment of the server-generated dotted order); a mismatching
        # root-run trace_id is rejected by the vendor with HTTP 400
        # (observed in Step 292 at run creation).
        trace_id = str(rows[0].trace_id) if rows else str(
            identity_uuid((run_id, scenario_id, "trace"))
        )
        runs.append(
            LangSmithRunFragment(
                run_id=scenario_run_id,
                # Root-run trace invariant: trace_id == run_id.
                trace_id=scenario_run_id,
                name=f"{prefix}:{scenario_id}",
                inputs={"scenario_id": scenario_id, "input_digest": digest},
                outputs=(
                    _facts_summary(rows[0].observed.model_dump())
                    if rows else {"outcome": "missing"}
                ),
                metadata={
                    "run_id": run_id,
                    "trace_id": trace_id,
                    "scenario_id": scenario_id,
                    "workflow_id": str(rows[0].workflow_id) if rows
                    else str(identity_uuid((run_id, scenario_id, "workflow"))),
                    "action_id": str(rows[0].action_id) if rows
                    else str(identity_uuid((run_id, scenario_id, "action"))),
                    "dataset_id": dataset.dataset_id,
                    "dataset_version": dataset.dataset_version,
                    "dataset_digest": dataset.digest,
                    "report_digest": report_digest,
                    "evaluator_suite_version": result.identity.evaluator_suite_version,
                    "threshold_policy_version": result.identity.threshold_policy_version,
                    "target_id": result.identity.target_id,
                    "target_version": result.identity.target_version,
                    "evaluation_ids": [str(row.evaluation_id) for row in rows],
                },
                reference_example_id=example_id,
            )
        )
        for row in rows:
            feedback.append(
                LangSmithFeedbackFragment(
                    feedback_id=str(row.evaluation_id),
                    run_id=scenario_run_id,
                    key=f"{row.evaluator_id}.{row.metric}",
                    score=row.score,
                    source_info={
                        "evaluation_id": str(row.evaluation_id),
                        "evaluator_version": str(row.evaluator_version),
                        "threshold": f"{row.threshold[0]}/{row.threshold[1]}",
                        "passed": str(row.passed),
                        "critical": str(row.critical),
                        "status": row.status.value,
                        "origin": "application_deterministic",
                        "local_evidence_class": (
                            EvidenceClass.DETERMINISTIC_FIXTURE.value
                        ),
                    },
                )
            )
    return LangSmithExportPlan(
        dataset_name=f"{prefix}-benchmark-v{dataset.dataset_version}",
        dataset_description=(
            f"Module7 committed benchmark v{dataset.dataset_version}, "
            f"dataset digest {dataset.digest}"
        ),
        dataset_metadata={
            "dataset_id": dataset.dataset_id,
            "dataset_version": dataset.dataset_version,
            "dataset_digest": dataset.digest,
        },
        project_name=f"{prefix}-{str(identity_uuid(('project', run_id)))[:8]}",
        run_id=run_id,
        report_digest=report_digest,
        exported_subset=exported_subset,
        examples=tuple(examples),
        runs=tuple(runs),
        feedback=tuple(feedback),
    )


class LangSmithTransport:
    """Typed transport surface implemented by fakes and the SDK transport."""

    evidence_class: EvidenceClass | None = None

    def submit_plan(self, plan: LangSmithExportPlan) -> None:
        """Execute the whole deterministic plan; raise on any refusal."""
        raise NotImplementedError

    def read_back(self, plan: LangSmithExportPlan) -> dict[str, int]:
        """Read back exported identifiers with typed equality requirements."""
        raise NotImplementedError

    def close(self) -> bool:
        """Close the transport exactly once, reporting failure as False."""
        raise NotImplementedError


class FakeLangSmithSdkTransport(LangSmithTransport):
    """Deterministic fake transport for contract tests; never live evidence.

    Captures submitted plans and can be configured to fail, return malformed
    or mismatching readback; it never performs I/O, environment reads or waits.
    """

    evidence_class = EvidenceClass.MOCKED_PROVIDER_CONTRACT

    def __init__(
        self, *,
        failure: str | None = None,
        malformed_readback: bool = False,
        mismatched_readback: bool = False,
    ) -> None:
        self._failure = failure
        self._malformed_readback = malformed_readback
        self._mismatched_readback = mismatched_readback
        self._closed = False
        self._exported_runs: set[str] = set()
        self.submitted: list[LangSmithExportPlan] = []
        self.readback_calls = 0
        self.close_calls = 0

    def submit_plan(self, plan: LangSmithExportPlan) -> None:
        """Record one plan or raise the configured fixed failure.

        Args:
            plan: The plan to submit.

        Raises:
            LangSmithExportError: When configured to fail or repeated.
        """
        if self._failure is not None:
            raise LangSmithExportError(self._failure)
        if plan.run_id in self._exported_runs:
            raise LangSmithExportError(RefusalSource.REPEAT_EXPORT)
        self._exported_runs.add(plan.run_id)
        self.submitted.append(plan)

    def read_back(self, plan: LangSmithExportPlan) -> dict[str, int]:
        """Return a deterministic typed readback over submitted expectations.

        Args:
            plan: The compared plan.

        Returns:
            Matched example and feedback counts, or configured mismatches.
        """
        self.readback_calls += 1
        if self._malformed_readback:
            raise LangSmithExportError(RefusalSource.MALFORMED_PLAN)
        if self._mismatched_readback:
            return {
                "examples": len(plan.examples) - 1,
                "feedback": len(plan.feedback) - 1,
            }
        return {"examples": len(plan.examples), "feedback": len(plan.feedback)}

    def close(self) -> bool:
        """Close the fake; idempotent."""
        self.close_calls += 1
        closed = not self._closed
        self._closed = True
        return closed


class _RequestLedger:
    """Application-owned never-refunded reservation and request budget.

    A reservation is charged before the request is sent and is never refunded,
    including for failed, timed-out and refused-by-vendor requests.
    """

    def __init__(
        self, *,
        max_requests: int,
        reservation_per_request_usd: float | None,
        run_cost_limit_usd: float | None,
    ) -> None:
        self.max_requests = max_requests
        self.reservation = reservation_per_request_usd
        self.run_cost_limit = run_cost_limit_usd
        self.requests_sent = 0
        self.requests_refused = 0
        self.cost_used_usd = 0.0

    def plan_requests(self, count: int) -> bool:
        """Pre-run plan check against both limits before the first request.

        Args:
            count: Worst-case request count for the planned work.

        Returns:
            True when the count and its worst-case reservation fit; False
            records an application-budget refusal with no request sent.
        """
        if count < 0:
            raise ValueError("Planned request count must be nonnegative.")
        reservation = self.reservation or 0.0
        fits = (
            count <= self.max_requests
            and self.reservation is not None
            and count * reservation <= (self.run_cost_limit or 0.0) + 1e-9
        )
        if not fits:
            self.requests_refused += count
            return False
        return True

    def charge(self) -> bool:
        """Charge one never-refunded reservation before a request is sent.

        Returns:
            True to send; False when the request budget or cost limit no
            longer admits the reservation (the request is not sent), or when
            no reservation is configured at all (a missing reservation rings
            every request, never a free one).
        """
        if self.reservation is None:
            self.requests_refused += 1
            return False
        if self.requests_sent >= self.max_requests:
            self.requests_refused += 1
            return False
        reservation = self.reservation
        if self.cost_used_usd + reservation > (self.run_cost_limit or 0.0) + 1e-9:
            self.requests_refused += 1
            return False
        self.requests_sent += 1
        self.cost_used_usd += reservation
        return True

    def accounting(self) -> dict[str, float | int]:
        """Return the application-observed budget accounting of record."""
        return {
            "cost_limit_usd": self.run_cost_limit or 0.0,
            "cost_used_usd": self.cost_used_usd,
            "reservation_per_request_usd": self.reservation or 0.0,
            "requests_sent": self.requests_sent,
            "requests_refused": self.requests_refused,
            "basis": "configured_reservation",
        }


class _OwnedHttpBoundary:
    """Owned HTTP adapter: origin check, zero retries, bounded bodies.

    Args:
        settings: Validated settings providing the configured origin.
        ledger: Budget ledger charged before every actual HTTP request.
        adapter: The inner zero-retry transport adapter performing real I/O.
        seam: Optional documented test seam; never reachable from the live
            verification branch.
    """

    def __init__(
        self,
        settings: LangSmithSettings,
        ledger: _RequestLedger,
        adapter: requests.adapters.HTTPAdapter,
        *,
        seam: Callable[[list[dict[str, object]], object], _SeamContent] | None,
    ) -> None:
        self._settings = settings
        self._ledger = ledger
        self._adapter = adapter
        self._seam = seam
        self._live_deadline: float | None = None
        self._deadline_refused = False
        # Bounded per-request status of record: reset at the start of every
        # send and set only from a validated integer status code of an
        # actually received response, so a failure diagnostic can never
        # fabricate a status or reuse a stale earlier response's status.
        self.last_status_code: int | None = None
        # Bounded per-request validation classification of record: set only
        # from the bounded structured inspection of a 400/422 response body
        # (fixed allowlisted tokens; never vendor-derived strings) and reset
        # at the start of every send with the other per-request diagnostics.
        self.last_validation_category: str | None = None
        parts = urlsplit(settings.api_url or "")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        self._origin = (parts.scheme, parts.hostname or "", port)
        self.observed: list[dict[str, object]] = []

    def close(self) -> None:
        """Own nothing at session-close time; operations close their own socket.

        The session's public close loop iterates mounted adapters; this
        boundary holds no pooled connection, so closing it is a no-op and the
        SDK's exit hook performs no network work.
        """
        return None

    def send(self, request: object, **kwargs: object) -> requests.Response:
        """Run one request through the strict owned boundary.

        Args:
            request: Prepared request.
            **kwargs: Ignored; send policy is entirely owned here.

        Returns:
            A fully-read bounded response.

        Raises:
            LangSmithExportError: For refused origins, budget violations,
                redirects, oversized bodies and transport failures; retries
                are zero because the mounted adapter has none and this
                boundary never repeats a request.

        Attributes:
            last_refusal: Sanitized reason of the most recent refusal raised
                here (fixed ``RefusalSource`` identifier, reset per request).
            last_transport_category: Bounded sanitized transport category of
                the most recent transport-level failure (exception identity
                only; never its message or any payload).
        """
        # Diagnostics describe only the request being sent; reset per request
        # so a stale earlier refusal can never label a later failure.
        self.last_refusal: str | None = None
        self.last_transport_category: str | None = None
        self.last_status_code = None
        self.last_validation_category = None
        parsed = urlsplit(getattr(request, "url", ""))
        request_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        deadline = self._live_deadline
        if deadline is not None and _MONOTONIC_CLOCK() >= deadline:
            # Whole-run deadline: no new request may begin after exhaustion.
            self._deadline_refused = True
            raise self._refusal(RefusalSource.DEADLINE)
        if ((parsed.scheme, parsed.hostname, request_port) != self._origin
                or "@" in (parsed.netloc or "")):
            raise self._refusal(RefusalSource.TRANSPORT)
        if not self._ledger.charge():
            raise self._refusal(RefusalSource.BUDGET)
        if self._seam is not None:
            self.observed.append({
                "method": getattr(request, "method", ""),
                "url": getattr(request, "url", ""),
                "headers": dict(getattr(request, "headers", {}) or {}),
                "body": getattr(request, "body", None),
            })
            content = self._seam(self.observed, request)
            response = self._canned_response(request, content)
            # The canned seam response is the response of record here; its
            # validated status is captured exactly like a network response,
            # and a documented validation status is classified through the
            # same bounded owned-boundary classifier as a network response.
            status = getattr(response, "status_code", 0)
            if type(status) is int and 100 <= status <= 599:
                self.last_status_code = status
            if type(status) is int and status in _VALIDATION_STATUS_CODES:
                self.last_validation_category = _validation_category_of_body(
                    getattr(response, "_content", None))
            return response
        # ``requests.adapters.HTTPAdapter.send`` takes no allow_redirects
        # argument; the boundary owns redirect policy here: any 3xx is
        # returned by urllib3 un-followed and refused outright, so no redirect
        # — including one toward loopback — is ever followed.
        # The per-request timeout is forwarded explicitly on every send.
        send_kwargs = {
            "stream": True, "timeout": self._settings.request_timeout_seconds,
            "verify": True,
        }
        try:
            response = self._adapter.send(request, **send_kwargs)
        except Exception as exc:
            # Reservations are never refunded, including after failures. The
            # failure category is recorded from exception identity only.
            self.last_transport_category = _failure_category_of(exc)
            raise LangSmithExportError(RefusalSource.TRANSPORT) from None
        status = getattr(response, "status_code", 0)
        if type(status) is int and 100 <= status <= 599:
            self.last_status_code = status
        if isinstance(status, int) and 300 <= status < 400:
            response.close()
            raise self._refusal(RefusalSource.REDIRECT)
        response = self._read_bounded(response)
        if type(status) is int and status in _VALIDATION_STATUS_CODES:
            # Bounded structured inspection of the rejected body, at the
            # owned boundary and before any SDK exception transformation.
            self.last_validation_category = _validation_category_of_body(
                getattr(response, "_content", None))
        return response

    def _refusal(self, reason: str) -> LangSmithExportError:
        """Record and return one sanitized boundary refusal of record."""
        self.last_refusal = reason
        return LangSmithExportError(reason)

    def _canned_response(
        self, prepared: object, content: _SeamContent
    ) -> requests.Response:
        """Deterministic in-process response for the reserved test origin.

        The seam may return ``None``/bytes for a 200 response or an exact
        ``(status, body)`` tuple carrying one validated HTTP status, which is
        how the reserved test origin produces status-coded protocol fixtures
        (for example a conflict response). Nothing here reaches the network.
        """
        response = requests.Response()
        response.status_code = 200
        if type(content) is tuple:
            status, content = content
            if type(status) is not int or not 100 <= status <= 599:
                raise LangSmithExportError(RefusalSource.MALFORMED_PLAN)
            response.status_code = status
        response._content = b"{}" if content is None else content
        response.headers["Content-Type"] = "application/json"
        response.request = prepared
        return response

    def _read_bounded(self, response: requests.Response) -> requests.Response:
        """Read one response body up to the fixed response-size ceiling."""
        header = response.headers.get("Content-Length")
        if header is not None and int(header) > MAX_RESPONSE_BODY_BYTES:
            response.close()
            raise self._refusal(RefusalSource.OVERSIZED_RESPONSE)
        data = b""
        while len(data) <= MAX_RESPONSE_BODY_BYTES:
            try:
                chunk = response.raw.read(65_536, decode_content=True)
            except Exception as exc:
                response.close()
                self.last_transport_category = _failure_category_of(exc)
                raise LangSmithExportError(RefusalSource.TRANSPORT) from None
            if not chunk:
                break
            data += chunk
        if len(data) > MAX_RESPONSE_BODY_BYTES:
            response.close()
            raise self._refusal(RefusalSource.OVERSIZED_RESPONSE)
        response._content = data
        response._content_consumed = True
        response.raw.release_conn()
        return response


class LangSmithSdkTransport(LangSmithTransport):
    """Real SDK-backed transport over a strictly owned HTTP session.

    Blocking operations (submit, readback, close) run on the shared tracked
    worker lane; construction starts no SDK/provider tracing worker. The owned
    HTTP boundary enforces the configured origin, zero retries and bounded
    responses; every actual HTTP request is charged to the ledger, including
    SDK-internal requests such as server-info lookups.
    """

    evidence_class = EvidenceClass.MOCKED_PROVIDER_CONTRACT

    def __init__(
        self,
        settings: LangSmithSettings,
        *,
        runtime: object | None = None,
        in_process_seam: Callable[[list[dict[str, object]], object], _SeamContent] | None = None,
        opt_in: bool = False,
    ) -> None:
        """Construct the SDK transport.

        Args:
            settings: Validated, enabled, budgeted LangSmith settings.
            runtime: Required live runtime settings for real construction.
            in_process_seam: Optional documented test seam; receives the
                observed-request log and each prepared request, and may return
                canned response bytes. Only mountable for the reserved
                non-routable test origin and never reached by the live
                verification branch, which accepts no caller-supplied anything.
            opt_in: Explicit live-call opt-in, required for real construction
                and forwarded to the activation gate unmodified.

        Raises:
            ConfigurationError: Without explicit live settings, SDK binding,
                explicit opt-in or a qualifying endpoint.
        """
        if in_process_seam is not None and not _seam_origin(settings.api_url):
            raise ConfigurationError(
                "The in-process seam is reserved for the non-routable test origin."
            )
        if in_process_seam is not None:
            require_live_langsmith(runtime, settings, opt_in=opt_in)
        elif runtime is None or not require_live_langsmith(runtime, settings, opt_in=opt_in):
            raise ConfigurationError(
                "Network LangSmith export requires explicit live settings."
            )
        self._settings = settings
        self._seam = in_process_seam
        self._exported_runs: set[str] = set()
        self._last_operation: str | None = None
        self._last_http_status: str | None = None
        self._last_failed_operation: str | None = None
        self._ledger = _RequestLedger(
            max_requests=settings.max_http_requests,
            reservation_per_request_usd=settings.reservation_per_request_usd,
            run_cost_limit_usd=settings.run_cost_limit_usd,
        )
        self._initialize(settings)

    def _initialize(self, settings: LangSmithSettings) -> None:
        """Import the SDK lazily and construct the strictly owned boundary."""
        import langsmith.utils as langsmith_utils
        from langsmith import Client

        if (
            not settings.enabled
            or settings.api_key is None
            or settings.api_url is None
        ):
            raise ConfigurationError(
                "LangSmith transport requires enabled, complete settings."
            )
        # Endpoint qualification precedes anything: no client construction and
        # no credential is unwrapped before the URL itself qualifies. HTTPS
        # endpoints pass full bounded qualification; loopback HTTP endpoints
        # are permitted only as documented test origins (never by the live
        # verification branch, which qualifies before constructing anything).
        parts = urlsplit(settings.api_url)
        reserved_seam_origin = _seam_origin(settings.api_url)
        # Live-provenance qualification: only the owned, non-seam HTTPS
        # construction path that passed full bounded endpoint qualification
        # may carry the flag that grants live_vendor mint authority.
        self._live_qualified = False
        if reserved_seam_origin:
            pass  # The documented non-routable test seam origin only.
        elif parts.scheme == "https":
            qualify_https_endpoint(settings.api_url)
            # Qualification succeeded on a syntactically remote HTTPS origin.
            self._live_qualified = settings.is_remote_https_endpoint()
        elif not (
            parts.scheme == "http"
            and parts.hostname is not None
            and parts.hostname in {"127.0.0.1", "::1"}
        ):
            raise ConfigurationError(
                "LangSmith transport requires a qualifying endpoint."
            )
        session = requests.Session()
        session.trust_env = False
        self._session = session
        self._log_filter = _SecretLogFilter((settings.api_key.get_secret_value(),))
        self._loggers = _descendant_langsmith_loggers()
        for logger in self._loggers:
            logger.addFilter(self._log_filter)
        zero_retry = langsmith_utils.Retry(
            total=0, connect=0, read=0, redirect=0, status=0, other=0,
            raise_on_status=False, raise_on_redirect=False,
        )
        self._adapter = requests.adapters.HTTPAdapter(max_retries=0)
        self._boundary = _OwnedHttpBoundary(
            settings, self._ledger, self._adapter, seam=self._seam,
        )
        try:
            self._client = Client(
                api_url=settings.api_url,
                api_key=settings.api_key.get_secret_value(),
                retry_config=zero_retry,
                timeout_ms=settings.request_timeout_seconds * 1000,
                session=session,
                auto_batch_tracing=False,
                disable_prompt_cache=True,
                workspace_id=str(settings.workspace_id)
                if settings.workspace_id is not None else None,
            )
        except Exception:
            self._detach()
            raise ConfigurationError("LangSmith client construction failed.") from None
        # The SDK mounts its own retrying adapter after ours; re-mounting the
        # owned zero-retry, origin-checking boundary makes it the last mount
        # at the same prefix, and therefore the adapter the session uses.
        session.mount("http://", self._boundary)
        session.mount("https://", self._boundary)
        self._last_refusal: str | None = None
        self._last_category: str | None = None
        self._closed = False
        self._close_attempted = False
        self._close_result = False

    def _detach(self) -> None:
        for logger in self._loggers:
            logger.removeFilter(self._log_filter)

    @property
    def last_refusal(self) -> str | None:
        """Return the sanitized refusal reason of the most recent failure.

        The value is a fixed secret-free ``RefusalSource`` identifier; it is
        diagnostic evidence of record and carries no vendor message, body,
        header or credential content. ``None`` before any refusal.
        """
        return self._last_refusal

    @property
    def failure_category(self) -> str | None:
        """Return the bounded sanitized category of the most recent failure.

        The value is one of the fixed allowlisted identifiers in
        ``_FAILURE_CATEGORIES`` (literally ``"unknown"`` when the underlying
        cause is not classifiable) or ``None`` before any failure. It is
        derived from exception identity, application-owned refusal reasons
        and the owned boundary's bounded 400/422 validation classifier only;
        exception messages and headers are never read or rendered, and the
        validation classifier emits only fixed allowlisted tokens (never any
        vendor-derived string).
        """
        return self._last_category

    @property
    def http_status_class(self) -> str | None:
        """Return the bounded status class of the most recent failed response.

        The value is a fixed allowlisted identifier in ``_HTTP_STATUS_CLASSES``
        (or ``None`` when no validated HTTP status was observed for the failed
        request). It is derived only from a validated integer status code read
        at the application-owned HTTP boundary for the request of record;
        never from exception message text, headers, bodies, and never
        fabricated or reused from an earlier request.
        """
        return self._last_http_status

    @property
    def failed_operation(self) -> str | None:
        """Return the bounded operation identifier of the most recent failure.

        The value is one of the fixed application-owned identifiers in
        ``_OPERATIONS`` (or ``None``); it is assigned only where the
        application itself established which native operation failed (the
        exception escaped while that operation was executing, or the owned
        boundary refused that operation's request) and carries no URL,
        payload or vendor content.
        """
        return self._last_failed_operation

    def _record_refusal(self, reason: str) -> LangSmithExportError:
        """Record and return one sanitized refusal of record."""
        self._last_refusal = reason
        self._last_category = _REFUSAL_CATEGORIES[reason]
        # Application-policy refusals carry no HTTP status or operation of
        # record: no request-level status established them. The operation
        # attribution is also withheld for policy refusals decided on
        # already-read state, where no native request failed.
        if reason in _POLICY_REFUSALS:
            self._last_operation = None
        self._last_failed_operation = _bounded_operation(self._last_operation)
        return LangSmithExportError(reason)

    def _record_transport_failure(self, exc: BaseException) -> str:
        """Record one sanitized transport-level failure and return its category.

        The owned boundary's per-request refusal of record wins when present
        (it raised the refusal that the SDK wrapped into an opaque error); the
        exception's own bounded identity classification is the fallback.
        Unclassifiable failures remain honestly ``unknown``. The bounded
        status class and failed-operation identifier are recorded from the
        boundary's validated per-request state for the request of record only.
        """
        boundary_status = getattr(self._boundary, "last_status_code", None)
        self._last_http_status = _http_status_class_of(boundary_status)
        boundary_reason = getattr(self._boundary, "last_refusal", None)
        if type(boundary_reason) is str:
            # The application-owned boundary refusal is the refusal of record
            # for the failed request; the raised transport error is only the
            # sanitized wrapper the SDK forced on it.
            self._last_refusal = boundary_reason
            self._last_category = _REFUSAL_CATEGORIES[boundary_reason]
        else:
            self._last_refusal = RefusalSource.TRANSPORT
            # The owned boundary's bounded validation classification of the
            # rejected request wins over identity classification: it is
            # derived from the actual received 400/422 response at the
            # application-owned boundary, where the pinned SDK collapses the
            # response into an opaque error whose type name cannot
            # distinguish documented validation rejections.
            validation_category = getattr(
                self._boundary, "last_validation_category", None)
            boundary_category = getattr(self._boundary, "last_transport_category", None)
            self._last_category = (
                validation_category
                if type(validation_category) is str
                and validation_category in _FAILURE_CATEGORIES
                else _bounded_category(boundary_category)
                if type(boundary_category) is str else _failure_category_of(exc)
            )
        self._last_failed_operation = _bounded_operation(self._last_operation)
        return self._last_category

    def submit_plan(self, plan: LangSmithExportPlan) -> None:
        """Blocking strict execution of one plan; retries are exactly zero.

        Args:
            plan: The deterministic export plan.

        Raises:
            LangSmithExportError: With a fixed refusal reason, never content.
        """
        if self._closed:
            raise self._record_refusal(RefusalSource.CLOSED)
        if plan.run_id in self._exported_runs:
            # A repeated export of the same run is refused without requests.
            raise self._record_refusal(RefusalSource.REPEAT_EXPORT)
        # Diagnostics describe only this submission; reset so a stale earlier
        # failure can never label this one.
        self._last_operation = None
        self._last_http_status = None
        self._last_failed_operation = None
        self._last_category = None
        try:
            self._execute_plan(plan)
        except LangSmithExportError as exc:
            self._record_refusal(exc.reason)
            raise
        except Exception as exc:
            self._record_transport_failure(exc)
            raise LangSmithExportError(RefusalSource.TRANSPORT) from None
        self._exported_runs.add(plan.run_id)

    def _execute_plan(self, plan: LangSmithExportPlan) -> None:
        """Run the reconciled dataset/project/run/feedback sequence exactly once.

        Existing deterministic vendor state is reconciled idempotently under
        the accepted contract: equivalent existing examples are reused (never
        re-created), only authorized missing work is created, and
        incompatible existing state fails closed without overwriting or
        deleting anything. Conflicting project creations are reconciled by one
        bounded verification read; a conflict that cannot be confirmed
        equivalent fails closed. A tolerated run conflict is confirmed by one
        bounded read of that run's deterministic identifier, so a
        pre-existing run is never accepted merely because the pinned SDK
        suppressed its conflict. Conflicting feedback creations are
        reconciled by one bounded read of the plan's feedback state.
        """
        from langsmith.utils import LangSmithConflictError, LangSmithNotFoundError

        client = self._client
        self._last_operation = "dataset_lookup"
        existing = client.has_dataset(dataset_name=plan.dataset_name)
        self._last_operation = "dataset_read" if existing else "dataset_create"
        fetched = (
            client.read_dataset(dataset_name=plan.dataset_name)
            if existing else client.create_dataset(
                plan.dataset_name,
                description=plan.dataset_description,
                metadata=dict(plan.dataset_metadata),
            )
        )
        if existing:
            metadata = getattr(fetched, "metadata", None)
            digest = metadata.get("dataset_digest") if isinstance(metadata, dict) else None
            if digest is not None and digest != plan.dataset_metadata["dataset_digest"]:
                raise LangSmithExportError(RefusalSource.DATASET_MISMATCH)
        dataset_id = getattr(fetched, "id", None)
        if not dataset_id:
            raise LangSmithExportError(RefusalSource.MALFORMED_PLAN)
        missing = plan.examples
        if existing:
            # Bounded reconciliation read of the existing dataset (the same
            # one-page read convention as the accepted read-back).
            self._last_operation = "examples_list"
            existing_rows = list(client.list_examples(dataset_id=dataset_id, limit=128))
            missing = _reconcile_examples(plan.examples, existing_rows)
        if missing:
            self._last_operation = "examples_create"
            try:
                client.create_examples(
                    dataset_id=dataset_id,
                    examples=[
                        {
                            "id": example.example_id,
                            "inputs": dict(example.inputs),
                            "outputs": dict(example.outputs),
                            "metadata": dict(example.metadata),
                        }
                        for example in missing
                    ],
                )
            except LangSmithConflictError:
                # A concurrent or duplicate creation conflict is never
                # treated as success: one bounded re-reconciliation read
                # either confirms equivalent existing state or fails closed.
                self._last_operation = "examples_list"
                rows = list(client.list_examples(dataset_id=dataset_id, limit=128))
                if _reconcile_examples(plan.examples, rows):
                    raise LangSmithExportError(
                        RefusalSource.EXISTING_RECORD_CONFLICT
                    ) from None
        self._last_operation = "project_create"
        try:
            client.create_project(
                plan.project_name,
                reference_dataset_id=dataset_id,
                description="Module7 evaluation evidence export",
            )
        except LangSmithConflictError:
            # The deterministic project name already exists vendor-side;
            # confirm it is the same experiment before reusing it.
            self._last_operation = "project_lookup"
            project = client.read_project(project_name=plan.project_name)
            if str(getattr(project, "reference_dataset_id", "")) != str(dataset_id):
                raise LangSmithExportError(
                    RefusalSource.EXISTING_RECORD_CONFLICT
                ) from None
        for fragment in plan.runs:
            self._last_operation = "run_create"
            # A created run is a root run. The documented run ordering
            # representation is one segment per run, formatted
            # ``<run start time in %Y%m%dT%H%M%S%fZ><run id>`` — the same
            # construction the pinned SDK itself uses for a root run
            # (``langsmith/run_trees.py`` ``_create_current_dotted_order``)
            # and in the vendor's own REST tracing example. The serialized
            # invariants are: the run id is the last 36 characters of the
            # dotted order, the trace id is the first (and here only) UUID
            # in it, and the segment timestamp is the run's own start time.
            # Supplying ``trace_id`` without a ``dotted_order`` leaves the
            # documented ordering representation missing — the vendor
            # rejected exactly that payload class with an HTTP 400 whose
            # bounded content classified ``validation_dotted_order``
            # (Step 296) — so the run create supplies its start time and
            # the matching dotted order together.
            start_time = datetime.now(UTC)
            client.create_run(
                fragment.name,
                dict(fragment.inputs),
                "chain",
                project_name=plan.project_name,
                outputs=dict(fragment.outputs),
                # Run correlation metadata travels in ``extra.metadata``:
                # that is the pinned SDK's Run schema location for run
                # metadata (the ``metadata`` property reads
                # ``extra["metadata"]``), and the published server run
                # schema has no top-level metadata field.
                extra={"metadata": dict(fragment.metadata)},
                id=fragment.run_id,
                trace_id=fragment.trace_id,
                reference_example_id=fragment.reference_example_id,
                start_time=start_time,
                dotted_order=(
                    f"{start_time:%Y%m%dT%H%M%S%fZ}{fragment.run_id}"
                ),
            )
            if getattr(self._boundary, "last_status_code", None) == 409:
                # The pinned SDK suppresses the conflict for an already
                # existing deterministic run id. That suppression is not a
                # confirmation: the pre-existing run is read once (one
                # bounded read by its deterministic identifier, never a
                # search or a listing) and must be materially equivalent to
                # the planned run before the export may continue.
                self._last_operation = "run_lookup"
                try:
                    existing_run = client.read_run(fragment.run_id)
                except LangSmithNotFoundError:
                    raise LangSmithExportError(
                        RefusalSource.EXISTING_RECORD_CONFLICT
                    ) from None
                if not _equivalent_run(existing_run, fragment):
                    raise LangSmithExportError(
                        RefusalSource.EXISTING_RECORD_CONFLICT
                    ) from None
        self._create_feedback(client, plan)

    def _create_feedback(
        self, client: object, plan: LangSmithExportPlan
    ) -> None:
        """Create the plan's feedback records, reconciling existing state once.

        A repeated deterministic feedback id conflicts and the pinned SDK does
        not tolerate that conflict, so it is caught here. The conflict is not
        treated as success: one bounded reconciliation read confirms the
        plan's whole feedback state at once — the same one-page convention and
        the same typed comparison the accepted read-back uses — instead of one
        read per conflicting record. Equivalent existing records are reused
        without a write, records the bounded read shows as absent are created
        once, and an inequivalent existing record fails closed and is never
        overwritten or deleted.

        Args:
            client: The owned SDK client.
            plan: The deterministic export plan.

        Raises:
            LangSmithExportError: With ``existing_record_conflict`` when the
                existing feedback state cannot be confirmed equivalent.
        """
        from langsmith.utils import LangSmithConflictError

        reconciled: dict[str, object] | None = None
        for fragment in plan.feedback:
            if reconciled is None:
                self._last_operation = "feedback_create"
                try:
                    client.create_feedback(
                        run_id=fragment.run_id,
                        key=fragment.key,
                        score=fragment.score,
                        feedback_id=fragment.feedback_id,
                        source_info=dict(fragment.source_info),
                        stop_after_attempt=1,
                    )
                    continue
                except LangSmithConflictError:
                    pass
                # One bounded reconciliation read confirms the whole plan's
                # feedback state instead of one read per conflicting record.
                self._last_operation = "feedback_reconcile"
                reconciled = {
                    str(getattr(row, "id", "")): row
                    for row in client.list_feedback(
                        run_ids=[item.run_id for item in plan.runs], limit=128
                    )
                }
            row = reconciled.get(fragment.feedback_id)
            if row is None:
                # The bounded reconciliation read shows this record as absent:
                # it is created once, and a further conflict is not silently
                # tolerated.
                self._last_operation = "feedback_create"
                try:
                    client.create_feedback(
                        run_id=fragment.run_id,
                        key=fragment.key,
                        score=fragment.score,
                        feedback_id=fragment.feedback_id,
                        source_info=dict(fragment.source_info),
                        stop_after_attempt=1,
                    )
                except LangSmithConflictError:
                    raise LangSmithExportError(
                        RefusalSource.EXISTING_RECORD_CONFLICT
                    ) from None
                continue
            if not _equivalent_feedback(row, fragment):
                raise LangSmithExportError(
                    RefusalSource.EXISTING_RECORD_CONFLICT
                ) from None
            # An equivalent existing record is reused without a write.

    def read_back(self, plan: LangSmithExportPlan) -> dict[str, int]:
        """Bounded readback of exported examples and feedback.

        Args:
            plan: The compared plan.

        Returns:
            Typed matched counts for the caller's deterministic comparison
            against the local A values.

        Raises:
            LangSmithExportError: With a fixed refusal reason.
        """
        if self._closed:
            raise self._record_refusal(RefusalSource.CLOSED)
        # Diagnostics describe only this read-back; reset per attempt.
        self._last_operation = None
        self._last_http_status = None
        self._last_failed_operation = None
        self._last_category = None
        try:
            self._last_operation = "readback_dataset_read"
            dataset = self._client.read_dataset(dataset_name=plan.dataset_name)
            dataset_id = dataset.id
            self._last_operation = "readback_examples_list"
            examples = list(self._client.list_examples(dataset_id=dataset_id, limit=128))
            self._last_operation = "readback_feedback_list"
            feedbacks = list(
                self._client.list_feedback(run_ids=[f.run_id for f in plan.runs], limit=128)
            )
        except LangSmithExportError as exc:
            self._record_refusal(exc.reason)
            raise
        except Exception as exc:
            self._record_transport_failure(exc)
            raise LangSmithExportError(RefusalSource.TRANSPORT) from None
        matches: dict[str, str] = {
            example.example_id: example.inputs["input_digest"]
            for example in plan.examples
        }
        found_examples = sum(
            1 for row in examples
            if isinstance(row.inputs, dict)
            and row.inputs.get("input_digest") == matches.get(str(row.id))
        )
        expected: dict[str, tuple[str, str, float, str]] = {
            fragment.feedback_id: (
                fragment.run_id, fragment.key, fragment.score,
                fragment.source_info["evaluation_id"],
            )
            for fragment in plan.feedback
        }
        found_feedback = 0
        for row in feedbacks:
            source = row.feedback_source
            info = source.metadata if source is not None else None
            if not isinstance(info, dict):
                continue
            recorded = expected.get(str(row.id))
            if (
                recorded is not None
                and str(row.run_id) == recorded[0]
                and row.key == recorded[1]
                and row.score == recorded[2]
                and str(info.get("evaluation_id", "")) == recorded[3]
            ):
                found_feedback += 1
        return {"examples": found_examples, "feedback": found_feedback}
    def close(self) -> bool:
        """Close the owned session through public APIs; safe to repeat."""
        if self._close_attempted:
            return self._close_result
        self._close_attempted = True
        try:
            self._session.close()
        except Exception:
            self._close_result = False
        else:
            self._closed = True
            self._detach()
            self._close_result = True
        return self._close_result

    def accounting(self) -> dict[str, float | int]:
        """Return the application-owned request/cost accounting of record."""
        return self._ledger.accounting()


def _seam_origin(api_url: str | None) -> bool:
    """Return whether the endpoint is the reserved non-routable test origin."""
    if api_url is None:
        return False
    parts = urlsplit(api_url)
    return parts.hostname == _RESERVED_TEST_ORIGIN_HOST


def _descendant_langsmith_loggers() -> list[logging.Logger]:
    """Enumerate the LangSmith logger tree for containment, explicitly.

    Returns:
        Handles of the ``langsmith`` root logger, every enumerated
        ``langsmith.*`` descendant and the explicit ``langsmith.client``
        logger, so records emitted by descendant loggers cannot bypass
        sanitization by being logged to a child rather than the parent.
    """
    names = {"langsmith", "langsmith.client"}
    for name in logging.Logger.manager.loggerDict:
        if isinstance(name, str) and name.startswith("langsmith"):
            names.add(name)
    return [logging.getLogger(name) for name in sorted(names)]


async def submit_plan_bounded(
    transport: LangSmithTransport,
    plan: LangSmithExportPlan,
    timeout: float,
) -> tuple[str, None, threading.Thread]:
    """Submit one plan on the tracked lane, bounded by the caller.

    Args:
        transport: Trusted transport (SDK-backed or deterministic fake).
        plan: The deterministic export plan.
        timeout: Whole-submit wait bound in seconds.

    Returns:
        ("ok", None, thread) when completed; ("timeout", None, thread) leaves
        ownership retained and never upgrades the operation to complete;
        ("failed", None, thread) and ("busy", None, thread) per the shared
        lane. The thread handle is returned for lifecycle observation.
    """
    return await _run_bounded(lambda: transport.submit_plan(plan), timeout, owner=transport)


async def read_back_bounded(
    transport: LangSmithTransport,
    plan: LangSmithExportPlan,
    timeout: float,
) -> tuple[str, dict[str, int] | None, threading.Thread]:
    """Read back one plan on the tracked lane, bounded by the caller.

    Args:
        transport: Trusted transport.
        plan: The exported plan; guides typed readback expectations.
        timeout: Whole-readback wait bound in seconds.

    Returns:
        ("ok", counts, thread), ("timeout", None, thread),
        ("failed", None, thread) or ("busy", None, thread).
    """
    return await _run_bounded(lambda: transport.read_back(plan), timeout, owner=transport)


async def close_bounded(
    transport: LangSmithTransport, timeout: float
) -> tuple[str, bool | None, threading.Thread]:
    """Close a transport on the tracked lane, bounded by the caller.

    Args:
        transport: Trusted transport.
        timeout: Close wait bound in seconds.

    Returns:
        ("ok", True, thread) when cleanly closed; ("timeout"/"busy", None,
        thread) leaves ownership unresolved and reports close_busy;
        ("failed", False, thread).
    """
    return await _run_bounded(transport.close, timeout, owner=transport)


@dataclass(frozen=True, slots=True)
class LiveVerificationResult:
    """Live verification evidence; live_vendor only after the confirmed chain.

    Attributes:
        outcome: Fixed outcome label of record.
        evidence_class: live_vendor only from the owned confirmed chain.
        run_id: Local run identifier of record.
        report_digest: Digest of the canonical local benchmark report.
        exported_subset: The declared exported scenario selection.
        expected_examples/confirmed_examples: Readback comparison counts.
        expected_feedback/confirmed_feedback: Readback comparison counts.
        close_state: Bounded close state of record.
        evidence: Credential-free evidence fragment; never a live claim. The
            ``request_accounting`` entry carries the ledger's authoritative
            request/cost accounting when a ledger exists; its absence means
            the accounting is unavailable, never that zero requests were sent.
        failure_stage: Sanitized stage of a failed or unresolved run
            ("budget_planning", "submit", "readback" or "deadline"), set only
            where the actual execution state establishes the stage; None on
            confirmed outcomes.
        failure_category: Bounded sanitized failure category from the fixed
            allowlist in ``_FAILURE_CATEGORIES`` (literally "unknown" when the
            underlying cause is not classifiable), set only on failed and
            unresolved outcomes; never a vendor message or payload. For a
            rejected 400/422 request the value may be a fixed ``validation_*``
            token derived by the owned boundary's bounded structured
            inspection of the response body (documented field literals and
            shapes only; never any vendor-derived string).
        http_status_class: Bounded sanitized HTTP status class from the fixed
            allowlist in ``_HTTP_STATUS_CLASSES``, set only where a validated
            status was observed at the owned HTTP boundary for the failed
            request of record; None when unavailable, never fabricated.
        failed_operation: Bounded application-owned operation identifier from
            the fixed allowlist in ``_OPERATIONS``, set only where the
            application established which native operation failed; None when
            attribution is not established.
    """

    outcome: str
    evidence_class: EvidenceClass | None
    run_id: UUID
    report_digest: str
    exported_subset: tuple[str, ...] | None
    expected_examples: int
    confirmed_examples: int
    expected_feedback: int
    confirmed_feedback: int
    close_state: str
    evidence: dict[str, object] = field(default_factory=dict)
    failure_stage: str | None = None
    failure_category: str | None = None
    http_status_class: str | None = None
    failed_operation: str | None = None


def _reconciled_result(
    result: LiveVerificationResult, close_label: str
) -> LiveVerificationResult:
    """Rebuild a non-confirmed result after transport closure, unupgraded.

    The reconciliation preserves every material diagnostic fact of record —
    outcome, identifiers, comparison counts, the available request-ledger
    accounting and the sanitized failure stage/category — while clearing the
    evidence class: a non-confirmed or uncleanly closed run is never
    ``live_vendor`` and never loses its available accounting.

    Args:
        result: The execution result produced before the close decision.
        close_label: The fixed close label decided by the whole-branch owner.

    Returns:
        The reconciled result with ``evidence_class=None`` and the retained
        evidence and diagnostics.
    """
    return LiveVerificationResult(
        outcome=result.outcome,
        evidence_class=None,
        run_id=result.run_id,
        report_digest=result.report_digest,
        exported_subset=result.exported_subset,
        expected_examples=result.expected_examples,
        confirmed_examples=result.confirmed_examples,
        expected_feedback=result.expected_feedback,
        confirmed_feedback=result.confirmed_feedback,
        close_state=close_label,
        evidence=result.evidence,
        failure_stage=result.failure_stage,
        failure_category=result.failure_category,
        http_status_class=result.http_status_class,
        failed_operation=result.failed_operation,
    )


def _qualified_live_provenance(transport: object) -> bool:
    """Return whether this transport may carry ``live_vendor`` provenance.

    Qualification is application-owned and independent of any caller,
    provider or transport claim: only the exact owned SDK transport class,
    constructed through its own HTTPS path that passed full bounded endpoint
    qualification, without any mounted seam, on a syntactically remote
    endpoint, can ever qualify. Fakes, seams, local servers, subclasses and
    caller-supplied evidence labels can never satisfy it.

    Args:
        transport: The transport whose provenance is being judged.

    Returns:
        True only for a fully provenance-qualified owned live transport.
    """
    if type(transport) is not LangSmithSdkTransport:
        return False
    if getattr(transport, "_live_qualified", False) is not True:
        return False
    if transport._seam is not None:
        return False
    settings = transport._settings
    if not settings.is_remote_https_endpoint():
        return False
    return not _seam_origin(settings.api_url)


def run_live_langsmith_verification(
    runtime: object,
    settings: LangSmithSettings,
    *,
    opt_in: bool,
) -> LiveVerificationResult:
    """Run the complete owned LangSmith live verification branch.

    Everything is constructed inside this boundary: no caller-supplied
    transport, session, adapter, client or factory is accepted. Loopback and
    HTTP endpoints cannot proceed; the deterministic benchmark runs locally
    first; the worst-case budget plan must fit before the first request; a
    timeout of a required operation unresolves the run (never confirmed).

    Args:
        runtime: Accepted Story 1 live runtime settings.
        settings: Enabled, complete, budgeted LangSmith settings.
        opt_in: Explicit live-call opt-in, separate from configuration.

    Returns:
        Verification evidence; ``live_vendor`` only when the owned chain
        completes with matching typed readback on a qualifying endpoint.

    Raises:
        ConfigurationError: Without explicit opt-in, complete activation gates
            or a qualifying non-loopback HTTPS endpoint.
    """
    if not opt_in:
        raise ConfigurationError("Live LangSmith verification requires explicit opt-in.")
    if not require_live_langsmith(runtime, settings, opt_in=opt_in):
        raise ConfigurationError("Live LangSmith verification requires enabled settings.")
    if not settings.is_remote_https_endpoint():
        raise ConfigurationError(
            "Live LangSmith verification requires a non-loopback HTTPS endpoint."
        )
    qualify_https_endpoint(settings.api_url)

    # Whole-run live deadline: begins at this accepted live-operation
    # boundary and covers submission, readback and wait behavior below.
    deadline: float | None = (
        _MONOTONIC_CLOCK() + settings.live_deadline_seconds
    )

    from .evaluation_benchmark import BenchmarkRunner, benchmark_report
    from .evaluation_contracts import canonical_digest
    from .evaluation_dataset import load_benchmark_dataset
    from .evaluation_engine import EvaluationEngine
    from .evaluation_target import ReferenceTarget

    dataset = load_benchmark_dataset()
    runner = BenchmarkRunner(EvaluationEngine())
    benchmark = asyncio.run(runner.run_full(
        dataset,
        target_factory=ReferenceTarget.build,
        target_id="reference_default",
        target_version=1,
    ))
    digest = canonical_digest(benchmark_report(benchmark.run, None, None))
    subset: tuple[str, ...] | None = None
    if len(dataset.scenario_ids) > settings.max_exported_scenarios:
        subset = tuple(sorted(dataset.scenario_ids)[: settings.max_exported_scenarios])
    plan = build_export_plan(
        benchmark.run.result, dataset, settings,
        report_digest=digest, exported_subset=subset,
    )
    ledger = _RequestLedger(
        max_requests=settings.max_http_requests,
        reservation_per_request_usd=settings.reservation_per_request_usd,
        run_cost_limit_usd=settings.run_cost_limit_usd,
    )
    if not ledger.plan_requests(
        plan.worst_case_requests(readback_attempts=settings.readback_attempts)
    ):
        # Pre-transmission refusal: no transport exists yet and no request is
        # ever sent; the planning ledger's own accounting is of record.
        return LiveVerificationResult(
            outcome=RefusalSource.BUDGET,
            evidence_class=None,
            run_id=benchmark.run.result.run_id,
            report_digest=digest,
            exported_subset=subset,
            expected_examples=len(plan.examples),
            confirmed_examples=0,
            expected_feedback=len(plan.feedback),
            confirmed_feedback=0,
            close_state="not_started",
            evidence=ledger.accounting(),
            failure_stage="budget_planning",
            failure_category="budget_refused",
        )
    transport = LangSmithSdkTransport(settings, runtime=runtime, opt_in=opt_in)
    transport._boundary._live_deadline = deadline
    result = _execute_live(
        transport, plan, benchmark, digest, subset, deadline=deadline
    )
    close_label = asyncio.run(
        _close_state(transport, settings.lifecycle_timeout_seconds)
    )
    if close_label == "busy":
        close_label = "close_busy"
    if result.outcome != "confirmed" or close_label != "closed":
        result = _reconciled_result(result, close_label)
    elif _qualified_live_provenance(transport):
        # The only live_vendor mint in the application: the owned chain,
        # after qualification, confirmed behave and cleanly closed, upgrades
        # the confirmed execution to live_vendor provenance here.
        result = LiveVerificationResult(
            outcome=result.outcome,
            evidence_class=EvidenceClass.LIVE_VENDOR,
            run_id=result.run_id,
            report_digest=result.report_digest,
            exported_subset=result.exported_subset,
            expected_examples=result.expected_examples,
            confirmed_examples=result.confirmed_examples,
            expected_feedback=result.expected_feedback,
            confirmed_feedback=result.confirmed_feedback,
            close_state=close_label,
            evidence=result.evidence,
            failure_stage=result.failure_stage,
            failure_category=result.failure_category,
            http_status_class=result.http_status_class,
            failed_operation=result.failed_operation,
        )
    # Confirmed behavior on an unqualified transport stays capped at the
    # mocked/provider contract as produced by ``_execute_live``.
    return result


def _deadline_timeout_result(
    transport: LangSmithSdkTransport,
    plan: LangSmithExportPlan,
    digest: str,
    subset: tuple[str, ...] | None,
) -> LiveVerificationResult:
    """Build the fixed ``timeout_unresolved`` whole-run deadline result.

    Args:
        transport: The owned SDK transport whose accounting is retained.
        plan: The deterministic export plan (expected counts).
        digest: Canonical local benchmark report digest.
        subset: The declared exported scenario selection.

    Returns:
        Unresolved evidence; the deadline never mints ``live_vendor`` and the
        request ledger is never refunded.
    """
    return LiveVerificationResult(
        outcome="timeout_unresolved",
        evidence_class=None,
        run_id=plan.run_id,
        report_digest=digest,
        exported_subset=subset,
        expected_examples=len(plan.examples),
        confirmed_examples=0,
        expected_feedback=len(plan.feedback),
        confirmed_feedback=0,
        close_state="unresolved",
        evidence={"request_accounting": transport.accounting()},
        failure_stage="deadline",
        failure_category="timeout",
    )


def _exhausted(transport: LangSmithSdkTransport, deadline: float | None) -> bool:
    """Return whether the whole-run deadline is exhausted (or was refused)."""
    boundary = getattr(transport, "_boundary", None)
    if boundary is not None and boundary._deadline_refused:
        return True
    return deadline is not None and _MONOTONIC_CLOCK() >= deadline


def _execute_live(
    transport: LangSmithSdkTransport,
    plan: LangSmithExportPlan,
    benchmark: object,
    digest: str,
    subset: tuple[str, ...] | None,
    *,
    deadline: float | None,
) -> LiveVerificationResult:
    """Run submit and bounded readback without close ownership decisions.

    Args:
        transport: The owned SDK transport (constructed inside the branch).
        plan: The deterministic export plan.
        benchmark: The local benchmark output of record.
        digest: Canonical local benchmark report digest.
        subset: The declared exported scenario selection.
        deadline: Whole-run live deadline (monotonic reading), or None.

    Returns:
        Verification evidence with close_state deliberately left unresolved;
        closing is decided by the whole-branch owner afterwards. No new
        request may begin after the deadline; exhaustion reports the fixed
        safe ``timeout_unresolved`` status and never mints ``live_vendor``.
    """
    run_id = benchmark.run.result.run_id  # type: ignore[union-attr]
    expected_examples = len(plan.examples)
    expected_feedback = len(plan.feedback)
    settings = transport._settings
    failure_stage: str | None = None
    failure_category: str | None = None
    http_status: str | None = None
    operation: str | None = None
    if _exhausted(transport, deadline):
        transport._boundary._deadline_refused = True
        return _deadline_timeout_result(transport, plan, digest, subset)
    submit_result, _payload, _thread = asyncio.run(submit_plan_bounded(
        transport, plan, settings.request_timeout_seconds * 3 + 30,
    ))
    confirmed_examples = 0
    confirmed_feedback = 0
    label = "export_failed"
    if submit_result == "timeout":
        # The ledger exists and already holds every never-refunded charge
        # made before the bounded wait expired; retain its accounting.
        return LiveVerificationResult(
            outcome="timeout_unresolved",
            evidence_class=None,
            run_id=run_id,
            report_digest=digest,
            exported_subset=subset,
            expected_examples=expected_examples,
            confirmed_examples=0,
            expected_feedback=expected_feedback,
            confirmed_feedback=0,
            close_state="unresolved",
            evidence={"request_accounting": transport.accounting()},
            failure_stage="submit",
            failure_category="timeout",
        )
    if submit_result == "failed":
        failure_stage = "submit"
        failure_category = _bounded_category(
            getattr(transport, "failure_category", None)
        )
        http_status = _bounded_status_class(
            getattr(transport, "http_status_class", None)
        )
        operation = _bounded_operation(
            getattr(transport, "failed_operation", None)
        )
    if submit_result == "failed" and _exhausted(transport, deadline):
        return _deadline_timeout_result(transport, plan, digest, subset)
    if submit_result == "ok":
        label = "readback_not_confirmed"
        timed_out = busy = failed = False
        for attempt in range(settings.readback_attempts):
            if _exhausted(transport, deadline):
                transport._boundary._deadline_refused = True
                return _deadline_timeout_result(transport, plan, digest, subset)
            result, counts, _thread = asyncio.run(read_back_bounded(
                transport, plan, settings.request_timeout_seconds * 3 + 30,
            ))
            if result == "timeout":
                label = "timeout_unresolved"
                timed_out = True
                break
            if result == "failed" and _exhausted(transport, deadline):
                return _deadline_timeout_result(transport, plan, digest, subset)
            if result == "busy":
                busy = True
                continue
            if result == "failed":
                failed = True
            if result == "ok" and isinstance(counts, dict):
                confirmed_examples = min(counts.get("examples", 0), expected_examples)
                confirmed_feedback = min(counts.get("feedback", 0), expected_feedback)
                if (confirmed_examples == expected_examples
                        and confirmed_feedback == expected_feedback):
                    label = "confirmed"
                    break
            if attempt + 1 < settings.readback_attempts:
                time.sleep(settings.readback_interval_seconds)
        if label != "confirmed":
            failure_stage = "readback"
            failure_category = (
                "timeout" if timed_out else "lifecycle_busy" if busy else
                _bounded_category(getattr(transport, "failure_category", None))
                if failed else "readback_not_found"
            )
            http_status = (
                _bounded_status_class(getattr(transport, "http_status_class", None))
                if failed else None
            )
            operation = (
                _bounded_operation(getattr(transport, "failed_operation", None))
                if failed else None
            )
    # The mint cap: confirmed behavior proves limited execution success only.
    # ``_execute_live`` has no authority to mint ``live_vendor``; unqualified
    # execution (transport-injected, seam, fake, mocked, local or otherwise
    # caller-reachable origin) is capped at the mocked/provider contract.
    # Only the owned provenance-qualified live chain upgrades afterwards.
    evidence_class = (
        EvidenceClass.MOCKED_PROVIDER_CONTRACT if label == "confirmed" else None
    )
    return LiveVerificationResult(
        outcome=label,
        evidence_class=evidence_class,
        run_id=run_id,
        report_digest=digest,
        exported_subset=subset,
        expected_examples=expected_examples,
        confirmed_examples=confirmed_examples,
        expected_feedback=expected_feedback,
        confirmed_feedback=confirmed_feedback,
        close_state="unresolved",
        evidence={"request_accounting": transport.accounting()},
        failure_stage=failure_stage,
        failure_category=failure_category,
        http_status_class=http_status,
        failed_operation=operation,
    )


async def _close_state(transport: LangSmithSdkTransport, timeout: float) -> str:
    """Close within the lifecycle bound and return the fixed close label.

    Args:
        transport: The owned SDK transport.
        timeout: Close wait bound in seconds.

    Returns:
        closed, close_failed or close_busy; a busy unresolved operation keeps
        its ownership and never reports a completed close.
    """
    outcome, value, _thread = await _run_bounded(transport.close, timeout, owner=transport)
    if outcome == "timeout" or outcome == "busy":
        return "close_busy"
    if outcome == "ok" and value is True:
        return "closed"
    return "close_failed"


__all__ = [
    "LANGSMITH_NAMESPACE",
    "FakeLangSmithSdkTransport",
    "LangSmithExampleFragment",
    "LangSmithExportError",
    "LangSmithExportPlan",
    "LangSmithFeedbackFragment",
    "LangSmithRunFragment",
    "LangSmithSdkTransport",
    "LangSmithTransport",
    "LiveVerificationResult",
    "RefusalSource",
    "build_export_plan",
    "close_bounded",
    "read_back_bounded",
    "run_live_langsmith_verification",
    "submit_plan_bounded",
]
