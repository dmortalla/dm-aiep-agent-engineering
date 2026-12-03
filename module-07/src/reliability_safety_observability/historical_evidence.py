"""Read-only public projection of accepted historical vendor evidence.

The reviewer console presents genuine, previously accepted Langfuse and
LangSmith verification outcomes without credentials, vendor connectivity, or
any new request.  The presented facts come from one bundled, allowlisted
asset whose canonical digest is pinned here: an edited, promoted, or
malformed asset fails closed instead of being displayed.

Boundary rules enforced by :func:`parse_historical_evidence`:

* exact field sets; an unexpected field is refused rather than published;
* each of the three course vendors appears exactly once, in a fixed order;
* only ``live_vendor`` may be claimed, and only for an ``accepted`` record that
  is confirmed, closed and has every expected count confirmed;
* a ``deferred`` record carries no evidence class, counts, or accounting;
* a ``derived`` classification must name a later acceptance step than its
  execution, and a ``direct`` one must carry a confirmed runner verdict;
* request accounting stays within its authorized cap and the nominal
  reservation reconciles with the charged requests within 1e-9 USD;
* free text is bounded and refused when it resembles a filesystem path, URL,
  e-mail address, credential, or vendor identifier.

This module performs no network, credential, environment, or vendor-SDK
access, and it does not depend on Streamlit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from importlib import resources
from typing import Final

from .domain import EvidenceClass
from .evaluation_contracts import canonical_digest

SCHEMA_ID: Final = "module7.historical_vendor_evidence.v1"
ASSET_DIRECTORY: Final = "evidence_data"
ASSET_NAME: Final = "historical_vendor_evidence.json"
# Canonical-JSON SHA-256 of the accepted asset.  Canonical form makes the pin
# independent of checkout line endings while still binding every value.
ACCEPTED_ASSET_DIGEST: Final = (
    "1b18af7cf8278af1ce658afb6670fe183a206006bcc537cca44dac836ebcb43d"
)
VENDOR_ORDER: Final = ("langfuse", "langsmith", "helicone")
MAX_ASSET_BYTES: Final = 65_536
RESERVATION_TOLERANCE_USD: Final = Decimal("1e-9")
_MAX_TEXT: Final = 400
_MAX_LIMITATIONS: Final = 12
_MAX_COUNTS: Final = 4
_STEP_PATTERN: Final = re.compile(r"^[0-9]{3}(\.[0-9]{1,2})?$")
_DATE_PATTERN: Final = re.compile(r"^2[0-9]{3}-[01][0-9]-[0-3][0-9]$")
_SHA256_PATTERN: Final = re.compile(r"^[0-9a-f]{64}$")
_SENSITIVE_PATTERNS: Final = (
    re.compile(r"[A-Za-z]:[\\/]"),  # Windows drive paths
    re.compile(r"(^|\s)/(mnt|home|users|tmp|etc|var)/", re.IGNORECASE),
    re.compile(r"\\\\|\\Users\\", re.IGNORECASE),
    re.compile(r"https?://|www\.", re.IGNORECASE),
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    re.compile(r"\b(sk|pk)-[\w-]{4,}", re.IGNORECASE),
    re.compile(r"\blsv2_|\bsk-lf-|\bpk-lf-|\bBearer\s", re.IGNORECASE),
    re.compile(r"(api[_-]?key|password|passwd|secret[_-]?key)\s*[:=]", re.IGNORECASE),
    re.compile(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
    ),
    re.compile(r"\b[0-9a-f]{32}\b", re.IGNORECASE),
)


class HistoricalEvidenceError(ValueError):
    """Raised when historical evidence is absent, altered, malformed, or unsafe."""


class HistoricalStatus(StrEnum):
    """Acceptance lifecycle of one vendor's historical live verification."""

    ACCEPTED = "accepted"
    DEFERRED = "deferred"


class ClassificationBasis(StrEnum):
    """How the historical evidence classification was established."""

    DIRECTLY_RECORDED = "directly_recorded"
    DERIVED_FROM_RECORDED_EXECUTION = "derived_from_recorded_execution"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True, slots=True)
class ConfirmedCount:
    """One expected-versus-confirmed read-back count."""

    label: str
    expected: int
    confirmed: int


@dataclass(frozen=True, slots=True)
class RequestAccounting:
    """Request accounting exactly as recorded; unrecorded values stay ``None``."""

    authorized_request_cap: int
    requests_charged: int | None
    requests_refused: int | None
    note: str


@dataclass(frozen=True, slots=True)
class NominalReservation:
    """Application-configured budget reservation; never vendor billing evidence."""

    per_request_usd: Decimal
    reserved_usd: Decimal
    ceiling_usd: Decimal
    basis: str
    vendor_billing_evidence: bool


@dataclass(frozen=True, slots=True)
class SourceEvidence:
    """Digest of one authenticated engineering evidence report (no path)."""

    step: str
    sha256: str


@dataclass(frozen=True, slots=True)
class HistoricalVendorRecord:
    """One vendor's allowlisted, public historical verification record."""

    vendor: str
    display_name: str
    integration_purpose: str
    status: HistoricalStatus
    execution_step: str | None
    acceptance_step: str | None
    execution_date_utc: str | None
    outcome: str
    runner_verdict: str | None
    evidence_class: EvidenceClass | None
    classification_basis: ClassificationBasis
    export_subset: str | None
    counts: tuple[ConfirmedCount, ...]
    close_state: str | None
    request_accounting: RequestAccounting | None
    nominal_reservation: NominalReservation | None
    source_evidence: tuple[SourceEvidence, ...]
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HistoricalEvidenceSet:
    """The complete validated historical vendor evidence set."""

    schema: str
    digest: str
    records: tuple[HistoricalVendorRecord, ...]


_TOP_KEYS: Final = frozenset({"schema", "records"})
_RECORD_KEYS: Final = frozenset(
    {
        "vendor",
        "display_name",
        "integration_purpose",
        "status",
        "execution_step",
        "acceptance_step",
        "execution_date_utc",
        "outcome",
        "runner_verdict",
        "evidence_class",
        "classification_basis",
        "export_subset",
        "counts",
        "close_state",
        "request_accounting",
        "nominal_reservation",
        "source_evidence",
        "limitations",
    }
)
_COUNT_KEYS: Final = frozenset({"label", "expected", "confirmed"})
_ACCOUNTING_KEYS: Final = frozenset(
    {"authorized_request_cap", "requests_charged", "requests_refused", "note"}
)
_RESERVATION_KEYS: Final = frozenset(
    {"per_request_usd", "reserved_usd", "ceiling_usd", "basis", "vendor_billing_evidence"}
)
_SOURCE_KEYS: Final = frozenset({"step", "sha256"})
_OUTCOMES: Final = frozenset({"confirmed", "not_executed"})
_VERDICTS: Final = frozenset({"confirmed", "not_confirmed"})
_SUBSETS: Final = frozenset({"full"})
_CLOSE_STATES: Final = frozenset({"closed"})
_RESERVATION_BASES: Final = frozenset({"configured_reservation"})


def _fail(message: str) -> HistoricalEvidenceError:
    return HistoricalEvidenceError(f"Historical vendor evidence rejected: {message}.")


def _object(value: object, keys: frozenset[str], where: str) -> dict[str, object]:
    if type(value) is not dict:
        raise _fail(f"{where} must be an object")
    if set(value) != keys:
        raise _fail(f"{where} has an unexpected field set")
    return value


def _text(value: object, where: str, *, limit: int = _MAX_TEXT) -> str:
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise _fail(f"{where} must be bounded non-blank text")
    if not value.isprintable():
        raise _fail(f"{where} contains non-printable characters")
    if any(pattern.search(value) for pattern in _SENSITIVE_PATTERNS):
        raise _fail(f"{where} contains content outside the public allowlist")
    return value


def _optional_text(value: object, where: str) -> str | None:
    return None if value is None else _text(value, where)


def _choice(value: object, allowed: frozenset[str], where: str) -> str:
    if type(value) is not str or value not in allowed:
        raise _fail(f"{where} is unsupported")
    return value


def _optional_choice(value: object, allowed: frozenset[str], where: str) -> str | None:
    return None if value is None else _choice(value, allowed, where)


def _step(value: object, where: str) -> str | None:
    if value is None:
        return None
    if type(value) is not str or not _STEP_PATTERN.fullmatch(value):
        raise _fail(f"{where} must be a step identifier")
    return value


def _count(value: object, where: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum or value > 1_000_000:
        raise _fail(f"{where} must be a bounded integer")
    return value


def _usd(value: object, where: str) -> Decimal:
    if type(value) is not str:
        raise _fail(f"{where} must be a decimal string")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise _fail(f"{where} must be a decimal string") from exc
    if not amount.is_finite() or amount < 0 or amount > Decimal("1000"):
        raise _fail(f"{where} is outside the bounded range")
    return amount


def _counts(value: object) -> tuple[ConfirmedCount, ...]:
    if type(value) is not list or len(value) > _MAX_COUNTS:
        raise _fail("counts must be a bounded list")
    counts = []
    for index, item in enumerate(value):
        row = _object(item, _COUNT_KEYS, f"counts[{index}]")
        counts.append(
            ConfirmedCount(
                label=_text(row["label"], "count label", limit=80),
                expected=_count(row["expected"], "expected count", minimum=1),
                confirmed=_count(row["confirmed"], "confirmed count"),
            )
        )
    return tuple(counts)


def _accounting(value: object) -> RequestAccounting | None:
    if value is None:
        return None
    row = _object(value, _ACCOUNTING_KEYS, "request_accounting")
    charged = row["requests_charged"]
    refused = row["requests_refused"]
    accounting = RequestAccounting(
        authorized_request_cap=_count(row["authorized_request_cap"], "request cap", minimum=1),
        requests_charged=None if charged is None else _count(charged, "requests charged"),
        requests_refused=None if refused is None else _count(refused, "requests refused"),
        note=_text(row["note"], "accounting note"),
    )
    if (accounting.requests_charged is None) != (accounting.requests_refused is None):
        raise _fail("request accounting must record charged and refused together")
    if (
        accounting.requests_charged is not None
        and accounting.requests_refused is not None
        and accounting.requests_charged + accounting.requests_refused
        > accounting.authorized_request_cap
    ):
        raise _fail("recorded requests exceed the authorized cap")
    return accounting


def _reservation(value: object) -> NominalReservation | None:
    if value is None:
        return None
    row = _object(value, _RESERVATION_KEYS, "nominal_reservation")
    if row["vendor_billing_evidence"] is not False:
        raise _fail("a nominal reservation is never vendor billing evidence")
    reservation = NominalReservation(
        per_request_usd=_usd(row["per_request_usd"], "per-request reservation"),
        reserved_usd=_usd(row["reserved_usd"], "reserved amount"),
        ceiling_usd=_usd(row["ceiling_usd"], "reservation ceiling"),
        basis=_choice(row["basis"], _RESERVATION_BASES, "reservation basis"),
        vendor_billing_evidence=False,
    )
    if reservation.reserved_usd > reservation.ceiling_usd:
        raise _fail("the reserved amount exceeds its ceiling")
    return reservation


def _sources(value: object) -> tuple[SourceEvidence, ...]:
    if type(value) is not list or len(value) > 4:
        raise _fail("source_evidence must be a bounded list")
    sources = []
    for index, item in enumerate(value):
        row = _object(item, _SOURCE_KEYS, f"source_evidence[{index}]")
        digest = row["sha256"]
        if type(digest) is not str or not _SHA256_PATTERN.fullmatch(digest):
            raise _fail("source evidence digest must be lowercase SHA-256")
        step = _step(row["step"], "source evidence step")
        if step is None:
            raise _fail("source evidence step is required")
        sources.append(SourceEvidence(step=step, sha256=digest))
    return tuple(sources)


def _limitations(value: object) -> tuple[str, ...]:
    if type(value) is not list or not value or len(value) > _MAX_LIMITATIONS:
        raise _fail("limitations must be a bounded non-empty list")
    return tuple(_text(item, "limitation") for item in value)


def _evidence_class(value: object) -> EvidenceClass | None:
    if value is None:
        return None
    # Only genuine vendor verification is representable here; fixtures,
    # mocks, simulations and model results can never be promoted into it.
    if type(value) is not str or value != EvidenceClass.LIVE_VENDOR.value:
        raise _fail("evidence class is unsupported for historical vendor evidence")
    return EvidenceClass.LIVE_VENDOR


def _record(value: object, index: int) -> HistoricalVendorRecord:
    row = _object(value, _RECORD_KEYS, f"records[{index}]")
    vendor = _choice(row["vendor"], frozenset(VENDOR_ORDER), "vendor")
    try:
        status = HistoricalStatus(_choice(row["status"], frozenset(HistoricalStatus), "status"))
        basis = ClassificationBasis(
            _choice(row["classification_basis"], frozenset(ClassificationBasis), "basis")
        )
    except ValueError as exc:  # pragma: no cover - guarded by _choice
        raise _fail("status or basis is unsupported") from exc
    execution_date = row["execution_date_utc"]
    if execution_date is not None:
        if type(execution_date) is not str or not _DATE_PATTERN.fullmatch(execution_date):
            raise _fail("execution date must be an ISO calendar date")
        try:
            date.fromisoformat(execution_date)
        except ValueError as exc:
            raise _fail("execution date must be an ISO calendar date") from exc
    record = HistoricalVendorRecord(
        vendor=vendor,
        display_name=_text(row["display_name"], "display name", limit=40),
        integration_purpose=_text(row["integration_purpose"], "integration purpose"),
        status=status,
        execution_step=_step(row["execution_step"], "execution step"),
        acceptance_step=_step(row["acceptance_step"], "acceptance step"),
        execution_date_utc=execution_date,
        outcome=_choice(row["outcome"], _OUTCOMES, "outcome"),
        runner_verdict=_optional_choice(row["runner_verdict"], _VERDICTS, "runner verdict"),
        evidence_class=_evidence_class(row["evidence_class"]),
        classification_basis=basis,
        export_subset=_optional_choice(row["export_subset"], _SUBSETS, "export subset"),
        counts=_counts(row["counts"]),
        close_state=_optional_choice(row["close_state"], _CLOSE_STATES, "close state"),
        request_accounting=_accounting(row["request_accounting"]),
        nominal_reservation=_reservation(row["nominal_reservation"]),
        source_evidence=_sources(row["source_evidence"]),
        limitations=_limitations(row["limitations"]),
    )
    _validate_lifecycle(record)
    return record


def _validate_lifecycle(record: HistoricalVendorRecord) -> None:
    """Enforce the acceptance, classification and accounting invariants."""
    if record.status is HistoricalStatus.DEFERRED:
        if (
            record.evidence_class is not None
            or record.classification_basis is not ClassificationBasis.NOT_APPLICABLE
            or record.outcome != "not_executed"
            or record.counts
            or record.close_state is not None
            or record.request_accounting is not None
            or record.nominal_reservation is not None
            or record.runner_verdict is not None
            or record.execution_step is not None
            or record.acceptance_step is not None
            or record.execution_date_utc is not None
            or record.export_subset is not None
            or record.source_evidence
        ):
            raise _fail("a deferred record cannot carry execution or evidence claims")
        return
    if (
        record.evidence_class is not EvidenceClass.LIVE_VENDOR
        or record.outcome != "confirmed"
        or record.close_state != "closed"
        or not record.counts
        or any(count.confirmed != count.expected for count in record.counts)
        or record.execution_step is None
        or record.acceptance_step is None
        or record.execution_date_utc is None
        or record.runner_verdict is None
        or record.request_accounting is None
        or not record.source_evidence
    ):
        raise _fail("an accepted record must be confirmed, closed and fully read back")
    if record.classification_basis is ClassificationBasis.DIRECTLY_RECORDED:
        if record.runner_verdict != "confirmed":
            raise _fail("a directly recorded classification requires a confirmed verdict")
    elif record.classification_basis is ClassificationBasis.DERIVED_FROM_RECORDED_EXECUTION:
        if Decimal(record.acceptance_step) <= Decimal(record.execution_step):
            raise _fail("a derived classification requires a later acceptance step")
    else:
        raise _fail("an accepted record requires a direct or derived classification")
    expected_steps = tuple(dict.fromkeys((record.execution_step, record.acceptance_step)))
    if tuple(source.step for source in record.source_evidence) != expected_steps:
        raise _fail("source evidence must identify the execution and acceptance steps in order")
    reservation = record.nominal_reservation
    accounting = record.request_accounting
    if reservation is not None:
        if accounting.requests_charged is None:
            raise _fail("a nominal reservation requires recorded charged requests")
        expected = reservation.per_request_usd * accounting.requests_charged
        if abs(reservation.reserved_usd - expected) > RESERVATION_TOLERANCE_USD:
            raise _fail("the nominal reservation does not reconcile with charged requests")
        cap_total = reservation.per_request_usd * accounting.authorized_request_cap
        if cap_total - reservation.ceiling_usd > RESERVATION_TOLERANCE_USD:
            raise _fail("the request cap exceeds the reservation ceiling")


def parse_historical_evidence(
    payload: object, *, expected_digest: str | None = ACCEPTED_ASSET_DIGEST
) -> HistoricalEvidenceSet:
    """Validate a decoded historical evidence document.

    Args:
        payload: The decoded JSON document.
        expected_digest: Required canonical digest, or ``None`` to validate
            structure only (used by negative-control tests).

    Returns:
        The validated, immutable evidence set.

    Raises:
        HistoricalEvidenceError: If the document is altered, malformed,
            incomplete, or contains content outside the public allowlist.
    """
    document = _object(payload, _TOP_KEYS, "document")
    if document["schema"] != SCHEMA_ID:
        raise _fail("schema identifier is unsupported")
    try:
        digest = canonical_digest(document)
    except (TypeError, ValueError, RecursionError) as exc:
        raise _fail("document is not canonical JSON") from exc
    if expected_digest is not None and digest != expected_digest:
        raise _fail("document does not match the accepted digest")
    raw_records = document["records"]
    if type(raw_records) is not list or len(raw_records) != len(VENDOR_ORDER):
        raise _fail("exactly one record per course vendor is required")
    records = tuple(_record(item, index) for index, item in enumerate(raw_records))
    if tuple(record.vendor for record in records) != VENDOR_ORDER:
        raise _fail("vendor records are duplicated, missing, or out of order")
    return HistoricalEvidenceSet(schema=SCHEMA_ID, digest=digest, records=records)


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON keys before any value can disappear from the digest."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise _fail("the evidence asset contains duplicate keys")
    return result


def load_historical_vendor_evidence() -> HistoricalEvidenceSet:
    """Load the bundled historical evidence asset from the application package.

    Resolution uses package resources, so it is independent of the working
    directory and of how the application was launched.

    Returns:
        The validated accepted evidence set.

    Raises:
        HistoricalEvidenceError: If the asset is missing, oversized, not
            UTF-8 JSON, altered, or invalid.
    """
    asset = resources.files(__package__) / ASSET_DIRECTORY / ASSET_NAME
    try:
        with asset.open("rb") as evidence_file:
            raw = evidence_file.read(MAX_ASSET_BYTES + 1)
    except OSError as exc:
        raise _fail("the evidence asset is unavailable") from exc
    if len(raw) > MAX_ASSET_BYTES:
        raise _fail("the evidence asset exceeds its size bound")
    try:
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object)
    except HistoricalEvidenceError:
        raise
    except (ValueError, RecursionError) as exc:
        raise _fail("the evidence asset is not valid UTF-8 JSON") from exc
    return parse_historical_evidence(payload)


def _usd_text(amount: Decimal) -> str:
    return format(amount, "f")


def public_projection(record: HistoricalVendorRecord) -> dict[str, object]:
    """Return the allowlisted primitive projection rendered by the console.

    Args:
        record: One validated historical vendor record.

    Returns:
        Display-ready primitives only; no vendor identifiers, paths, or raw
        report content are included.
    """
    accounting = record.request_accounting
    reservation = record.nominal_reservation
    return {
        "vendor": record.display_name,
        "status": record.status.value,
        "presentation": "historical_record_read_only",
        "evidence_class": (
            record.evidence_class.value if record.evidence_class is not None else "none"
        ),
        "classification_basis": record.classification_basis.value,
        "execution_step": record.execution_step or "not_executed",
        "acceptance_step": record.acceptance_step or "not_accepted",
        "execution_date_utc": record.execution_date_utc or "not_executed",
        "outcome": record.outcome,
        "runner_verdict": record.runner_verdict or "not_executed",
        "export_subset": record.export_subset or "not_applicable",
        "close_state": record.close_state or "not_applicable",
        "counts": [
            {"item": count.label, "expected": count.expected, "confirmed": count.confirmed}
            for count in record.counts
        ],
        "request_accounting": (
            None
            if accounting is None
            else {
                "authorized_request_cap": accounting.authorized_request_cap,
                "requests_charged": (
                    accounting.requests_charged
                    if accounting.requests_charged is not None
                    else "not_recorded"
                ),
                "requests_refused": (
                    accounting.requests_refused
                    if accounting.requests_refused is not None
                    else "not_recorded"
                ),
                "note": accounting.note,
            }
        ),
        "nominal_reservation": (
            None
            if reservation is None
            else {
                "per_request_usd": _usd_text(reservation.per_request_usd),
                "reserved_usd": _usd_text(reservation.reserved_usd),
                "ceiling_usd": _usd_text(reservation.ceiling_usd),
                "basis": reservation.basis,
                "vendor_billing_evidence": False,
            }
        ),
        "source_evidence_sha256": [
            {"step": source.step, "sha256": source.sha256} for source in record.source_evidence
        ],
        "limitations": list(record.limitations),
    }
