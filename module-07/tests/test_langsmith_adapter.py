"""Story 6 LangSmith adapter tests: plans, bounded lanes, owned boundary."""

import asyncio

import pytest
import requests
from pydantic import SecretStr

from reliability_safety_observability.evaluation_benchmark import (
    BenchmarkRunner,
    benchmark_report,
)
from reliability_safety_observability.evaluation_contracts import canonical_digest
from reliability_safety_observability.evaluation_dataset import load_benchmark_dataset
from reliability_safety_observability.evaluation_engine import EvaluationEngine
from reliability_safety_observability.evaluation_target import ReferenceTarget
from reliability_safety_observability.langsmith_adapter import (
    LANGSMITH_NAMESPACE,
    FakeLangSmithSdkTransport,
    LangSmithExportError,
    RefusalSource,
    _validation_category_of_body,
    build_export_plan,
    close_bounded,
    read_back_bounded,
    submit_plan_bounded,
)
from reliability_safety_observability.langsmith_config import LangSmithSettings

_CANARY = "lsv2_pt_offline_synthetic_canary_value"


def settings_for(**override):
    """Build one enabled, budgeted settings object for planning tests."""
    return LangSmithSettings(
        enabled=True,
        api_key="lsv2_pt_test",
        api_url="https://api.smith.langchain.com",
        reservation_per_request_usd=0.001,
        run_cost_limit_usd=1.0,
        **override,
    )


def run_reference():
    """Produce one passing local reference benchmark."""
    dataset = load_benchmark_dataset()
    runner = BenchmarkRunner(EvaluationEngine())
    output = asyncio.run(runner.run_full(
        dataset,
        target_factory=ReferenceTarget.build,
        target_id="reference_default",
        target_version=1,
    ))
    digest = canonical_digest(benchmark_report(output.run, None, None))
    return output, dataset, digest


def export_plan():
    """Build one full deterministic export plan."""
    output, dataset, digest = run_reference()
    return build_export_plan(
        output.run.result,
        dataset,
        settings_for(),
        report_digest=digest,
        exported_subset=None,
    )


def test_build_export_plan_carries_allowlisted_fact_fields_only() -> None:
    """Plans expose exactly the deterministic, minimized evidence surface."""
    plan = export_plan()
    values = plan.examples[0].outputs
    assert set(values) == {
        "classification", "attempts", "fallbacks", "replayed",
        "effect_count", "authorization", "safety", "budget_outcome",
    }
    assert all(not str(raw).casefold().count("canary") for raw in (
        plan.dataset_description, plan.project_name,
    ))
    raw = str(plan)
    assert "DUP 11" not in raw and "FLB 88" not in raw


def test_plan_feedback_covers_every_evaluated_pair() -> None:
    """One feedback row exists per (scenario, evaluator) evaluation pair."""
    output, dataset, digest = run_reference()
    subset = tuple(sorted(dataset.scenario_ids)[:2])
    plan = build_export_plan(
        output.run.result,
        dataset,
        settings_for(),
        report_digest=digest,
        exported_subset=subset,
    )
    expected_pair_count = sum(
        1 for row in output.run.result.evaluations
        if row.scenario_id in subset
    )
    assert len(plan.feedback) == expected_pair_count
    assert len(plan.examples) == len(subset)
    assert len(plan.runs) == len(subset)
    assert plan.worst_case_requests() == (
        2 + 2 + 1 + 1 + 1 + len(plan.runs) + len(plan.feedback)
        + (1 + 1 + 1 + len(plan.examples) + 1)
    )


def test_worst_case_requests_cover_the_measured_committed_sequence() -> None:
    """The corrected bound equals the measured committed-dataset sequence.

    Measured offline through the native in-process seam against the real
    pinned SDK: 74 submission attempts (2 dataset operations, 2 SDK tenant
    probes, 1 server-info probe, 1 bulk example create, 1 project create,
    12 runs, 55 feedback) plus 16 read-back attempts (1 dataset read, 1
    tenant probe, 1 examples page, 12 per-example tenant probes, 1 feedback
    page) = 90 HTTP attempts for one read-back attempt.
    """
    plan = export_plan()
    assert (len(plan.examples), len(plan.runs), len(plan.feedback)) == (12, 12, 55)
    assert plan.worst_case_requests(readback_attempts=1) == 74 + 16
    for attempts in (2, 6, 10):
        assert plan.worst_case_requests(readback_attempts=attempts) == 74 + attempts * 16
    with pytest.raises(ValueError):
        plan.worst_case_requests(readback_attempts=0)


def test_ledger_admits_the_corrected_bound_and_refuses_one_more() -> None:
    """The corrected bound fits the ledger; an insufficient budget refuses.

    The refusal is recorded before any request is sent, keeping the pre-run
    plan check ahead of partial external submission.
    """
    from reliability_safety_observability.langsmith_adapter import _RequestLedger

    ledger = _RequestLedger(
        max_requests=90,
        reservation_per_request_usd=0.001,
        run_cost_limit_usd=1.0,
    )
    assert ledger.plan_requests(90) is True  # 90 * 0.001 <= 1.0.
    assert ledger.requests_sent == 0
    insufficient = _RequestLedger(
        max_requests=89,
        reservation_per_request_usd=0.001,
        run_cost_limit_usd=1.0,
    )
    assert insufficient.plan_requests(90) is False
    assert insufficient.requests_sent == 0
    assert insufficient.requests_refused == 90


def test_live_branch_refuses_an_insufficient_budget_before_any_request(
    monkeypatch,
) -> None:
    """The native live branch refuses an insufficient budget before transport.

    This drives ``run_live_langsmith_verification`` itself rather than the
    request ledger in isolation, so it establishes three things the ledger
    unit test cannot: the configured read-back attempt limit is part of the
    pre-run plan check, the refusal happens before any transport is
    constructed, and no request is sent. Under a plan check that ignored the
    configured attempt limit the estimated count would fit the cap below and
    the branch would proceed to construct a transport, which the sentinel
    replacement forbids.

    The endpoint qualification is the only network-touching step of the live
    branch and is replaced so the budget decision can be exercised
    hermetically; nothing else of the branch is replaced.
    """
    import reliability_safety_observability.langsmith_adapter as adapter_module
    from reliability_safety_observability.config import RuntimeSettings
    from reliability_safety_observability.domain import ExecutionMode

    monkeypatch.setattr(
        adapter_module, "qualify_https_endpoint", lambda api_url: True
    )

    def _forbidden_transport(*args, **kwargs):
        raise AssertionError(
            "the live branch constructed a transport after a budget refusal"
        )

    monkeypatch.setattr(
        adapter_module, "LangSmithSdkTransport", _forbidden_transport
    )

    runtime = RuntimeSettings(
        mode=ExecutionMode.LIVE,
        live_integrations_enabled=True,
        provider_api_key=SecretStr("provider-key"),
    )
    for attempts, cap, estimated in ((1, 89, 90), (6, 169, 170)):
        settings = settings_for(
            max_http_requests=cap,
            readback_attempts=attempts,
        )
        result = adapter_module.run_live_langsmith_verification(
            runtime, settings, opt_in=True
        )
        assert result.outcome == RefusalSource.BUDGET
        assert result.evidence_class is None
        assert result.close_state == "not_started"
        assert result.expected_examples == 12
        assert result.expected_feedback == 55
        assert result.confirmed_examples == 0
        assert result.confirmed_feedback == 0
        accounting = result.evidence
        assert accounting["requests_sent"] == 0
        assert accounting["requests_refused"] == estimated
        assert accounting["cost_used_usd"] == 0.0
        assert accounting["reservation_per_request_usd"] == 0.001
        assert accounting["cost_limit_usd"] == 1.0
        assert accounting["basis"] == "configured_reservation"
        assert result.failure_stage == "budget_planning"
        assert result.failure_category == "budget_refused"


def test_reconciled_failure_result_retains_evidence_and_diagnostics() -> None:
    """Failure-path reconstruction retains accounting and diagnostics of record.

    The Step 287 live acceptance showed the native result reconstruction
    omitted the evidence field, making available request accounting look
    unavailable; this pins the corrected retention contract.
    """
    from uuid import uuid4

    from reliability_safety_observability.langsmith_adapter import (
        LiveVerificationResult,
        _reconciled_result,
    )

    accounting = {
        "cost_limit_usd": 1.0, "cost_used_usd": 0.003,
        "reservation_per_request_usd": 0.001, "requests_sent": 3,
        "requests_refused": 0, "basis": "configured_reservation",
    }
    result = LiveVerificationResult(
        outcome="export_failed",
        evidence_class=None,
        run_id=uuid4(),
        report_digest="0" * 64,
        exported_subset=None,
        expected_examples=12,
        confirmed_examples=0,
        expected_feedback=55,
        confirmed_feedback=0,
        close_state="closed",
        evidence={"request_accounting": accounting},
        failure_stage="submit",
        failure_category="vendor_response_rejected",
    )
    reconciled = _reconciled_result(result, "closed")
    assert reconciled.outcome == "export_failed"
    assert reconciled.evidence_class is None
    assert reconciled.close_state == "closed"
    assert reconciled.evidence == {"request_accounting": accounting}
    assert reconciled.failure_stage == "submit"
    assert reconciled.failure_category == "vendor_response_rejected"


def test_unavailable_accounting_is_never_represented_as_zero() -> None:
    """A result without accounting shows it as unavailable, not as zero."""
    from uuid import uuid4

    from reliability_safety_observability.langsmith_adapter import (
        LiveVerificationResult,
    )

    result = LiveVerificationResult(
        outcome="export_failed",
        evidence_class=None,
        run_id=uuid4(),
        report_digest="0" * 64,
        exported_subset=None,
        expected_examples=1,
        confirmed_examples=0,
        expected_feedback=1,
        confirmed_feedback=0,
        close_state="not_started",
    )
    assert result.evidence == {}
    assert "request_accounting" not in result.evidence
    assert result.evidence != {
        "cost_limit_usd": 0.0, "cost_used_usd": 0.0,
        "reservation_per_request_usd": 0.0, "requests_sent": 0,
        "requests_refused": 0, "basis": "configured_reservation",
    }


def test_langsmith_failure_categories_are_bounded_and_secret_free() -> None:
    """Classification uses exception identity only; canary payloads never leak."""
    import requests.exceptions as requests_exceptions
    from langsmith.utils import (
        LangSmithAPIError,
        LangSmithAuthError,
        LangSmithError,
    )

    from reliability_safety_observability.langsmith_adapter import (
        _bounded_category,
        _failure_category_of,
    )

    canary = "lsv2_pt_offline_synthetic_canary_value"
    cases = (
        (LangSmithAuthError(f"invalid api key: {canary}"), "vendor_authentication_rejected"),
        (LangSmithAPIError(f"server error: {canary}"), "vendor_response_rejected"),
        (requests_exceptions.ConnectionError(canary), "transport_connectivity"),
        (requests_exceptions.Timeout(f"timed out: {canary}"), "timeout"),
        (LangSmithError(f"wrapped opaque failure: {canary}"), "unknown"),
    )
    for exc, expected in cases:
        category = _failure_category_of(exc)
        assert category == expected
        assert _CANARY not in category
        assert str(exc) not in category
        assert repr(exc) not in category
    assert _bounded_category("not-an-allowlisted-category") == "unknown"


def test_plan_ids_are_deterministic_and_namespaced() -> None:
    """Plan identifiers repeat exactly for the same inputs and run."""
    plan = export_plan()
    second = export_plan()
    assert plan == second
    assert plan.examples[0].example_id
    assert plan.runs[0].reference_example_id == plan.examples[0].example_id


def test_plan_refuses_export_limit_exceeding_partial_subsets() -> None:
    """Subset construction enforces the configured export limit."""
    output, dataset, digest = run_reference()
    with pytest.raises(ValueError):
        build_export_plan(
            output.run.result,
            dataset,
            settings_for(max_exported_scenarios=2),
            report_digest=digest,
            exported_subset=tuple(sorted(dataset.scenario_ids)[:3]),
        )


def test_fake_transport_submit_and_readback_succeed() -> None:
    """The deterministic fake records submitted plans and matches its readback."""
    plan = export_plan()
    fake = FakeLangSmithSdkTransport()
    status, _payload, _thread = asyncio.run(submit_plan_bounded(fake, plan, 5.0))
    assert status == "ok"
    status, counts, _thread = asyncio.run(read_back_bounded(fake, plan, 5.0))
    assert status == "ok"
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}


def test_fake_transport_configuration_failures_are_reported() -> None:
    """Fakes and misconfigured plans are contained failures without content."""
    plan = export_plan()
    failing = FakeLangSmithSdkTransport(failure=RefusalSource.TRANSPORT)
    status, _payload, _thread = asyncio.run(submit_plan_bounded(failing, plan, 5.0))
    assert status == "failed"
    assert not failing.submitted

    mismatch = FakeLangSmithSdkTransport(mismatched_readback=True)
    asyncio.run(submit_plan_bounded(mismatch, plan, 5.0))
    status, counts, _thread = asyncio.run(read_back_bounded(mismatch, plan, 5.0))
    assert status == "ok"
    assert counts == {
        "examples": len(plan.examples) - 1,
        "feedback": len(plan.feedback) - 1,
    }

    malformed = FakeLangSmithSdkTransport(malformed_readback=True)
    status, _payload, _thread = asyncio.run(read_back_bounded(malformed, plan, 5.0))
    assert status == "failed"

    with pytest.raises(LangSmithExportError, match="LangSmith export refused"):
        FakeLangSmithSdkTransport(failure=RefusalSource.TRANSPORT).submit_plan(plan)


def test_bounded_close_is_exact_and_reported() -> None:
    """Closure runs exactly once and reports the single clean close."""
    fake = FakeLangSmithSdkTransport()
    status, value, _thread = asyncio.run(close_bounded(fake, 5.0))
    assert status == "ok" and value is True
    assert fake.close_calls == 1
    status, value, _thread = asyncio.run(close_bounded(fake, 5.0))
    assert status == "ok" and value is False


def test_fake_transport_close_repeats_and_reports_itself() -> None:
    """Close ownership is not silently retained across replays."""
    fake = FakeLangSmithSdkTransport()
    assert asyncio.run(close_bounded(fake, 5.0))[:2] == ("ok", True)
    assert asyncio.run(close_bounded(fake, 5.0))[:2] == ("ok", False)


def test_langsmith_namespace_is_a_fixed_documented_uuid() -> None:
    """The adapter namespace is a fixed documented UUID, non-conflicting."""
    from uuid import UUID

    assert UUID("7cc2a8e6-6d2c-5eb1-884f-c309ac2ca5c5") == LANGSMITH_NAMESPACE


# ---------------------------------------------------------------------------
# Existing-state reconciliation helpers and bounded diagnostics (Step 291).
# ---------------------------------------------------------------------------


class _Row:
    """Minimal existing-row double with SDK-shaped attributes."""

    def __init__(self, row_id: object, inputs: object, metadata: object = None) -> None:
        self.id = row_id
        self.inputs = inputs
        self.metadata = {} if metadata is None else metadata


def _reconcile_helpers():
    """Import the reconciliation helpers under test."""
    from reliability_safety_observability.langsmith_adapter import (
        LangSmithExampleFragment,
        _reconcile_examples,
    )

    return LangSmithExampleFragment, _reconcile_examples


def _fragment(example_id: str, digest: str, metadata: object = None):
    from reliability_safety_observability.langsmith_adapter import (
        LangSmithExampleFragment,
    )

    return LangSmithExampleFragment(
        example_id=example_id,
        inputs={"scenario_id": "s", "input_digest": digest},
        outputs={},
        metadata={} if metadata is None else metadata,
    )


def test_reconcile_examples_reuses_equivalent_and_creates_only_missing() -> None:
    """Equivalent existing rows are reused; missing rows are returned."""
    _, reconcile = _reconcile_helpers()
    planned = (
        _fragment("a-1", "d1"),
        _fragment("a-2", "d2"),
        _fragment("a-3", "d3"),
    )
    existing = [_Row("a-1", {"input_digest": "d1"}), _Row("a-2", {"input_digest": "d2"})]
    assert reconcile(planned, existing) == (_fragment("a-3", "d3"),)


def test_reconcile_examples_fully_existing_creates_nothing() -> None:
    """A fully equivalent existing dataset creates no examples."""
    _, reconcile = _reconcile_helpers()
    planned = (_fragment("a-1", "d1"), _fragment("a-2", "d2"))
    existing = [
        _Row("a-2", {"input_digest": "d2"}),
        _Row("a-1", {"input_digest": "d1"}),
    ]
    assert reconcile(planned, existing) == ()


def test_reconcile_examples_refuses_conflicting_digest() -> None:
    """A same-id example with a different digest is incompatible state."""
    _, reconcile = _reconcile_helpers()
    planned = (_fragment("a-1", "d1"),)
    with pytest.raises(LangSmithExportError) as exc_info:
        reconcile(planned, [_Row("a-1", {"input_digest": "other"})])
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH


def test_reconcile_examples_refuses_unknown_extra_row() -> None:
    """An existing example the plan does not declare fails closed."""
    _, reconcile = _reconcile_helpers()
    planned = (_fragment("a-1", "d1"),)
    with pytest.raises(LangSmithExportError) as exc_info:
        reconcile(planned, [
            _Row("a-1", {"input_digest": "d1"}),
            _Row("foreign", {"input_digest": "dX"}),
        ])
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH


def test_reconcile_examples_refuses_malformed_row() -> None:
    """A row without the contract digest cannot be verified equivalent."""
    _, reconcile = _reconcile_helpers()
    planned = (_fragment("a-1", "d1"),)
    with pytest.raises(LangSmithExportError) as exc_info:
        reconcile(planned, [_Row("a-1", {"scenario_id": "s"})])
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    with pytest.raises(LangSmithExportError) as exc_info:
        reconcile(planned, [_Row(None, {"input_digest": "d1"})])
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH


def test_reconcile_examples_tolerates_duplicate_identical_rows() -> None:
    """Repeated identical vendor rows are one confirmed existing state."""
    _, reconcile = _reconcile_helpers()
    planned = (_fragment("a-1", "d1"),)
    existing = [
        _Row("a-1", {"input_digest": "d1"}),
        _Row("a-1", {"input_digest": "d1"}),
    ]
    assert reconcile(planned, existing) == ()


def test_reconcile_examples_requires_the_planned_dataset_binding() -> None:
    """An input digest alone does not establish example equivalence.

    The planned metadata binds the committed dataset the scenario belongs to,
    and that dataset digest is what binds the authored expected facts, so a row
    whose dataset binding differs is not the same benchmark example.
    """
    _, reconcile = _reconcile_helpers()
    binding = {"dataset_digest": "d" * 64, "dataset_version": "v1"}
    planned = (_fragment("a-1", "d1", binding),)
    # Equivalent: identical identifier, input digest and dataset binding.
    assert reconcile(
        planned, [_Row("a-1", {"input_digest": "d1"}, dict(binding))]
    ) == ()
    # A different dataset digest is incompatible state even though the
    # identifier and the input digest agree.
    with pytest.raises(LangSmithExportError) as exc_info:
        reconcile(planned, [_Row(
            "a-1", {"input_digest": "d1"},
            {"dataset_digest": "e" * 64, "dataset_version": "v1"},
        )])
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    # A row without any dataset binding cannot be confirmed equivalent.
    with pytest.raises(LangSmithExportError) as exc_info:
        reconcile(planned, [_Row("a-1", {"input_digest": "d1"}, {})])
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH


def test_equivalent_feedback_typed_comparison() -> None:
    """The feedback equivalence check is exactly the read-back comparison."""
    import types

    from reliability_safety_observability.langsmith_adapter import (
        LangSmithFeedbackFragment,
        _equivalent_feedback,
    )

    fragment = LangSmithFeedbackFragment(
        feedback_id="eval-1",
        run_id="run-1",
        key="a.metric",
        score=0.5,
        source_info={"evaluation_id": "eval-1", "other": "ignored"},
    )
    matching = types.SimpleNamespace(
        run_id="run-1", key="a.metric", score=0.5,
        feedback_source=types.SimpleNamespace(
            metadata={"evaluation_id": "eval-1", "extra": "x"}),
    )
    assert _equivalent_feedback(matching, fragment) is True
    for broken in (
        types.SimpleNamespace(run_id="run-2", key="a.metric", score=0.5,
                              feedback_source=types.SimpleNamespace(
                                  metadata={"evaluation_id": "eval-1"})),
        types.SimpleNamespace(run_id="run-1", key="a.other", score=0.5,
                              feedback_source=types.SimpleNamespace(
                                  metadata={"evaluation_id": "eval-1"})),
        types.SimpleNamespace(run_id="run-1", key="a.metric", score=0.9,
                              feedback_source=types.SimpleNamespace(
                                  metadata={"evaluation_id": "eval-1"})),
        types.SimpleNamespace(run_id="run-1", key="a.metric", score=0.5,
                              feedback_source=types.SimpleNamespace(
                                  metadata={"evaluation_id": "other"})),
        types.SimpleNamespace(run_id="run-1", key="a.metric", score=0.5,
                              feedback_source=None),
        types.SimpleNamespace(run_id="run-1", key="a.metric", score=0.5),
    ):
        assert _equivalent_feedback(broken, fragment) is False


def test_bounded_http_status_class_mapping_is_validated_and_allowlisted() -> None:
    """Only validated integer statuses map; unknown stays None, never faked."""
    from reliability_safety_observability.langsmith_adapter import (
        _bounded_status_class,
        _http_status_class_of,
    )

    assert _http_status_class_of(200) == "http_2xx_success"
    assert _http_status_class_of(301) == "http_3xx_redirect"
    assert _http_status_class_of(400) == "http_400_bad_request"
    assert _http_status_class_of(401) == "http_401_unauthorized"
    assert _http_status_class_of(403) == "http_403_forbidden"
    assert _http_status_class_of(404) == "http_404_not_found"
    assert _http_status_class_of(409) == "http_409_conflict"
    assert _http_status_class_of(422) == "http_4xx_client_error"
    assert _http_status_class_of(429) == "http_429_rate_limited"
    assert _http_status_class_of(503) == "http_5xx_server_error"
    for unavailable in (None, "409", 409.0, True, 99, 600, -1):
        assert _http_status_class_of(unavailable) is None
    assert _bounded_status_class("http_409_conflict") == "http_409_conflict"
    assert _bounded_status_class("vendor said: 409") is None
    assert _bounded_status_class(None) is None


def test_bounded_operation_attribution_is_allowlisted() -> None:
    """Only fixed application-owned operation identifiers are attributed."""
    from reliability_safety_observability.langsmith_adapter import (
        _bounded_operation,
    )

    assert _bounded_operation("feedback_reconcile") == "feedback_reconcile"
    assert _bounded_operation("readback_feedback_list") == "readback_feedback_list"
    assert _bounded_operation("POST /examples/bulk?x=1") is None
    assert _bounded_operation(None) is None


# ---------------------------------------------------------------------------
# B-2 repair: the owned boundary hand-off and redirect refusal (Test 21(g)).
# ---------------------------------------------------------------------------


class _RecordingRaw:
    """A ``raw``-shaped object for bounded reads of a fixed body."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, size: int, decode_content: bool = False) -> bytes:
        if not self._body:
            return b""
        # One bounded chunk per read, mimicking a streamed socket.
        chunk = self._body[:65536]
        self._body = self._body[len(chunk):]
        return chunk

    def release_conn(self) -> None:
        return None

    def close(self) -> None:
        return None


class _RecordingAdapter(requests.adapters.HTTPAdapter):
    """Send-counting adapter double returning a fixed canned response."""

    def __init__(
        self, status: int = 200, body: bytes = b"{",
        content_length: int | None = None,
    ) -> None:
        self._status = status
        self._body = body
        self._content_length = content_length
        self.send_calls = 0
        self.send_kwargs: dict = {}

    def send(self, request, **kwargs):
        self.send_calls += 1
        self.send_kwargs = kwargs
        response = requests.Response()
        response.status_code = self._status
        response.headers["Location"] = "http://127.0.0.1:9/redirect"
        if self._content_length is not None:
            response.headers["Content-Length"] = str(self._content_length)
        response.raw = _RecordingRaw(self._body)
        response.request = request
        return response


def _boundary_settings():
    """Build one budgeted settings object for boundary unit tests."""
    return LangSmithSettings(
        enabled=True,
        api_key=SecretStr("lsv2_pt_unit_boundary"),
        api_url="https://1.1.1.1",
        reservation_per_request_usd=0.001,
        run_cost_limit_usd=1.0,
        request_timeout_seconds=3,
    )


def _prepared_request(settings: LangSmithSettings, path: str):
    """Prepare one minimal request for the boundary."""
    prepared = requests.PreparedRequest()
    prepared.prepare(method="POST", url=settings.api_url + path)
    return prepared


def _boundary(
    status: int = 200, body: bytes = b"{}", content_length: int | None = None,
):
    """Build one boundary over a recording adapter and its ledger."""
    from reliability_safety_observability.langsmith_adapter import (
        _OwnedHttpBoundary,
        _RequestLedger,
    )

    settings = _boundary_settings()
    inner = _RecordingAdapter(
        status=status, body=body, content_length=content_length
    )
    ledger = _RequestLedger(
        max_requests=8, reservation_per_request_usd=0.001, run_cost_limit_usd=1.0
    )
    return _OwnedHttpBoundary(settings, ledger, inner, seam=None), inner, ledger


def test_boundary_unit_send_is_supported_and_counted_once() -> None:
    """A normal response flows through one counted zero-argument send.

    The prior implementation passed ``allow_redirects`` to
    ``HTTPAdapter.send`` and every request died as ``transport_rejected``;
    the supported kwargs now flow and each request is sent exactly once.
    """
    settings = _boundary_settings()
    boundary, inner, ledger = _boundary(body=b'{"ok": true}')
    prepared = _prepared_request(_boundary_settings(), "/datasets")
    response = boundary.send(prepared)
    assert inner.send_calls == 1
    assert "allow_redirects" not in inner.send_kwargs
    assert inner.send_kwargs["timeout"] == settings.request_timeout_seconds
    assert response.json() == {"ok": True}
    assert ledger.requests_sent == 1
    assert ledger.requests_refused == 0


def test_boundary_refuses_every_redirect_without_following() -> None:
    """Any 3xx status is refused outright; a loopback Location is never used.

    Contract Test 21(g): a redirect (or proxy bounce) toward loopback is
    detected and refused, and no redirect is followed.
    """
    for status in (301, 302, 303, 307, 308):
        boundary, inner, ledger = _boundary(status=status, body=b"")
        prepared = _prepared_request(_boundary_settings(), "/info")
        with pytest.raises(LangSmithExportError) as exc_info:
            boundary.send(prepared)
        assert exc_info.value.reason == RefusalSource.REDIRECT
        assert inner.send_calls == 1  # Never followed or repeated at boundary level.
        assert ledger.requests_sent == 1  # The reservation is never refunded.


def test_boundary_is_the_only_zero_retry_send_lane() -> None:
    """Failing responses are never retried by the boundary or its adapter.

    The mounted adapter uses ``max_retries=0`` and the boundary never repeats
    a send, so one failing response means exactly one adapter send.
    """
    boundary, inner, _ledger = _boundary(status=500, body=b"temporary failure")
    prepared = _prepared_request(_boundary_settings(), "/runs")
    # Flushed into the SDK, a 500 raises for status; boundary passes it through.
    response = boundary.send(prepared)
    assert response.status_code == 500
    assert inner.send_calls == 1  # Zero retries at the owned lane.


def test_transport_constructs_client_only_with_explicit_opt_in(monkeypatch) -> None:
    """B-1: the opt-in gate is actually forwarded to the activation check.

    A fully configured live transport without opt-in is refused with the
    opt-in message; with opt-in it reaches real construction over a publicly
    routable literal origin while nothing is sent.
    """
    import langsmith.client as langsmith_client_module
    import test_langsmith_live as live_for

    import reliability_safety_observability.langsmith_adapter as adapter_module
    from reliability_safety_observability.errors import ConfigurationError

    runtime = live_for.runtime
    settings_for = live_for.settings_for

    constructed: list = []

    class _StubClient:
        def __init__(self, **kwargs) -> None:
            constructed.append(kwargs)

    gate_spy_calls: list[tuple] = []
    real_gate = adapter_module.require_live_langsmith

    def gate_spy(*args, **kwargs):
        gate_spy_calls.append((args, kwargs))
        return real_gate(*args, **kwargs)

    monkeypatch.setattr(langsmith_client_module, "Client", _StubClient)
    monkeypatch.setattr(adapter_module, "require_live_langsmith", gate_spy)
    transport_settings = settings_for(api_url="https://1.1.1.1")
    with pytest.raises(ConfigurationError, match="opt_in"):
        adapter_module.LangSmithSdkTransport(transport_settings, runtime=runtime())
    assert not constructed
    assert not gate_spy_calls or gate_spy_calls[0][1].get("opt_in") is not True
    transport = adapter_module.LangSmithSdkTransport(
        transport_settings, runtime=runtime(), opt_in=True
    )
    assert constructed, "The SDK client must be the only construction lane."
    assert isinstance(transport._client, _StubClient)
    assert transport.accounting()["requests_sent"] == 0
    assert gate_spy_calls[-1][1]["opt_in"] is True


def test_transport_refuses_prohibited_endpoint_before_client_construction(
    monkeypatch,
) -> None:
    """B-5: qualification precedes any SDK construction or credential use."""
    import langsmith.client as langsmith_client_module
    import test_langsmith_live as live_for

    import reliability_safety_observability.langsmith_adapter as adapter_module
    from reliability_safety_observability.errors import ConfigurationError

    runtime = live_for.runtime
    settings_for = live_for.settings_for

    constructed: list = []

    class _StubClient:
        def __init__(self, **kwargs) -> None:
            constructed.append(kwargs)

    monkeypatch.setattr(langsmith_client_module, "Client", _StubClient)
    with pytest.raises(ConfigurationError, match="qualifica"):
        adapter_module.LangSmithSdkTransport(
            settings_for(api_url="https://127.1"), runtime=runtime(), opt_in=True
        )
    assert not constructed  # Nothing was built, and the key was never unwrapped.


def test_client_construction_disables_batching_and_prompt_cache(monkeypatch) -> None:
    """The construction call never enables batch tracing or prompt caching.

    Contract Test 22: no prompt-cache or tracing thread can start because the
    parameters that create them are hard-disabled at construction.
    """
    import langsmith.client as langsmith_client_module
    import test_langsmith_live as live_for

    import reliability_safety_observability.langsmith_adapter as adapter_module

    runtime = live_for.runtime
    settings_for = live_for.settings_for

    captured: list = []

    class _StubClient:
        def __init__(self, **kwargs) -> None:
            captured.append(kwargs)

    monkeypatch.setattr(langsmith_client_module, "Client", _StubClient)
    adapter_module.LangSmithSdkTransport(
        settings_for(api_url="https://1.1.1.1"), runtime=runtime(), opt_in=True
    )
    assert captured[0]["auto_batch_tracing"] is False
    assert captured[0]["disable_prompt_cache"] is True
    assert captured[0]["retry_config"].total == 0


_RELEVANT_THREAD_PREFIXES = ("langsmith", "LangSmith", "module7")


def test_transport_thread_lifecycle_leaves_no_relevant_thread_behind():
    """Construction, use and close leave no LangSmith/Story 6 thread running.

    Contract Test 22 durability: the accepted configuration disables batch
    tracing and prompt caching, so no background vendor thread starts; the
    only relevant thread is the bounded lifecycle worker, which exists only
    during an in-flight bounded operation. The comparison observes relevant
    thread state before construction, after construction, after use and
    after close — never globally asserting Python has no threads at all.
    """
    import threading
    import time

    import test_langsmith_seam as seam_support

    from reliability_safety_observability.langsmith_adapter import (
        _operation_busy,
    )

    def relevant_threads() -> list[str]:
        return [
            thread.name
            for thread in threading.enumerate()
            if any(
                thread.name.startswith(prefix)
                for prefix in _RELEVANT_THREAD_PREFIXES
            )
        ]

    plan = seam_support.subset_plan(1)
    before = relevant_threads()
    transport = seam_support.gated_transport(seam_support.SeamDouble(plan))
    after_construction = relevant_threads()
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    _ = counts
    after_use = relevant_threads()
    assert transport.close() is True
    for _ in range(300):
        if not relevant_threads():
            break
        time.sleep(0.01)
    after_close = relevant_threads()
    assert before == []
    assert after_construction == []  # No background vendor thread started.
    assert after_use == []  # No bounded-operation thread remained after use.
    assert _operation_busy(transport) is False
    assert after_close == []  # Nothing relevant left behind after close.


def test_repeated_export_of_the_same_run_is_refused_without_requests() -> None:
    """Test 20: a repeated export of one run_id is refused with no requests."""
    plan = export_plan_subset()
    fake = FakeLangSmithSdkTransport()
    fake.submit_plan(plan)
    assert len(fake.submitted) == 1
    with pytest.raises(LangSmithExportError) as exc_info:
        fake.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.REPEAT_EXPORT
    assert len(fake.submitted) == 1  # No second submission happened.


def export_plan_subset():
    """Build one deterministic export plan over a two-scenario subset."""
    dataset = load_benchmark_dataset()
    engine = EvaluationEngine()
    exported_subset = tuple(dataset.scenario_ids[:2])
    output = asyncio.run(engine.run(
        dataset,
        target_id="reference_default",
        target_version=1,
        target_factory=ReferenceTarget.build,
        scenario_ids=exported_subset,
    ))
    return build_export_plan(
        output.result,
        dataset,
        settings_for(),
        report_digest=canonical_digest(benchmark_report(output, exported_subset, None)),
        exported_subset=exported_subset,
    )


# ---------------------------------------------------------------------------
# Test 20: application-owned budget behavior and accounting.
# ---------------------------------------------------------------------------


def _ledger(**override):
    """Build one request ledger for bounded budget tests."""
    from reliability_safety_observability.langsmith_adapter import _RequestLedger

    values = {
        "max_requests": 4,
        "reservation_per_request_usd": 0.01,
        "run_cost_limit_usd": 0.05,
    }
    values.update(override)
    return _RequestLedger(**values)


def test_ledger_pre_run_planning_refuses_without_sending() -> None:
    """A plan that cannot fit is refused before the first request."""
    ledger = _ledger()
    assert ledger.plan_requests(4) is True
    exhausted = _ledger(max_requests=3)
    assert exhausted.plan_requests(4) is False
    assert exhausted.requests_refused == 4
    assert exhausted.requests_sent == 0
    over_budget = _ledger()
    assert over_budget.plan_requests(6) is False  # 6 * 0.01 > 0.05
    assert over_budget.requests_sent == 0


def test_ledger_charges_before_send_and_never_refunds() -> None:
    """Reservations are charged before sending and never refunded."""
    ledger = _ledger(max_requests=2, run_cost_limit_usd=0.02)
    assert ledger.charge() is True
    assert ledger.cost_used_usd == 0.01
    assert ledger.charge() is True
    assert ledger.cost_used_usd == 0.02
    assert ledger.charge() is False  # The run cost limit is exhausted.
    assert ledger.requests_refused == 1
    assert ledger.requests_sent == 2
    assert ledger.cost_used_usd == 0.02  # Never refunded.
    assert ledger.accounting() == {
        "cost_limit_usd": 0.02,
        "cost_used_usd": 0.02,
        "reservation_per_request_usd": 0.01,
        "requests_sent": 2,
        "requests_refused": 1,
        "basis": "configured_reservation",
    }


def test_ledger_missing_reservation_is_refused_everywhere() -> None:
    """A missing reservation refuses both planning and sending."""
    ledger = _ledger(reservation_per_request_usd=None)
    assert ledger.plan_requests(1) is False
    assert ledger.charge() is False
    assert ledger.requests_sent == 0


def test_ledger_explicit_zero_reservation_permits_bounded_requests() -> None:
    """An explicit zero reservation still respects the request cap."""
    ledger = _ledger(reservation_per_request_usd=0.0)
    assert ledger.plan_requests(4) is True
    assert all(ledger.charge() for _ in range(4)) is True
    assert ledger.charge() is False  # Only the request count caps here.
    assert ledger.cost_used_usd == 0.0  # Deterministic zero accounting.
    assert ledger.accounting()["cost_used_usd"] == 0.0


def test_ledger_planned_count_is_validated() -> None:
    """A negative planned count is refused as malformed input."""
    with pytest.raises(ValueError):
        _ledger().plan_requests(-1)


# ---------------------------------------------------------------------------
# Test 14 (unit): log sanitization behavior.
# ---------------------------------------------------------------------------


def test_log_filter_collapses_sdk_records_without_any_vendor_text() -> None:
    """The configured key value never survives, nor any vendor text at all.

    Contract Test 14(c): for SDK-owned records the whole vendor message is
    collapsed to the fixed application-owned representation; configured
    values, shaped secrets, password-style content and arbitrary canaries are
    all physically absent, and no "[REDACTED]" fragment remains either.
    """
    import logging

    from reliability_safety_observability.langsmith_adapter import _SecretLogFilter

    secret = "lsv2_pt_synthetic_credential_value_9"
    canary = "arbitrary-unconfigured-canary-token-q9"
    filtre = _SecretLogFilter([secret])
    record = logging.LogRecord(
        "langsmith.client", logging.ERROR, "x", 0, "failed: %s", (secret,),
        exc_info=None,
    )
    assert filtre.filter(record) is True
    message = record.getMessage()
    assert secret not in message
    assert "[REDACTED]" not in message
    # The rendered record is the fixed elision, nothing else.
    assert "vendor message text is not rendered" in message

    shaped = logging.LogRecord(
        "langsmith.client", logging.WARNING, "x", 0,
        f"error Authorization: Bearer {canary}", (), exc_info=None,
    )
    assert filtre.filter(shaped) is True
    assert canary not in shaped.getMessage()

    password_record = logging.LogRecord(
        "langsmith.client", logging.ERROR, "x", 0,
        f"discardable vendor text password=hunter2 {canary}", (), exc_info=None,
    )
    assert filtre.filter(password_record) is True
    assert "hunter2" not in password_record.getMessage()
    assert canary not in password_record.getMessage()
    # Application-side severity survives; the message content does not.
    assert shaped.levelname == "WARNING"
    assert password_record.levelname == "ERROR"


def test_log_filter_via_attached_filter_absorbs_interpolated_records() -> None:
    """An actual attached filter absorbs a LangSmith-style interpolated record.

    The Reviewer-style probe: a real transport attaches the filter to the
    ``langsmith.client`` logger; an interpolated record carrying arbitrary,
    non-configured, non-pattern secret tokens plus an exception object is
    emitted through it and a handler captures both record and rendered text.
    The arbitrary tokens, the rendered vendor text and the traceback are
    physically absent from both.
    """
    import logging

    from reliability_safety_observability.config import RuntimeSettings
    from reliability_safety_observability.domain import ExecutionMode
    from reliability_safety_observability.langsmith_adapter import (
        LangSmithSdkTransport,
    )

    arbitrary = "unauthorized-tls-fingerprint-canary-7f3a"
    second = "vendor-internal-email-canary@example.invalid"

    captured: list[tuple[object, str]] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append((record, record.getMessage()))

    runtime = RuntimeSettings(
        mode=ExecutionMode.LIVE,
        live_integrations_enabled=True,
        provider_api_key=SecretStr("provider-key"),
    )
    settings = LangSmithSettings(
        enabled=True,
        api_key=SecretStr("lsv2_pt_seam_synthetic"),
        api_url="https://198.51.100.1",
        reservation_per_request_usd=0.001,
        run_cost_limit_usd=1.0,
    )
    transport = LangSmithSdkTransport(
        settings, runtime=runtime, in_process_seam=lambda observed, prepared: b"",
        opt_in=True,
    )
    try:
        logger = logging.getLogger("langsmith.client")
        handler = _Capture()
        logger.addHandler(handler)
        try:
            error = RuntimeError(
                f"post https://api.smith.langchain.com/runs failed for "
                f"token {arbitrary} and key {second}"
            )
            logger.error(
                "SDK create_run request failed for token %s key %s",
                arbitrary, second,
            )
            logger.exception("SDK batch failure", exc_info=error)
        finally:
            logger.removeHandler(handler)
    finally:
        transport.close()
    assert captured
    for _record, rendered in captured:
        assert arbitrary not in rendered
        assert second not in rendered
        assert "create_run" not in rendered
        assert "api.smith.langchain.com" not in rendered
        assert "[REDACTED]" not in rendered
        assert rendered.count("LangSmith SDK log record elided") >= 0
    for record, rendered in captured:
        assert record.exc_info is None and record.exc_text is None
        assert record.stack_info is None
        assert rendered.startswith("LangSmith SDK log record elided")


def test_log_filter_keeps_application_records_rendering_normally() -> None:
    """Ordinary application records during containment render normally."""
    import logging

    from reliability_safety_observability.langsmith_adapter import _SecretLogFilter

    configured = "lsv2_pt_app_lane_value"
    filtre = _SecretLogFilter([configured])
    record = logging.LogRecord(
        "app.components.evaluated", logging.INFO, "x", 0,
        "evaluation completed for %s rows", (27,), exc_info=None,
    )
    assert filtre.filter(record) is True
    assert record.getMessage() == "evaluation completed for 27 rows"
    secret_record = logging.LogRecord(
        "app.components.export", logging.ERROR, "x", 0,
        f"unexpected pass-through of {configured}", (), exc_info=None,
    )
    assert filtre.filter(secret_record) is True
    assert configured not in secret_record.getMessage()
    assert "[REDACTED]" in secret_record.getMessage()


def test_log_filter_scrubs_unknown_secret_bearing_exception_text() -> None:
    """Secret-shaped exception text is scrubbed even with no known values.

    Contract Test 14(c)+(d): unknown credential material inside exception text
    is redacted, and tracebacks can never bypass the sanitization.
    """
    import logging

    from reliability_safety_observability.langsmith_adapter import _SecretLogFilter

    filtre = _SecretLogFilter([])
    for secret_text in (
        "Connection refused: Authorization: Bearer lsv2_pt_unknown_123",
        "config error api_key: lsv2_pt_unknown_123 (see docs)",
        'header {"Authorization": "Bearer lsv2_pt_unknown_123"}',
        "password=hunter2 unexpected",
    ):
        record = logging.LogRecord(
            "langsmith.client", logging.ERROR, "x", 0, secret_text, (), exc_info=None
        )
        assert filtre.filter(record) is True
        message = record.getMessage()
        assert "lsv2_pt_unknown_123" not in message
        assert "hunter2" not in message
    traceback_record = logging.LogRecord(
        "langsmith.client", logging.ERROR, "x", 0, "op failed", (), exc_info=None
    )
    normalized = filtre.filter(traceback_record)
    assert normalized is True
    assert traceback_record.exc_info is None
    assert traceback_record.exc_text is None
    assert traceback_record.stack_info is None


def test_log_filter_survives_unformattable_records() -> None:
    """Unformattable third-party records collapse to a fixed safe message."""
    import logging

    from reliability_safety_observability.langsmith_adapter import _SecretLogFilter

    filtre = _SecretLogFilter(["whatever"])
    record = logging.LogRecord(
        "langsmith.client", logging.ERROR, "x", 0, "%d %s", ("not-a-number",), None
    )
    assert filtre.filter(record) is True
    assert record.getMessage() == (
        "LangSmith SDK log record elided; vendor message text is not rendered."
    )
    assert "whatever" not in record.getMessage()


# ---------------------------------------------------------------------------
# Test 18 (durable): whole-run deadline and response-size cap.
# ---------------------------------------------------------------------------


def _stub_benchmark(run_id: str):
    """Minimal benchmark-shaped object for direct supervisor tests."""
    import types

    return types.SimpleNamespace(
        run=types.SimpleNamespace(
            result=types.SimpleNamespace(run_id=run_id)
        )
    )


def _clock_sequence(values: list[float]):
    """One deterministic monotonic clock returning scheduled values."""
    state = {"calls": 0, "values": values}

    def clock() -> float:
        index = min(state["calls"], len(state["values"]) - 1)
        state["calls"] += 1
        return state["values"][index]

    return clock, state


def test_response_body_cap_refuses_oversized_content_length(monkeypatch) -> None:
    """A declared body over the fixed ceiling is refused without reads.

    Contract Test 18: Content-Length above ``MAX_RESPONSE_BODY_BYTES`` yields
    the fixed ``response_too_large`` refusal, exactly one charged request and
    zero retries; the refusal is a transport refusal and can never mint
    ``live_vendor``.
    """
    from reliability_safety_observability.domain import EvidenceClass
    from reliability_safety_observability.langsmith_adapter import (
        MAX_RESPONSE_BODY_BYTES,
    )

    oversized = MAX_RESPONSE_BODY_BYTES + 1
    boundary, inner, ledger = _boundary(
        body=b'{"ok": true}', content_length=oversized
    )
    prepared = _prepared_request(_boundary_settings(), "/info")
    with pytest.raises(LangSmithExportError) as exc_info:
        boundary.send(prepared)
    assert exc_info.value.reason == RefusalSource.OVERSIZED_RESPONSE
    assert inner.send_calls == 1
    assert ledger.requests_sent == 1  # Charged and never refunded.
    # A transport-level refusal never mints live_vendor anywhere.
    from reliability_safety_observability.langsmith_adapter import (
        FakeLangSmithSdkTransport,
        LangSmithSdkTransport,
    )
    assert LangSmithSdkTransport.evidence_class is EvidenceClass.MOCKED_PROVIDER_CONTRACT
    assert FakeLangSmithSdkTransport.evidence_class is not EvidenceClass.LIVE_VENDOR


def test_response_body_cap_refuses_oversized_streamed_body() -> None:
    """An actually-streamed body over the cap is refused during the read."""
    from reliability_safety_observability.langsmith_adapter import (
        MAX_RESPONSE_BODY_BYTES,
    )

    oversized_body = b"x" * (MAX_RESPONSE_BODY_BYTES + 1)
    boundary, inner, ledger = _boundary(
        body=oversized_body, content_length=None
    )
    prepared = _prepared_request(_boundary_settings(), "/feedback")
    with pytest.raises(LangSmithExportError) as exc_info:
        boundary.send(prepared)
    assert exc_info.value.reason == RefusalSource.OVERSIZED_RESPONSE
    assert inner.send_calls == 1
    assert ledger.requests_sent == 1


def test_whole_run_deadline_already_exhausted_before_first_request(monkeypatch):
    """An exhausted deadline refuses the run before any request begins.

    Direct supervisor test with injected deterministic timing: the deadline
    reading is already beyond the whole-run bound, so no request starts, the
    ledger is never charged, and the fixed ``timeout_unresolved`` status is
    returned without minting ``live_vendor``.
    """
    import test_langsmith_seam as seam_support

    from reliability_safety_observability.langsmith_adapter import _execute_live

    plan = seam_support.subset_plan(1)
    transport = seam_support.gated_transport(seam_support.SeamDouble(plan))
    monkeypatch.setattr(
        "reliability_safety_observability.langsmith_adapter._MONOTONIC_CLOCK",
        lambda: 10_000.0,
    )
    result = _execute_live(
        transport, plan, _stub_benchmark(plan.run_id), "0" * 64, None,
        deadline=0.0,
    )
    assert result.outcome == "timeout_unresolved"
    assert result.evidence_class is None
    assert result.expected_examples == len(plan.examples)
    assert result.confirmed_examples == 0
    assert transport.accounting()["requests_sent"] == 0
    assert transport._boundary.observed == []
    assert transport.close() is True


def test_whole_run_deadline_exhausted_between_bounded_operations(monkeypatch):
    """Exhaustion between two bounded ops never begins the second request.

    The submit fits within the deadline; the readback returns partial counts
    (never confirmed), and before the next readback attempt the injected
    clock exhausts the whole-run bound. The second request never begins, the
    submit's charged requests and cost reservations remain correct (never
    refunded), and the fixed ``timeout_unresolved`` status is returned
    without minting ``live_vendor``.
    """
    import test_langsmith_seam as seam_support

    from reliability_safety_observability.langsmith_adapter import _execute_live

    plan = seam_support.subset_plan(1)
    missing_row = seam_support.SeamDouble(plan).readback_feedback_rows()[:-1]
    seam = seam_support.SeamDouble(plan, feedback_rows=missing_row)
    settings = seam_support.settings_for(readback_interval_seconds=0.0)
    transport = seam_support.LangSmithSdkTransport(
        settings, runtime=seam_support.runtime(), in_process_seam=seam, opt_in=True
    )
    clock, _state = _clock_sequence([10.0] * 4 + [100_000.0])
    monkeypatch.setattr(
        "reliability_safety_observability.langsmith_adapter._MONOTONIC_CLOCK",
        clock,
    )
    result = _execute_live(
        transport, plan, _stub_benchmark(plan.run_id), "0" * 64, None,
        deadline=50.0,
    )
    assert result.outcome == "timeout_unresolved"
    assert result.evidence_class is None
    accounting = transport.accounting()
    assert accounting["requests_sent"] > 0  # Submit stayed charged.
    assert accounting["requests_sent"] == len(transport._boundary.observed)
    observed_at_end = len(transport._boundary.observed)
    transport.close()
    # Closing issues nothing further; the log snapshot is final and stable.
    assert len(transport._boundary.observed) == observed_at_end


def test_readback_loop_cannot_begin_after_deadline(monkeypatch):
    """A matching first readback cannot be extended past the deadline.

    Even when a matching readback can succeed in time, exhaustion before the
    next attempt keeps the loop bounded: no further request begins, and the
    run reports the fixed unresolved status never minting ``live_vendor``.
    """
    import test_langsmith_seam as seam_support

    from reliability_safety_observability.langsmith_adapter import _execute_live

    plan = seam_support.subset_plan(1)
    # Partial counts force the loop to try again, confronting the deadline.
    missing_row = seam_support.SeamDouble(plan).readback_feedback_rows()[:-1]
    seam = seam_support.SeamDouble(plan, feedback_rows=missing_row)
    settings = seam_support.settings_for(readback_interval_seconds=0.0)
    transport = seam_support.LangSmithSdkTransport(
        settings, runtime=seam_support.runtime(), in_process_seam=seam, opt_in=True
    )
    clock, _state = _clock_sequence([10.0, 10.0, 10.0, 100_000.0])
    monkeypatch.setattr(
        "reliability_safety_observability.langsmith_adapter._MONOTONIC_CLOCK",
        clock,
    )
    result = _execute_live(
        transport, plan, _stub_benchmark(plan.run_id), "0" * 64, None,
        deadline=50.0,
    )
    assert result.outcome == "timeout_unresolved"
    assert result.evidence_class is None
    assert result.confirmed_examples == 0 and result.confirmed_feedback == 0
    # The exhaustion itself issues nothing further; the run is unresolved.
    assert transport.close() is True


def test_deadline_refused_mid_submit_keeps_charges_and_refuses_rest(monkeypatch):
    """Exhaustion inside one submit: charged requests stay; later ones refuse."""
    import test_langsmith_seam as seam_support

    from reliability_safety_observability.langsmith_adapter import _execute_live

    plan = seam_support.subset_plan(1)
    transport = seam_support.gated_transport(seam_support.SeamDouble(plan))
    transport._boundary._live_deadline = 50.0  # Whole-run deadline applied.
    # First few clock readings run under the deadline, then exhaust forever.
    clock, _state = _clock_sequence(
        [10.0, 10.0, 10.0, 10.0, 10.0, 100_000.0]
    )
    monkeypatch.setattr(
        "reliability_safety_observability.langsmith_adapter._MONOTONIC_CLOCK",
        clock,
    )
    result = _execute_live(
        transport, plan, _stub_benchmark(plan.run_id), "0" * 64, None,
        deadline=50.0,
    )
    assert result.outcome == "timeout_unresolved"
    assert result.evidence_class is None
    accounting = transport.accounting()
    assert accounting["requests_sent"] >= 1  # Earlier requests stay charged.
    # No refund: accounting equals the requests actually sent.
    assert accounting["requests_sent"] == len(transport._boundary.observed)
    transport.close()


def test_ownership_timeout_close_busy_and_eventual_release(monkeypatch):
    """Test 19 ownership: per-op bound, busy conflict, close_busy, release.

    A blocked submit keeps ownership past the per-operation bound; a
    conflicting readback is refused as ``busy``; closing an unresolved
    operation reports ``close_busy`` without a completed close or an
    early release; ownership releases exactly when the underlying
    operation genuinely resolves, with no duplicate side effect and no
    evidence upgrade.

    The per-operation bound times out while the whole-run deadline still has
    time left: the result is still the fixed unresolved status, but the
    deadline enforcement itself never fired (no boundary refusal flag), and
    ownership is retained while unresolved — the two controls stay distinct.
    """
    import threading

    import test_langsmith_seam as seam_support

    from reliability_safety_observability.langsmith_adapter import (
        _close_state,
        _operation_busy,
        read_back_bounded,
        submit_plan_bounded,
    )

    plan = seam_support.subset_plan(1)
    transport = seam_support.gated_transport(seam_support.SeamDouble(plan))
    release = threading.Event()
    executed: list[int] = []

    def blocking_execute(plan_argument):
        executed.append(1)
        release.wait(30)
        raise LangSmithExportError(RefusalSource.MALFORMED_PLAN)

    monkeypatch.setattr(transport, "_execute_plan", blocking_execute)
    submit_result, _payload, _thread = asyncio.run(submit_plan_bounded(
        transport, plan, 0.05
    ))
    assert submit_result == "timeout"
    assert _operation_busy(transport) is True
    assert transport._boundary._deadline_refused is False
    busy_result, _counts, _thread = asyncio.run(read_back_bounded(transport, plan, 0.05))
    assert busy_result == "busy"  # Conflicting operation refused.
    close_outcome = asyncio.run(_close_state(transport, 0.05))
    assert close_outcome == "close_busy"  # Unresolved ownership never closes.
    release.set()
    import time

    for _ in range(200):
        if not _operation_busy(transport):
            break
        time.sleep(0.01)
    assert not _operation_busy(transport)
    close_outcome = asyncio.run(_close_state(transport, 30))
    assert close_outcome == "closed"  # Released only after resolution.
    assert executed == [1]  # Side effect ran exactly once.


def test_validation_classifier_maps_documented_shapes_and_fails_safe():
    """The 400/422 classifier emits only fixed tokens, never vendor content.

    Documented shapes (the vendor's semantic-validation message bodies and
    the published FastAPI validation-item list) map to fixed field tokens in
    fixed precedence; every unsupported representation — empty, malformed
    JSON, non-object JSON, unmatched content, authorization-shaped text,
    deep nesting and oversized bodies — fails safe to a fixed token. No
    vendor-derived string can become an output label.
    """
    documented = {
        # Documented semantic-validation message shape (observed vendor 400
        # bodies for run ingestion; the message names the invariant field).
        b'{"error":"Bad request: invalid \'dotted_order\': trace_id '
        b'11111111-1111-5111-8111-111111111111 does not match first part of '
        b'dotted_order for run_id 22222222-2222-5222-8222-222222222222"}':
            "validation_dotted_order",
        b'{"detail":"dotted_order must contain a single part for root runs '
        b'for run_id:a trace_id:b dotted_order:c parent_run_id:None"}':
            "validation_dotted_order",
        b'{"error":"Bad request: invalid \'dotted_order\': trace_id a does '
        b'not match first part of dotted_order b for run_id c '
        b'trace_id 99999999-9999-5999-8999-999999999999"}':
            "validation_dotted_order",
        b'{"error":"invalid reference_example_id for run_id a"}':
            "validation_reference_example",
        # Documented FastAPI validation-item shape (published schema).
        b'{"detail":[{"loc":["body","trace_id"],"msg":"m","type":"missing"}]}':
            "validation_trace_identity",
        b'{"detail":[{"loc":["body","run_type"],"msg":"unexpected","type":"enum"}]}':
            "validation_run_type",
        b'{"detail":[{"loc":["body","end_time"],"msg":"m","type":"value_error"}]}':
            "validation_run_timestamp",
        # An arbitrary vendor field name can never become an output label.
        b'{"detail":[{"loc":["body","custom_vendor_field"],"msg":"m","type":"missing"}]}':
            "validation_missing_field",
        b'{"detail":[{"loc":["body","another_unknown"],"msg":"m","type":"value_error"}]}':
            "validation_structured_shape",
        # Documented ErrorResponse shape with the details JSON string.
        b'{"error":"Invalid request: missing required fields",'
        b'"details":"{\\"field\\":\\"dataset_id\\",\\"reason\\":\\"required\\"}"}':
            "validation_missing_field",
        # Authorization-shaped content cannot escape into the token.
        b'{"error":"Authorization: Bearer lsv2_pt_something rejected"}':
            "validation_message_unmatched",
    }
    for body, expected in documented.items():
        assert _validation_category_of_body(body) == expected
    unsafe = {
        b"": "validation_unstructured",
        None: "validation_unstructured",
        b"<html>gateway blocked</html>": "validation_unstructured",
        b'["unexpected"]': "validation_unstructured",
        b'"just a string"': "validation_unstructured",
        b"123": "validation_unstructured",
        b'{"unrelated": true}': "validation_unstructured",
        (("[" * 60000) + ("]" * 60000)).encode("ascii"):
            "validation_unstructured",
        b"x" * (1_048_577): "validation_unstructured",
    }
    for body, expected in unsafe.items():
        assert _validation_category_of_body(body) == expected
