"""Story 5 opt-in live Langfuse verification (group 18); skipped by default.

Runs only when ``MODULE7_LANGFUSE_LIVE_VERIFICATION=1`` and complete live
configuration are supplied externally, and only after the human has authorized
writing one synthetic fixture trace to their Langfuse project. Ordinary CI never
sets these variables. Configuration is snapshotted at import because the shared
hermetic fixture clears ``MODULE7_*`` variables before each test.

Offline regression coverage for sanitized failure diagnostics drives the native
verifier through the documented read-back transport seam only; no test here
contacts any vendor and the live-marked case is never executed by default.
"""

import asyncio
import os
import time
from dataclasses import fields as dataclass_fields

import httpx
import pytest
import test_langfuse_adapter as langfuse_support
from pydantic import SecretStr

from reliability_safety_observability.config import RuntimeSettings
from reliability_safety_observability.domain import EvidenceClass, ExecutionMode
from reliability_safety_observability.langfuse_adapter import (
    LangfuseSdkTransport,
    LangfuseSink,
    LifecycleState,
    LiveOutcome,
    _export_failure_category,
    _otlp_response_accepted,
    _partial_success_rejected,
    run_live_verification,
)
from reliability_safety_observability.langfuse_config import LangfuseSettings

_ENV = {key: value for key, value in os.environ.items() if key.startswith("MODULE7_")}
LIVE_OPT_IN = _ENV.get("MODULE7_LANGFUSE_LIVE_VERIFICATION") == "1"
SKIP_REASON = (
    "Live Langfuse verification is opt-in: set MODULE7_LANGFUSE_LIVE_VERIFICATION=1 with "
    "explicit live MODULE7_* configuration after authorizing an external write."
)

_CANARY = "lsv2_pt_offline_synthetic_canary_value"


@pytest.mark.live_vendor
@pytest.mark.skipif(not LIVE_OPT_IN, reason=SKIP_REASON)
def test_live_langfuse_export_is_confirmed_by_bounded_readback() -> None:
    """Export one synthetic trace and require confirmed read-back for live_vendor."""
    api_key = _ENV.get("MODULE7_PROVIDER_API_KEY")
    runtime = RuntimeSettings(
        mode=ExecutionMode(_ENV.get("MODULE7_MODE", "deterministic")),
        live_integrations_enabled=_ENV.get("MODULE7_LIVE_INTEGRATIONS_ENABLED") == "true",
        provider_api_key=SecretStr(api_key) if api_key else None,
    )
    settings = LangfuseSettings(
        enabled=_ENV.get("MODULE7_LANGFUSE_ENABLED") == "true",
        public_key=_ENV.get("MODULE7_LANGFUSE_PUBLIC_KEY"),
        secret_key=_ENV.get("MODULE7_LANGFUSE_SECRET_KEY"),
        host=_ENV.get("MODULE7_LANGFUSE_HOST"),
    )

    result = asyncio.run(run_live_verification(runtime, settings, opt_in=LIVE_OPT_IN))

    assert result.outcome is LiveOutcome.CONFIRMED, result.outcome.value
    assert result.evidence_class is EvidenceClass.LIVE_VENDOR
    assert result.confirmed_observations == result.expected_observations


# ---------------------------------------------------------------------------
# Offline sanitized failure diagnostics over the documented transport seam.
# ---------------------------------------------------------------------------


def offline_runtime() -> RuntimeSettings:
    """Build one live runtime settings object for the gated offline seam."""
    return RuntimeSettings(
        mode=ExecutionMode.LIVE,
        live_integrations_enabled=True,
        provider_api_key=SecretStr("provider-key-fixture"),
    )


def offline_settings(**changes: object) -> LangfuseSettings:
    """Build one enabled settings object bound to a non-routable fixture host."""
    values: dict[str, object] = {
        "enabled": True,
        "public_key": "pk-lf-offline-fixture",
        "secret_key": "sk-lf-offline-fixture",
        "host": "https://langfuse.invalid",
        "lifecycle_timeout_seconds": 2.0,
    }
    values.update(changes)
    return LangfuseSettings(**values)


class FailureProbeTransport:
    """Deterministic read-back transport exercising native failure stages.

    It never performs I/O and can fail at submit, flush or read-back with an
    exception carrying a synthetic secret canary, proving the diagnostics stay
    sanitized end to end.
    """

    evidence_class = EvidenceClass.MOCKED_PROVIDER_CONTRACT

    def __init__(
        self, *,
        submit_error: Exception | None = None,
        flush_result: object = True,
        failure_category: str | None = None,
        hang_seconds: float | None = None,
        readback: object = 0,
    ) -> None:
        self.submit_error = submit_error
        self.flush_result = flush_result
        self.failure_category = failure_category
        self.hang_seconds = hang_seconds
        self.readback = readback

    def submit(self, spec: object) -> None:
        """Queue one specification or raise the configured canary error."""
        if self.submit_error is not None:
            raise self.submit_error

    def flush(self) -> object:
        """Flush once, optionally hanging past the bounded wait."""
        if self.hang_seconds is not None:
            time.sleep(self.hang_seconds)
        return self.flush_result

    def close(self) -> bool:
        """Close cleanly; flush failures are reported by flush itself."""
        return True

    def read_back(self, trace_id: str, span_ids: frozenset[str]) -> int:
        """Return the configured count or raise the configured canary error."""
        if isinstance(self.readback, BaseException):
            raise self.readback
        return self.readback  # type: ignore[return-value]


def serialized_diagnostics(result: object) -> str:
    """Render every result field for a canary-absence check."""
    parts = [repr(result), str(result)]
    parts.extend(str(getattr(result, field.name)) for field in dataclass_fields(result))
    return " | ".join(parts)


def test_emit_failure_preserves_safe_stage_and_category_without_any_canary() -> None:
    """A submit-stage failure is stage/category-diagnosed and stays sanitized."""
    transport = FailureProbeTransport(
        submit_error=RuntimeError(f"vendor rejected Authorization: Bearer {_CANARY}")
    )
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(), opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.EXPORT_FAILED
    assert result.evidence_class is None
    assert result.failure_stage == "emit"
    assert result.failure_category == "transport_rejected"
    assert result.expected_observations == 2
    assert result.confirmed_observations == 0
    assert result.close_state is LifecycleState.CLOSED
    rendered = serialized_diagnostics(result)
    assert _CANARY not in rendered
    assert "Bearer" not in rendered


def test_flush_vendor_rejection_preserves_sanitized_category() -> None:
    """A vendor-rejected flush keeps the bounded category and closed state."""
    transport = FailureProbeTransport(
        flush_result=False, failure_category="vendor_response_rejected",
    )
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(), opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.EXPORT_FAILED
    assert result.failure_stage == "flush"
    assert result.failure_category == "vendor_response_rejected"
    assert result.evidence_class is None
    assert result.confirmed_observations == 0
    assert result.close_state is LifecycleState.CLOSED


def test_flush_timeout_preserves_timeout_category_and_truthful_close_state() -> None:
    """A flush wait timeout is timeout-classified; the close reports the truth."""
    transport = FailureProbeTransport(hang_seconds=0.5)
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(lifecycle_timeout_seconds=0.05),
        opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.EXPORT_FAILED
    assert result.failure_stage == "flush"
    assert result.failure_category == "timeout"
    assert result.close_state is LifecycleState.BUSY


def test_unknown_flush_failure_remains_unknown() -> None:
    """A flush failure without classifiable evidence stays honestly unknown."""
    transport = FailureProbeTransport(flush_result=False)
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(), opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.EXPORT_FAILED
    assert result.failure_stage == "flush"
    assert result.failure_category == "unknown"


def test_readback_not_confirmed_reports_the_readback_stage() -> None:
    """A completed read-back that finds fewer records reports the read-back stage."""
    transport = FailureProbeTransport(readback=1)
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(readback_attempts=1),
        opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.NOT_CONFIRMED
    assert result.evidence_class is None
    assert result.failure_stage == "readback"
    assert result.failure_category == "readback_not_found"
    assert result.confirmed_observations == 1
    assert result.close_state is LifecycleState.CLOSED


def test_readback_attempt_failure_preserves_recorded_category() -> None:
    """A failed read-back attempt carries the transport's recorded category."""
    transport = FailureProbeTransport(
        readback=RuntimeError(f"observations endpoint failed with {_CANARY}"),
        failure_category="authentication_rejected",
    )
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(readback_attempts=1),
        opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.NOT_CONFIRMED
    assert result.failure_stage == "readback"
    assert result.failure_category == "authentication_rejected"
    assert _CANARY not in serialized_diagnostics(result)


def test_confirmed_success_carries_no_failure_diagnostics() -> None:
    """A confirmed export has no failure stage or category of any kind."""
    transport = FailureProbeTransport(readback=2)
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(), opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.CONFIRMED
    assert result.evidence_class is EvidenceClass.MOCKED_PROVIDER_CONTRACT
    assert result.confirmed_observations == result.expected_observations == 2
    assert result.failure_stage is None
    assert result.failure_category is None


def test_export_failure_category_classification_is_bounded_and_secret_free() -> None:
    """Classification uses exception identity only; canary payloads never leak."""
    import httpx
    from langfuse.api.commons.errors.unauthorized_error import UnauthorizedError
    from langfuse.api.core.api_error import ApiError

    for exc, expected in (
        (httpx.TimeoutException(f"timed out {_CANARY}"), "timeout"),
        (httpx.ConnectError(f"refused {_CANARY}"), "transport_connectivity"),
        (UnauthorizedError(body={"detail": _CANARY}), "authentication_rejected"),
        (ApiError(status_code=500, body=_CANARY), "vendor_response_rejected"),
        (RuntimeError(f"opaque {_CANARY}"), "unknown"),
    ):
        category = _export_failure_category(exc)
        assert category == expected
        assert _CANARY not in category
        assert str(exc) not in category
        assert repr(exc) not in category


# ---------------------------------------------------------------------------
# Native OTLP response acceptance over the pinned SDK contract (Step 291).
# ---------------------------------------------------------------------------


def _otlp_flush(body: object, status: int = 200):
    """Export one record through the real SDK against a canned OTLP response.

    The canned bodies are supported OTLP protocol fixtures derived from the
    locally pinned ``opentelemetry-proto`` response contract, served by an
    in-process ``httpx.MockTransport``; nothing reaches the network.
    """
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [], "meta": {"cursor": None}})
        return httpx.Response(status, json=body)

    transport = LangfuseSdkTransport(
        offline_settings(), http_transport=httpx.MockTransport(handler)
    )
    sink = LangfuseSink(transport, settings=offline_settings(),
                        clock_ns=langfuse_support.clock)
    _, statuses = asyncio.run(langfuse_support.emit_all(
        sink, langfuse_support.observation()))
    assert list(statuses) == [langfuse_support.Delivery.EXPORTED]
    flush_status = asyncio.run(sink.flush())
    return transport, sink, flush_status, calls


@pytest.mark.parametrize(("status", "body", "accepted"), (
    (200, {}, True),
    (200, {"partialSuccess": {}}, True),
    (200, {"partial_success": {}}, True),
    (200, {"partialSuccess": {"rejectedSpans": "0"}}, True),
    (200, {"partialSuccess": {"rejectedSpans": 0, "errorMessage": ""}}, True),
    (200, {"partialSuccess": {"errorMessage": "informational"}}, True),
    (200, {"partialSuccess": None}, True),
    # The Langfuse v4 ingestion-job receipt envelope: a successful
    # ingestion's 200 body is the queued job receipt published by the
    # server's publishToOtelIngestionQueue (``result.body ?? {}``), a
    # non-OTLP JSON object. Step 292's flush failure rejected exactly this
    # class of response.
    (200, {"job": {"id": "ingestion-job", "name": "OtelIngestionJob"}}, True),
    (200, {"id": "s3-file-key-receipt"}, True),
    (200, {"partialSuccess": {"rejectedSpans": "1", "errorMessage": "x"}}, False),
    (200, {"partialSuccess": {"rejectedSpans": 2}}, False),
    (200, {"partialSuccess": {"rejectedSpans": "-1"}}, False),
    (200, {"partialSuccess": {"rejectedSpans": "abc"}}, False),
    (200, {"partialSuccess": {"rejectedSpans": True}}, False),
    (200, {"partialSuccess": {"rejectedSpans": "0", "extra": 1}}, False),
    (200, {"partialSuccess": 5}, False),
    (200, {"partialSuccess": {}, "partial_success": {}}, False),
))
def test_otlp_response_acceptance_follows_the_pinned_protocol_contract(
    status, body, accepted,
) -> None:
    """Protocol-valid success and vendor success envelopes are accepted.

    The pinned OTLP contract defines an empty partial success as equivalent
    to full success and a positive rejected count as rejected data; the
    Langfuse v4 server returns a successful ingestion's 200 body as a
    non-OTLP job-receipt envelope, which the vendor's own response model
    tolerates as extra fields. The pre-correction implementation rejected
    every non-empty non-partialSuccess body — the Step 292 flush failure —
    so those fixtures fail that regression; the rejection fixtures pin
    genuine failure detection for rejected, malformed and inconsistent
    partial-success content.
    """
    transport, sink, flush_status, calls = _otlp_flush(body, status)
    try:
        assert len(calls) == 1
        if accepted:
            assert flush_status.state is LifecycleState.FLUSHED
            assert transport.failure_category is None
            assert transport.http_status_class is None
            assert transport.failed_operation is None
        else:
            assert flush_status.state is LifecycleState.FLUSH_FAILED
            assert transport.failure_category == "vendor_response_rejected"
            assert transport.http_status_class == "http_2xx_success"
            assert transport.failed_operation == "otlp_trace_export"
    finally:
        asyncio.run(sink.close())
        assert transport._http.is_closed


@pytest.mark.parametrize(("status", "expected_class"), (
    (400, "http_400_bad_request"),
    (404, "http_404_not_found"),
    (405, "http_405_method_not_allowed"),
    (429, "http_429_rate_limited"),
    (503, "http_5xx_server_error"),
))
def test_otlp_http_rejections_carry_the_validated_status_class(
    status, expected_class,
) -> None:
    """Genuine HTTP rejections keep their category and gain the status class.

    The status class is read from the pinned SDK's typed export errors,
    which carry a validated integer ``status_code``; no message text,
    header or body content is ever classified or rendered.
    """
    transport, sink, flush_status, _calls = _otlp_flush({}, status)
    try:
        assert flush_status.state is LifecycleState.FLUSH_FAILED
        assert transport.failure_category == "vendor_response_rejected"
        assert transport.http_status_class == expected_class
        assert transport.failed_operation == "otlp_trace_export"
    finally:
        asyncio.run(sink.close())
        assert transport._http.is_closed


def test_result_level_failed_operation_is_not_silently_dropped() -> None:
    """The result-level operation attribution survives the allowlist boundary.

    The bounded operation allowlist and the lifecycle thread registry must not
    share a module-level name: a shadowed allowlist silently disables every
    operation attribution while the transport-level attribute still reads
    correctly, so the result-level field is asserted here directly.
    """
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": [], "meta": {"cursor": None}})
        return httpx.Response(400, json={"detail": "rejected"})

    transport = LangfuseSdkTransport(
        offline_settings(), http_transport=httpx.MockTransport(handler)
    )
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(), opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.EXPORT_FAILED
    assert result.failure_stage == "flush"
    assert result.failure_category == "vendor_response_rejected"
    assert result.http_status_class == "http_400_bad_request"
    assert result.failed_operation == "otlp_trace_export"


def test_result_level_readback_failure_is_attributed_to_the_readback() -> None:
    """A failed read-back is attributed to the read-back operation itself."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(500, json={"detail": "readback failed"})
        return httpx.Response(200, json={})

    transport = LangfuseSdkTransport(
        offline_settings(), http_transport=httpx.MockTransport(handler)
    )
    result = asyncio.run(run_live_verification(
        offline_runtime(), offline_settings(readback_attempts=1),
        opt_in=True, transport=transport,
    ))
    assert result.outcome is LiveOutcome.NOT_CONFIRMED
    assert result.failure_stage == "readback"
    assert result.http_status_class == "http_5xx_server_error"
    assert result.failed_operation == "observations_readback"


def test_otlp_canary_in_response_body_never_reaches_diagnostics() -> None:
    """Vendor response content and configured secrets never reach diagnostics.

    The bounded diagnostic fields carry fixed allowlisted tokens only, and
    the exercised SDK log lane redacts the configured credential value that
    appears inside a vendor log record (the verified containment scope; no
    universal third-party logging guarantee is claimed beyond it).
    """
    import logging

    configured_secret = offline_settings().secret_key.get_secret_value()
    body = {
        "partialSuccess": {
            "rejectedSpans": "1",
            "errorMessage": f"vendor saw {configured_secret} and {_CANARY}",
        }
    }
    transport, sink, flush_status, _calls = _otlp_flush(body, 200)
    try:
        assert flush_status.state is LifecycleState.FLUSH_FAILED
        rendered = (
            f"{transport.failure_category} {transport.http_status_class} "
            f"{transport.failed_operation} {asyncio.run(sink.flush()).state}"
        )
        assert configured_secret not in rendered
        assert _CANARY not in rendered
        captured: list[str] = []

        class _Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured.append(record.getMessage())

        handler = _Capture()
        logging.getLogger("httpx").addHandler(handler)
        try:
            logging.getLogger("httpx").error(
                "vendor body echoed: %s", configured_secret,
            )
        finally:
            logging.getLogger("httpx").removeHandler(handler)
        assert len(captured) == 1
        assert configured_secret not in captured[0]
        assert "[REDACTED]" in captured[0]
    finally:
        asyncio.run(sink.close())
        assert transport._http.is_closed


def test_otlp_accepted_flush_is_confirmed_by_bounded_readback() -> None:
    """A protocol-valid accepted flush is still confirmed by bounded read-back.

    The existing bounded read-back, resource closure and the
    mocked_provider_contract cap are unchanged: an accepted OTLP response
    alone never mints live_vendor evidence.
    """
    holder: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            row = {
                "id": "obs-1",
                "traceId": holder.get("trace_id"),
                "type": "SPAN",
                "startTime": "2026-01-01T00:00:00.000000Z",
                "modelParameters": {},
                "input": {},
                "metadata": {"span_id": holder.get("span_id")},
                "output": {},
                "usage": {"input": 0, "output": 0, "total": 0},
                "level": "DEFAULT",
                "usageDetails": {},
                "costDetails": {},
                "environment": "default",
                "projectId": "project-fixture",
            }
            return httpx.Response(200, json={
                "data": [row] if holder else [], "meta": {"cursor": None},
            })
        return httpx.Response(200, json={"partialSuccess": {}})

    transport = LangfuseSdkTransport(
        offline_settings(), http_transport=httpx.MockTransport(handler)
    )
    sink = LangfuseSink(transport, settings=offline_settings(),
                        clock_ns=langfuse_support.clock)
    _, statuses = asyncio.run(langfuse_support.emit_all(
        sink, langfuse_support.observation()))
    assert list(statuses) == [langfuse_support.Delivery.EXPORTED]
    spec = transport._queue[0]
    holder["trace_id"] = spec.trace_id
    holder["span_id"] = dict(spec.metadata)["span_id"]
    try:
        flush_status = asyncio.run(sink.flush())
        assert flush_status.state is LifecycleState.FLUSHED
        assert transport.failure_category is None
        confirmed = transport.read_back(spec.trace_id, frozenset({holder["span_id"]}))
        assert confirmed == 1
    finally:
        asyncio.run(sink.close())
        assert transport._http.is_closed


def test_partial_success_rejection_helper_is_strict() -> None:
    """The partial-success evaluation rejects rejected and malformed content.

    A non-OTLP envelope is a legitimate vendor success representation (the
    Langfuse v4 ingestion-job receipt), so it is accepted; an OTLP
    partial success with rejected spans, and any partial-success content
    that cannot be interpreted, still fail closed.
    """
    assert _partial_success_rejected({}) is False
    assert _partial_success_rejected({"rejectedSpans": "0"}) is False
    assert _partial_success_rejected({"rejectedSpans": "3"}) is True
    assert _partial_success_rejected({"unknown": 1}) is True
    assert _partial_success_rejected("not-a-dict") is True
    assert _otlp_response_accepted({}) is True
    assert _otlp_response_accepted({"partialSuccess": {}}) is True
    # The vendor success envelope (the v4 ingestion job receipt).
    assert _otlp_response_accepted({"other": []}) is True
    assert _otlp_response_accepted({"job": {"id": "j"}}) is True
    assert _otlp_response_accepted({"partialSuccess": {"rejectedSpans": "9"}}) is False
