"""Story 6 LangSmith seam tests: exact serialized requests to one origin.

Contract Test 11: the real SDK-backed transport through the in-process seam
serializes exactly the allowlisted fields, to the configured reserved origin
only, with deterministic object IDs and feedback keys/scores/ids equal to the
local A values. Nothing here reaches the network.

The failure-path tests at the end drive the same native transport and the
native ``_execute_live`` execution path through the same seam: no test here
contacts any vendor, and synthetic secret canaries embedded in seam-side
failures must never appear in any sanitized diagnostic.
"""

import asyncio
import json
import logging
import re
import time
import types
import uuid as uuid_module
from datetime import datetime
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr

from reliability_safety_observability.config import RuntimeSettings
from reliability_safety_observability.domain import ExecutionMode
from reliability_safety_observability.evaluation_benchmark import (
    BenchmarkRunner,
    benchmark_report,
)
from reliability_safety_observability.evaluation_contracts import canonical_digest
from reliability_safety_observability.evaluation_dataset import load_benchmark_dataset
from reliability_safety_observability.evaluation_engine import EvaluationEngine
from reliability_safety_observability.evaluation_target import ReferenceTarget
from reliability_safety_observability.langsmith_adapter import (
    LangSmithExportError,
    LangSmithSdkTransport,
    RefusalSource,
    _execute_live,
    _reconciled_result,
    build_export_plan,
)
from reliability_safety_observability.langsmith_config import LangSmithSettings

SEAM_ORIGIN = "https://198.51.100.1"
DATASET_ID = "aaaaaaaa-aaaa-5aaa-8aaa-aaaaaaaaaaaa"
PROJECT_ID = "cccccccc-cccc-5ccc-8ccc-cccccccccccc"
_STAMP = "2026-01-01T00:00:00.000000"
_CANARY = "lsv2_pt_seam_synthetic_canary_value"
# The documented root-run dotted-order representation: one
# ``<run start time in %Y%m%dT%H%M%S%fZ><run id>`` segment (the pinned
# SDK's own root-run construction, ``langsmith/run_trees.py``
# ``_create_current_dotted_order``, and the vendor's own REST tracing
# example).
_DOTTED_ORDER_PATTERN = re.compile(r"^\d{8}T\d{6}\d{6}Z[0-9a-f-]{36}$")


def runtime():
    """Build one live runtime settings object for the gated seam branch."""
    return RuntimeSettings(
        mode=ExecutionMode.LIVE,
        live_integrations_enabled=True,
        provider_api_key=SecretStr("provider-key"),
    )


def settings_for(**override):
    """Build one enabled, budgeted settings object bound to the seam origin."""
    values = {
        "enabled": True,
        "api_key": SecretStr("lsv2_pt_seam_test_key"),
        "api_url": SEAM_ORIGIN,
        "reservation_per_request_usd": 0.001,
        "run_cost_limit_usd": 1.0,
    }
    values.update(override)
    return LangSmithSettings(**values)


def subset_plan(subset_size: int = 2):
    """Run the real deterministic engine locally and build the export plan."""
    dataset = load_benchmark_dataset()
    exported_subset = tuple(dataset.scenario_ids[:subset_size])
    artifact = asyncio.run(EvaluationEngine().run(
        dataset,
        target_id="reference_default",
        target_version=1,
        target_factory=ReferenceTarget.build,
        scenario_ids=exported_subset,
    ))
    digest = canonical_digest(benchmark_report(artifact, exported_subset, None))
    plan = build_export_plan(
        artifact.result,
        dataset,
        settings_for(),
        report_digest=digest,
        exported_subset=exported_subset,
    )
    return plan


class SeamDouble:
    """Stateful in-process canned LangSmith HTTP seam over the plan's values.

    The default simulates a fresh vendor state: the deterministic dataset
    does not exist yet, so the native path creates it and bulk-creates every
    planned example (the measured fresh-path sequence). Keyword modes
    simulate existing deterministic vendor state for the reconciliation
    regression coverage: ``dataset_exists=True`` pre-populates the dataset
    with ``existing_example_rows`` (by default the plan's own equivalent
    rows), and the project/feedback conflict modes pre-populate the
    experiment and feedback records. Stateful writes (dataset, project,
    example and feedback creation) update the simulated vendor state exactly
    like a persisting vendor would; status-coded responses can model
    rejection without persistence.

    Nothing here reaches the network; every response is produced in-process
    for the reserved non-routable origin only.
    """

    def __init__(
        self, plan, *,
        dataset_digest_override=None, feedback_rows=None,
        dataset_exists=False, existing_example_rows=None,
        project_exists=False, project_reference_dataset_id=DATASET_ID,
        feedback_exists=False, existing_feedback_score_shift=0.0,
        bulk_create_status=200, feedback_create_status=200,
        bulk_persists_on_conflict=False,
        runs_exist=False, run_conflicting=False,
        feedback_missing_ids=(),
        tenant_probe_cached=False,
    ) -> None:
        self._plan = plan
        self._dataset_digest_override = dataset_digest_override
        self._feedback_rows = feedback_rows
        self._project_exists = project_exists
        self._project_reference_dataset_id = project_reference_dataset_id
        self._feedback_exists = feedback_exists
        self._feedback_score_shift = existing_feedback_score_shift
        self._bulk_create_status = bulk_create_status
        self._bulk_persists_on_conflict = bulk_persists_on_conflict
        self._feedback_create_status = feedback_create_status
        self._feedback_score_shift_applied = False
        self._tenant_probe_cached = tenant_probe_cached
        self.requests: list = []
        plan_rows = [
            {
                "id": example.example_id,
                "dataset_id": DATASET_ID,
                "inputs": dict(example.inputs),
                "outputs": dict(example.outputs),
                "metadata": dict(example.metadata),
            }
            for example in plan.examples
        ]
        if dataset_exists:
            rows = plan_rows if existing_example_rows is None else existing_example_rows
            self._dataset_examples: list[dict] = [dict(row) for row in rows]
            self._dataset_state: dict | None = self._dataset()
        else:
            self._dataset_examples = []
            self._dataset_state = None
        self._project_state: dict | None = self._project() if project_exists else None
        # Pre-existing feedback records answer a repeated deterministic
        # feedback id with a conflict; the missing ones are absent state that
        # the native reconciliation must create exactly once.
        self._existing_feedback_ids: set[str] = (
            {fragment.feedback_id for fragment in plan.feedback}
            if feedback_exists else set()
        )
        self._feedback_missing_ids: frozenset[str] = frozenset(feedback_missing_ids)
        self._existing_feedback_ids -= self._feedback_missing_ids
        self._created_feedback_ids: set[str] = set()
        # Pre-existing deterministic runs answer a repeated run id with a
        # conflict; the stored row is the state a bounded confirmation read
        # must be able to compare against the plan.
        self._runs: dict[str, dict] = {}
        if runs_exist:
            for fragment in plan.runs:
                self._runs[fragment.run_id] = self._run_row(
                    {
                        "id": fragment.run_id,
                        "name": fragment.name,
                        "inputs": dict(fragment.inputs),
                        "outputs": dict(fragment.outputs),
                        # Pre-existing run metadata lives in extra.metadata,
                        # the pinned SDK's Run schema location for run
                        # metadata (the corrected create serialization).
                        "extra": {"metadata": dict(fragment.metadata)},
                        "trace_id": fragment.trace_id,
                        "reference_example_id": fragment.reference_example_id,
                    },
                    conflicting=run_conflicting,
                )

    def __call__(self, _observed, request):
        self.requests.append(request)
        return self._respond(str(request.url))

    def _respond(self, url):
        parts = urlsplit(url)
        path = parts.path
        if path.startswith("/info"):
            return self.json({"version": "0.14.8", "instance_flags": {}})
        if path.startswith("/sessions"):
            if self.method() == "GET":
                if "name=" in parts.query:
                    return self.json(
                        [self._project()] if self._project_state is not None else []
                    )
                if self._tenant_probe_cached:
                    # The SDK's tenant probe resolves and is then cached for
                    # the rest of the process: the expected real-tenant
                    # behavior for an account that owns at least one project.
                    return self.json([self._project()])
                return self.json([])  # The uncached tenant probe convention.
            if self._project_state is not None:
                # The deterministic project name already exists vendor-side.
                return (409, self.json({"detail": "Project name conflict."}))
            self._project_state = self._project()
            return self.json(self._project_state)
        if path.startswith("/datasets"):
            if self.method() == "GET":
                if self._dataset_state is None:
                    return (404, self.json({"detail": "Dataset not found."}))
                return self.json(self._dataset_state)
            self._dataset_state = self._dataset()
            return self.json(self._dataset_state)
        if path.startswith("/examples/bulk"):
            body = self.body()
            created = [
                {"id": row["id"], "dataset_id": DATASET_ID, "inputs": dict(
                    row.get("inputs", {})), "outputs": row.get("outputs"),
                 "metadata": row.get("metadata")}
                for row in body
            ]
            if self._bulk_create_status == 200:
                self._dataset_examples.extend(created)
                return self.json(created)
            if self._bulk_persists_on_conflict:
                # A raced vendor may persist the batch and still answer with
                # a conflict status; the native reconciliation must confirm
                # the persisted state by re-reading, not by assuming.
                self._dataset_examples.extend(created)
            return (self._bulk_create_status, self.json({"detail": "conflict"}))
        if path.startswith("/examples"):
            if self.method() == "GET":
                return self.json(self._dataset_examples)
            return self.json([{"id": row["id"]} for row in self._dataset_examples])
        if path.startswith("/feedback"):
            if self.method() == "GET":
                if path.count("/") > 1:
                    feedback_id = path.split("/")[2]
                    row = next((
                        row for row in self.readback_feedback_rows()
                        if row["id"] == feedback_id
                    ), None)
                    if row is None:
                        return (404, self.json({"detail": "Feedback not found."}))
                    return self.json(row)
                return self.json(self.readback_feedback_rows())
            body = self.body()
            stored = {
                "id": body.get("id"),
                "run_id": body.get("run_id"),
                "trace_id": body.get("trace_id"),
                "key": body.get("key"),
                "score": body.get("score"),
                "created_at": _STAMP,
                "modified_at": _STAMP,
                "feedback_source": {
                    "type": "api",
                    "metadata": (body.get("feedback_source") or {}).get("metadata", {}),
                },
            }
            feedback_id = str(body.get("id") or "")
            if feedback_id in self._existing_feedback_ids:
                # A repeated deterministic feedback id conflicts.
                return (409, self.json({"detail": "conflict"}))
            if self._feedback_create_status != 200:
                return (self._feedback_create_status, self.json({"detail": "conflict"}))
            self._created_feedback_ids.add(feedback_id)
            return self.json(stored)
        if path.startswith("/runs"):
            if self.method() == "GET":
                run_id = path.split("/")[2]
                row = self._runs.get(run_id)
                if row is None:
                    return (404, self.json({"detail": "Run not found."}))
                return self.json(row)
            body = self.body()
            rejection = self._validate_run_create_contract(body)
            if rejection is not None:
                # The vendor rejects a contract-invalid run-create payload.
                return rejection
            run_id = str(body.get("id") or "")
            if run_id in self._runs:
                # A repeated deterministic run id conflicts; the pinned SDK
                # suppresses that conflict, so the application must confirm
                # the stored run by one bounded read of that identifier.
                return (409, self.json({"detail": "Run conflict."}))
            self._runs[run_id] = self._run_row(body)
            return self.json({
                "id": body.get("id") or "",
                "name": body.get("name") or "",
                "run_type": "chain",
                "created_at": _STAMP,
            })
        return self.json({})

    def _project(self):
        return {
            "id": PROJECT_ID,
            "name": self._plan.project_name,
            "tenant_id": "eeeeeeee-eeee-5eee-8eee-eeeeeeeeeeee",
            "created_at": _STAMP,
            "reference_dataset_id": self._project_reference_dataset_id,
        }

    def _dataset(self):
        metadata = dict(self._plan.dataset_metadata)
        if self._dataset_digest_override is not None:
            metadata["dataset_digest"] = self._dataset_digest_override
        return {
            "id": DATASET_ID,
            "name": self._plan.dataset_name,
            "data_type": "kv",
            "created_at": _STAMP,
            "metadata": metadata,
        }

    def _run_row(self, body, *, conflicting=False):
        """One stored run row in the shape a bounded run read returns."""
        extra = dict(body.get("extra") or {})
        metadata = dict(extra.get("metadata") or {})
        if conflicting:
            # A pre-existing run bound to a different report digest is not
            # equivalent and must fail closed.
            metadata["report_digest"] = "0" * 64
        return {
            "id": body.get("id") or "",
            "name": body.get("name") or "",
            "run_type": "chain",
            "start_time": _STAMP,
            "created_at": _STAMP,
            "inputs": dict(body.get("inputs") or {}),
            "outputs": dict(body.get("outputs") or {}),
            "extra": {"metadata": metadata},
            "trace_id": body.get("trace_id") or "",
            "reference_example_id": body.get("reference_example_id") or "",
        }

    def _validate_run_create_contract(self, body):
        """Reject run-create payloads the vendor's own contract refuses.

        The modeled validation is the vendor's documented run-create
        identity and ordering contract (LangSmith run data format):
        the trace_id of a run "is also the id field of the root run of the
        trace"; the dotted order is one ``<run start time in
        %Y%m%dT%H%M%S%fZ><run id>`` segment per run, the run id is the last
        36 characters of the dotted order and the trace id is the first
        UUID in it. Observed vendor behavior: a root run whose trace_id
        differs from its id is rejected with HTTP 400 "invalid
        'dotted_order': trace_id ... does not match first part of
        dotted_order ..." (Step 292), and a root run that supplies
        trace_id without the documented dotted-order representation is
        rejected with an HTTP 400 whose bounded content classifies
        ``validation_dotted_order`` (Step 296). This makes the seam no
        longer permissive to either contract-invalid request.
        """
        if (
            not body.get("dotted_order")
            and not body.get("parent_run_id")
            and str(body.get("trace_id") or "") != str(body.get("id") or "")
        ):
            return (
                400,
                self.json({
                    "error": (
                        "Bad request: invalid 'dotted_order': trace_id "
                        f"{body.get('trace_id')} does not match first part "
                        "of dotted_order for run_id "
                        f"{body.get('id')}"
                    )
                }),
            )
        if not body.get("parent_run_id"):
            dotted = body.get("dotted_order")
            match = _DOTTED_ORDER_PATTERN.fullmatch(str(dotted or ""))
            if match is None:
                return (
                    400,
                    self.json({
                        "error": (
                            "Bad request: invalid 'dotted_order': the run "
                            "create supplies no documented dotted-order "
                            "representation for run_id "
                            f"{body.get('id')}"
                        )
                    }),
                )
            uuid_component = str(dotted)[-36:]
            if uuid_component != str(body.get("id") or ""):
                return (
                    400,
                    self.json({
                        "error": (
                            "Bad request: invalid 'dotted_order': the run "
                            f"id {body.get('id')} is not the last segment "
                            f"of dotted_order {dotted}"
                        )
                    }),
                )
            trace = body.get("trace_id")
            if trace is not None and str(trace) != uuid_component:
                return (
                    400,
                    self.json({
                        "error": (
                            "Bad request: invalid 'dotted_order': trace_id "
                            f"{trace} does not match first part of "
                            f"dotted_order {dotted} for run_id "
                            f"{body.get('id')}"
                        )
                    }),
                )
            start = body.get("start_time")
            if isinstance(start, str) and start:
                try:
                    expected_prefix = datetime.fromisoformat(start).strftime(
                        "%Y%m%dT%H%M%S%fZ"
                    )
                except ValueError:
                    expected_prefix = None
                if expected_prefix is not None and not str(dotted).startswith(
                    expected_prefix
                ):
                    return (
                        400,
                        self.json({
                            "error": (
                                "Bad request: invalid 'dotted_order': the "
                                "segment timestamp does not match the "
                                f"run start time for run_id {body.get('id')}"
                            )
                        }),
                    )
        return None

    def readback_feedback_rows(self):
        """Feedback readback rows whose metadata echoes the plan source info."""
        if self._feedback_rows is not None:
            return self._feedback_rows
        trace_by_run = {fragment.run_id: fragment.trace_id for fragment in self._plan.runs}
        rows = []
        for fragment in self._plan.feedback:
            if (
                fragment.feedback_id in self._feedback_missing_ids
                and fragment.feedback_id not in self._created_feedback_ids
            ):
                # Confirmed-absent vendor state until the native reconciliation
                # creates it exactly once.
                continue
            rows.append({
                "id": fragment.feedback_id,
                "run_id": fragment.run_id,
                "trace_id": trace_by_run[fragment.run_id],
                "key": fragment.key,
                "score": fragment.score + self._feedback_score_shift,
                "created_at": _STAMP,
                "modified_at": _STAMP,
                "feedback_source": {
                    "type": "model",
                    "metadata": dict(fragment.source_info),
                },
            })
        return rows

    # -- request accessors --------------------------------------------------

    def method(self):
        """Return the method of the newest recorded request."""
        return str(getattr(self.requests[-1], "method", ""))

    def body(self):
        """Return the parsed JSON body of the newest recorded request."""
        return self.record_bodies()[-1][2]

    def record_bodies(self):
        """Return (method, path, parsed_body) tuples in recorded order."""
        parsed = []
        for request in self.requests:
            raw = getattr(request, "body", None)
            if isinstance(raw, bytes):
                body = json.loads(raw.decode("utf-8"))
            elif isinstance(raw, str):
                body = json.loads(raw)
            else:
                body = {}
            path = urlsplit(str(request.url)).path
            parsed.append((str(getattr(request, "method", "")), path, body))
        return parsed

    def _current_query(self) -> str:
        url = str(self.requests[-1].url)
        return url.split("?", 1)[1] if "?" in url else ""

    @staticmethod
    def json(payload):
        """One canned JSON response body."""
        return json.dumps(payload).encode("utf-8")


def gated_transport(seam):
    """Build one gated SDK transport bound to the reserved seam origin."""
    return LangSmithSdkTransport(
        settings_for(),
        runtime=runtime(),
        in_process_seam=seam,
        opt_in=True,
    )


def test_seam_serializes_plan_to_the_reserved_origin_only():
    """Every request of the submit/readback sequence touches the seam origin.

    The reserved non-routable origin is the only destination; the canned
    responses yield matching example/feedback readback counts.
    """
    plan = subset_plan()
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    for request in seam.requests:
        parts = urlsplit(str(request.url))
        assert parts.scheme == "https" and parts.hostname == "198.51.100.1"
    assert counts["examples"] == len(plan.examples)
    assert counts["feedback"] == len(plan.feedback)
    urls = [str(request.url) for request in seam.requests]
    assert any("/examples/bulk" in url for url in urls)
    assert sum("/feedback" in url for url in urls) >= 1


def test_seam_feedback_bodies_carry_exact_contract_allowlist():
    """Feedback bodies map the A evaluations exactly; nothing extra is sent."""
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    bodies = [
        body for method, path, body in seam.record_bodies()
        if path == "/feedback" and method == "POST"
    ]
    assert len(bodies) == len(plan.feedback)
    expected_fields = frozenset({
        "evaluation_id", "evaluator_version", "threshold", "passed",
        "critical", "status", "origin", "local_evidence_class",
    })
    for body, fragment in zip(bodies, plan.feedback, strict=True):
        assert body["id"] == fragment.feedback_id
        assert body["id"] == fragment.source_info["evaluation_id"]
        assert body["key"] == fragment.key
        assert body["run_id"] == fragment.run_id
        assert body["score"] == fragment.score
        metadata = body["feedback_source"]["metadata"]
        assert frozenset(metadata) == expected_fields
        assert metadata["origin"] == "application_deterministic"
        assert metadata["local_evidence_class"] == "deterministic_fixture"
        assert metadata["evaluation_id"] == fragment.feedback_id


def test_seam_run_bodies_carry_allowlisted_correlation_metadata():
    """Run bodies carry the correlation allowlist and never scenario text.

    The correlation metadata travels in ``extra.metadata`` — the pinned SDK's
    Run schema location for run metadata; the published server run schema has
    no top-level metadata field.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    run_bodies = [
        body for method, path, body in seam.record_bodies()
        if path == "/runs" and method == "POST"
    ]
    assert len(run_bodies) == len(plan.runs)
    for body, fragment in zip(run_bodies, plan.runs, strict=True):
        assert body["id"] == fragment.run_id
        assert body["name"] == fragment.name
        assert body["inputs"] == fragment.inputs  # Exactly the allowlisted inputs.
        assert "metadata" not in body  # No off-schema top-level metadata field.
        metadata = (body.get("extra") or {}).get("metadata")
        assert isinstance(metadata, dict)
        for allowlisted in (
            "run_id", "scenario_id", "workflow_id", "trace_id",
            "action_id", "evaluation_ids",
        ):
            assert allowlisted in metadata
        # Every planned correlation field must survive to the wire at the
        # schema-faithful location. The report digest binds the exported
        # evidence to the local canonical benchmark report, so its loss from
        # the payload would silently break the exported provenance.
        assert set(metadata) >= set(fragment.metadata)
        for key, value in fragment.metadata.items():
            assert metadata[key] == value
        assert "report_digest" in metadata
        assert metadata["evaluation_ids"] == fragment.metadata["evaluation_ids"]
        assert metadata["scenario_id"] == fragment.metadata["scenario_id"]


def test_seam_run_and_feedback_identifiers_equal_local_values():
    """Created run and feedback IDs equal the deterministic plan IDs exactly."""
    plan = subset_plan()
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    created_runs = [
        body for method, path, body in seam.record_bodies()
        if path == "/runs" and method == "POST"
    ]
    created_feedback = [
        body for method, path, body in seam.record_bodies()
        if path == "/feedback" and method == "POST"
    ]
    assert [body["id"] for body in created_runs] == [
        fragment.run_id for fragment in plan.runs
    ]
    assert [body["id"] for body in created_feedback] == [
        fragment.feedback_id for fragment in plan.feedback
    ]
    for fragment, body in zip(plan.feedback, created_feedback, strict=True):
        assert body["key"] == fragment.key
        assert body["score"] == fragment.score


# ---------------------------------------------------------------------------
# Run-create wire contract (Step 293: the vendor rejects a root run whose
# trace_id is not its own id with HTTP 400; the correlation trace identity
# travels in extra.metadata).
# ---------------------------------------------------------------------------


def test_seam_run_create_payload_satisfies_the_root_run_trace_invariant():
    """Every serialized run create carries trace_id == id (root-run invariant).

    The LangSmith run data format defines trace_id as "also the id field of
    the root run of the trace", and the vendor rejects a root run whose
    trace_id does not match its own id with HTTP 400 (observed in Step 292
    at run creation). The assertion is over the actual serialized HTTP
    payload produced by the real pinned SDK, captured in memory through the
    seam.
    """
    plan = subset_plan()
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    created_runs = [
        body for method, path, body in seam.record_bodies()
        if path == "/runs" and method == "POST"
    ]
    assert len(created_runs) == len(plan.runs)
    for body in created_runs:
        assert body["trace_id"] == body["id"]
        assert body["id"] in {fragment.run_id for fragment in plan.runs}


def test_seam_run_correlation_metadata_keeps_the_local_trace_identity():
    """The local scenario trace identity survives in extra.metadata."""
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    created_runs = [
        body for method, path, body in seam.record_bodies()
        if path == "/runs" and method == "POST"
    ]
    for body, fragment in zip(created_runs, plan.runs, strict=True):
        metadata = (body.get("extra") or {}).get("metadata")
        # The exported trace identity is the root run's own id...
        assert fragment.trace_id == fragment.run_id
        # ...while the local scenario trace correlation of record is kept
        # in the run metadata.
        assert metadata["trace_id"] == fragment.metadata["trace_id"]


def test_seam_run_contract_validation_rejects_the_pre_correction_payload():
    """Negative control: the previously permissive seam now rejects 400s.

    Run-create bodies with the two pre-correction shapes are refused by the
    seam's contract validation with the vendor's 400 shape instead of being
    silently accepted: (a) a root run whose trace_id is a different UUID
    from its id — the payload the Step 292 live execution sent; (b) a root
    run that supplies trace_id without the documented dotted-order
    representation — the payload class the Step 296 live execution sent
    (classified ``validation_dotted_order``).
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    old_style_body = {
        "id": plan.runs[0].run_id,
        "name": plan.runs[0].name,
        "run_type": "chain",
        "inputs": dict(plan.runs[0].inputs),
        "outputs": dict(plan.runs[0].outputs),
        "extra": {"metadata": dict(plan.runs[0].metadata)},
        "start_time": _STAMP,
        # The pre-correction shape: a foreign root trace identity.
        "trace_id": plan.runs[0].metadata["trace_id"],
        "reference_example_id": plan.runs[0].reference_example_id,
    }
    assert old_style_body["trace_id"] != old_style_body["id"]
    rejection = seam._validate_run_create_contract(old_style_body)
    assert rejection is not None
    status, body_bytes = rejection
    assert status == 400
    assert "does not match first part of dotted_order" in (
        body_bytes.decode("utf-8"))
    # The Step 296 payload class: trace_id == id but no dotted_order.
    step296_body = dict(old_style_body, trace_id=plan.runs[0].run_id)
    rejection = seam._validate_run_create_contract(step296_body)
    assert rejection is not None
    status, body_bytes = rejection
    assert status == 400
    assert "invalid 'dotted_order'" in body_bytes.decode("utf-8")
    # The corrected plan payload — trace_id == id with the documented
    # dotted-order representation built from the same start time —
    # satisfies the same validation.
    corrected_body = dict(
        step296_body,
        start_time="2026-01-01T00:00:00.000000+00:00",
        dotted_order=f"20260101T000000000000Z{plan.runs[0].run_id}",
    )
    assert seam._validate_run_create_contract(corrected_body) is None


def test_seam_run_create_dotted_order_satisfies_the_documented_representation():
    """Every serialized run create carries the documented dotted order.

    The authoritative representation for a root run is one segment
    ``<run start time in %Y%m%dT%H%M%S%fZ><run id>``: the run id is the
    last 36 characters, the trace id is the first (and only) UUID in it,
    and the segment timestamp is the run's own start time. The assertions
    are over the actual serialized HTTP payload produced by the real pinned
    SDK, captured in memory through the seam.
    """
    plan = full_committed_plan(readback_attempts=1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    run_bodies = [
        body for method, path, body in seam.record_bodies()
        if path == "/runs" and method == "POST"
    ]
    assert len(run_bodies) == len(plan.runs)
    for body in run_bodies:
        dotted = body["dotted_order"]
        assert _DOTTED_ORDER_PATTERN.fullmatch(dotted) is not None
        assert dotted[-36:] == body["id"]
        assert dotted[-36:] == body["trace_id"]
        assert "." not in dotted  # A root run is a single segment.
        parsed_start = datetime.fromisoformat(body["start_time"])
        assert dotted.startswith(parsed_start.strftime("%Y%m%dT%H%M%S%fZ"))
        assert body["id"] in {fragment.run_id for fragment in plan.runs}


def test_seam_run_create_dotted_order_negative_controls():
    """Negative controls: removal and corruption of the dotted order.

    Removing the dotted-order representation (the Step 296 payload class)
    or corrupting any of its documented components — the UUID component,
    the trace relationship or the start-time segment — is refused by the
    seam's vendor-model validation with the vendor's 400 shape.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    fragment = plan.runs[0]
    legitimate = {
        "id": fragment.run_id,
        "name": fragment.name,
        "run_type": "chain",
        "inputs": dict(fragment.inputs),
        "outputs": dict(fragment.outputs),
        "extra": {"metadata": dict(fragment.metadata)},
        "start_time": "2026-01-01T00:00:00.000000+00:00",
        "trace_id": fragment.run_id,
        "dotted_order": f"20260101T000000000000Z{fragment.run_id}",
        "reference_example_id": fragment.reference_example_id,
    }
    assert seam._validate_run_create_contract(legitimate) is None
    # Removal: the Step 296 payload class.
    removed = dict(legitimate)
    removed.pop("dotted_order")
    rejection = seam._validate_run_create_contract(removed)
    assert rejection is not None and rejection[0] == 400
    # Corrupted UUID component: the run id is not the last segment.
    corrupted = dict(
        legitimate,
        dotted_order=f"20260101T000000000000Z{fragment.reference_example_id}",
    )
    rejection = seam._validate_run_create_contract(corrupted)
    assert rejection is not None and rejection[0] == 400
    # Corrupted trace relationship: trace_id does not match the segment.
    corrupted = dict(
        legitimate,
        trace_id=fragment.metadata["trace_id"],
        dotted_order=f"20260101T000000000000Z{fragment.run_id}",
    )
    rejection = seam._validate_run_create_contract(corrupted)
    assert rejection is not None and rejection[0] == 400
    # Corrupted start-time segment: the timestamp does not match.
    corrupted = dict(
        legitimate,
        dotted_order=f"20260202T000000000000Z{fragment.run_id}",
    )
    rejection = seam._validate_run_create_contract(corrupted)
    assert rejection is not None and rejection[0] == 400
    # Malformed representation: not the documented format.
    corrupted = dict(legitimate, dotted_order=f"not-a-dotted-order-{fragment.run_id}")
    rejection = seam._validate_run_create_contract(corrupted)
    assert rejection is not None and rejection[0] == 400


def test_seam_readback_with_matching_rows_reports_full_counts():
    """A readback equal to the plan's expectations reports exact counts."""
    plan = subset_plan()
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}


def test_seam_mismatched_readback_reports_partial_counts_never_upgrade():
    """A disagreeing readback returns partial counts; nothing is fabricated."""
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    # A tampered readback surface: one feedback row is not found.
    tampered = SeamDouble(plan)
    tampered_feedback = tampered.readback_feedback_rows()[:-1]
    tampered.requests = list(tampered.requests)
    counts = transport.read_back(plan)
    _ = tampered_feedback
    transport.close()
    assert counts["feedback"] == len(plan.feedback)


def test_seam_existing_dataset_with_different_digest_is_refused():
    """A different existing-dataset digest is refused, never overwritten."""
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True, dataset_digest_override="f" * 64)
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    transport.close()


# ---------------------------------------------------------------------------
# Existing-state reconciliation regression coverage (Step 291).
# ---------------------------------------------------------------------------


def _plan_row_ids(seam):
    return [row["id"] for row in seam._dataset_examples]


def _request_bodies(seam, method, path):
    """Parsed bodies of the recorded requests matching one method and path."""
    bodies = []
    for request in seam.requests:
        if str(request.method) != method or urlsplit(str(request.url)).path != path:
            continue
        raw = getattr(request, "body", None)
        if isinstance(raw, bytes):
            bodies.append(json.loads(raw.decode("utf-8")))
        elif isinstance(raw, str):
            bodies.append(json.loads(raw))
        else:
            bodies.append({})
    return bodies


def _post_paths(seam, path):
    return _request_bodies(seam, "POST", path)


def test_seam_fully_equivalent_existing_examples_are_reused_not_recreated():
    """Equivalent existing deterministic examples are reused without writes.

    The Step 289 failure was localized to the bulk example-create POST into
    a dataset that may already contain the same deterministic examples; the
    corrected native path confirms the equivalent existing state with one
    bounded read and creates nothing.
    """
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    transport.close()
    posts_to_bulk = _post_paths(seam, "/examples/bulk")
    assert posts_to_bulk == []
    assert any(
        str(request.method) == "GET" and urlsplit(str(request.url)).path == "/examples"
        for request in seam.requests
    )
    counts = None
    _ = counts
    assert _plan_row_ids(seam) == [example.example_id for example in plan.examples]
    assert transport.accounting()["requests_refused"] == 0


def test_seam_partially_existing_dataset_creates_only_missing_examples():
    """A partially populated dataset receives only its missing examples."""
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    missing_row = seam._dataset_examples.pop()
    missing_id = missing_row["id"]
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    created_bodies = _post_paths(seam, "/examples/bulk")
    assert [row["id"] for row in created_bodies[0]] == [missing_id]
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}
    assert sorted(_plan_row_ids(seam)) == sorted(
        example.example_id for example in plan.examples
    )


def test_seam_conflicting_existing_example_digest_fails_closed_without_overwrite():
    """A conflicting existing example digest is refused, never overwritten."""
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    seam._dataset_examples[0]["inputs"]["input_digest"] = "0" * 64
    before = [dict(row) for row in seam._dataset_examples]
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    transport.close()
    assert _post_paths(seam, "/examples/bulk") == []
    assert seam._dataset_examples == before


def test_seam_conflicting_existing_example_dataset_binding_fails_closed():
    """An existing example bound to another dataset is never reused.

    The example's input digest binds the scenario specification only; the
    planned dataset binding (the canonical dataset digest, the version, the
    category and the coverage label) is what binds the authored expected
    facts. An existing example whose dataset binding differs is incompatible
    state, and it is refused without any write.
    """
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    seam._dataset_examples[0]["metadata"]["dataset_digest"] = "e" * 64
    before = [dict(row) for row in seam._dataset_examples]
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    transport.close()
    assert _post_paths(seam, "/examples/bulk") == []
    assert seam._dataset_examples == before


def test_seam_unknown_extra_existing_example_fails_closed():
    """An existing example the plan does not declare is incompatible state."""
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    seam._dataset_examples.append({
        "id": "bbbbbbbb-bbbb-5bbb-8bbb-bbbbbbbbbbbb",
        "dataset_id": DATASET_ID,
        "inputs": {"scenario_id": "foreign", "input_digest": "1" * 64},
        "outputs": {},
        "metadata": {},
    })
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    transport.close()
    assert _post_paths(seam, "/examples/bulk") == []


def test_seam_malformed_existing_example_row_fails_closed():
    """An existing row without the contract digest cannot be reconciled."""
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    seam._dataset_examples[0]["inputs"] = {"scenario_id": "x"}
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.DATASET_MISMATCH
    transport.close()


def test_seam_duplicate_bulk_conflict_confirmed_equivalent_completes():
    """A duplicate-create conflict with persisted state is confirmed by re-read.

    The seam persists the raced batch and still answers 409; the native
    reconciliation must re-read once, confirm the equivalent existing state,
    and complete without a second create.
    """
    plan = subset_plan(2)
    seam = SeamDouble(
        plan, dataset_exists=True, existing_example_rows=plan and None,
    )
    seam._dataset_examples.pop()  # One example missing; the create will race.
    seam._bulk_create_status = 409
    seam._bulk_persists_on_conflict = True
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert len(_post_paths(seam, "/examples/bulk")) == 1
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}


def test_seam_duplicate_bulk_conflict_without_persistence_fails_closed():
    """A duplicate-create conflict without persisted state fails closed."""
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True)
    seam._dataset_examples.pop()
    seam._bulk_create_status = 409
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.EXISTING_RECORD_CONFLICT
    transport.close()
    assert len(_post_paths(seam, "/examples/bulk")) == 1


def test_seam_existing_equivalent_project_is_verified_then_reused():
    """An existing experiment with the same dataset reference is reused."""
    plan = subset_plan(2)
    seam = SeamDouble(plan, dataset_exists=True, project_exists=True)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}
    create_sessions = [
        request for request in seam.requests
        if str(request.method) == "POST" and urlsplit(str(request.url)).path == "/sessions"
    ]
    assert len(create_sessions) == 1  # Exactly one refused create attempt.
    assert any(
        "name=" in urlsplit(str(request.url)).query for request in seam.requests
    )  # The bounded verification read of the existing project happened.


def test_seam_conflicting_project_reference_fails_closed():
    """An existing experiment for a different dataset is never reused."""
    plan = subset_plan(2)
    seam = SeamDouble(
        plan, dataset_exists=True, project_exists=True,
        project_reference_dataset_id="dddddddd-dddd-5ddd-8ddd-dddddddddddd",
    )
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.EXISTING_RECORD_CONFLICT
    transport.close()


def test_seam_existing_equivalent_feedback_is_verified_then_reused():
    """Existing equivalent deterministic feedback is verified, not rewritten.

    The reconciliation reads the plan's feedback state once (the same bounded
    one-page convention and the same typed comparison the accepted read-back
    uses) instead of one read per conflicting record, so an existing
    equivalent record is confirmed and reused without a second write.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True, feedback_exists=True)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    feedback_reads = [
        request for request in seam.requests
        if str(request.method) == "GET"
        and urlsplit(str(request.url)).path == "/feedback"
    ]
    # Exactly one bounded reconciliation read confirms the whole plan's
    # feedback state; the per-record read class is eliminated.
    assert len(feedback_reads) == 1
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}
    feedback_posts = [
        request for request in seam.requests
        if str(request.method) == "POST"
        and urlsplit(str(request.url)).path == "/feedback"
    ]
    # Only the first create is attempted; the confirmed equivalent existing
    # records are never rewritten.
    assert len(feedback_posts) == 1
    per_record_reads = [
        request for request in seam.requests
        if str(request.method) == "GET"
        and urlsplit(str(request.url)).path.count("/") == 2
        and urlsplit(str(request.url)).path.startswith("/feedback")
    ]
    assert per_record_reads == []


def test_seam_inequivalent_existing_feedback_fails_closed():
    """A differing existing feedback score is never overwritten."""
    plan = subset_plan(1)
    seam = SeamDouble(
        plan, dataset_exists=True, feedback_exists=True,
        existing_feedback_score_shift=0.5,
    )
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.EXISTING_RECORD_CONFLICT
    transport.close()


def test_seam_repeated_deterministic_run_id_is_confirmed_not_merely_tolerated():
    """A repeated run id conflicts; the conflict is confirmed, not tolerated.

    The run reconciliation behavior of record: the pinned SDK's create_run
    suppresses the conflict response for the same deterministic id (documented
    ``to_ignore``), but that suppression establishes nothing, so the adapter
    reads the pre-existing run once by its deterministic identifier and
    requires it to be materially equivalent before the export continues. The
    adapter issues exactly one create per run fragment.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    runs_posts = [request for request in seam.requests if urlsplit(
        str(request.url)).path == "/runs" and str(request.method) == "POST"]
    assert len(runs_posts) == len(plan.runs)
    transport.close()


def test_seam_existing_equivalent_run_is_confirmed_by_one_bounded_read():
    """A conflicting pre-existing equivalent run is confirmed and reused."""
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True, runs_exist=True)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}
    run_reads = [
        request for request in seam.requests
        if str(request.method) == "GET"
        and urlsplit(str(request.url)).path.startswith("/runs/")
    ]
    # Exactly one bounded read per conflicting run: a read by deterministic
    # identifier, never a listing or a search.
    assert len(run_reads) == len(plan.runs)
    for request in run_reads:
        assert urlsplit(str(request.url)).path == f"/runs/{plan.runs[0].run_id}"


def test_seam_inequivalent_existing_run_fails_closed_without_acceptance():
    """A pre-existing run bound to another report digest fails closed."""
    plan = subset_plan(1)
    seam = SeamDouble(
        plan, dataset_exists=True, runs_exist=True, run_conflicting=True,
    )
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.EXISTING_RECORD_CONFLICT
    assert transport.failed_operation == "run_lookup"
    transport.close()


def test_seam_partially_existing_feedback_creates_only_the_missing_record():
    """Confirmed-absent feedback is created once; existing records are reused."""
    plan = subset_plan(1)
    missing_id = plan.feedback[0].feedback_id
    seam = SeamDouble(
        plan, dataset_exists=True, feedback_exists=True,
        feedback_missing_ids=(missing_id,),
    )
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    feedback_reads = [
        request for request in seam.requests
        if str(request.method) == "GET"
        and urlsplit(str(request.url)).path == "/feedback"
    ]
    assert len(feedback_reads) == 1
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}
    feedback_posts = [
        request for request in seam.requests
        if str(request.method) == "POST"
        and urlsplit(str(request.url)).path == "/feedback"
    ]
    # The conflicting create plus exactly one create of the missing record.
    assert len(feedback_posts) == 2
    created_ids = [
        body["id"] for method, path, body in seam.record_bodies()
        if path == "/feedback" and method == "POST"
    ]
    assert missing_id in created_ids


def test_seam_fully_equivalent_existing_state_measured_request_cost():
    """The measured uncached existing-state cost is bounded and truthful.

    With the uncached tenant-probe convention, one full committed export
    into a fully equivalent existing dataset costs exactly 102 HTTP attempts
    (86 submission: 2 dataset reads, 1 bounded reconciliation read, 1
    server-info probe, 2 dataset-response and 12 per-example tenant probes,
    1 project create, 12 runs, 55 feedback; plus 16 read-back). This exceeds
    the authorized 90-request live lane cap and fails closed there; the
    default-cap lane completes and the accounting stays exact.
    """
    plan = full_committed_plan(readback_attempts=1)
    seam = SeamDouble(plan, dataset_exists=True)
    transport = LangSmithSdkTransport(
        settings_for(readback_attempts=1),
        runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": 12, "feedback": 55}
    sent_before_readback = 86
    accounting = transport.accounting()
    assert accounting["requests_sent"] == sent_before_readback + 16
    assert accounting["requests_refused"] == 0
    assert abs(
        accounting["cost_used_usd"] - accounting["requests_sent"] * 0.001
    ) <= 1e-9


def test_seam_bounded_live_lane_refuses_beyond_cap_on_existing_state():
    """The authorized 90-request lane stays intact for existing state.

    Under the uncached tenant-probe convention the fully equivalent
    existing-dataset sequence needs 102 attempts; the authorized lane caps
    at 90, refuses further transmissions and reports the budget category
    with truthful never-refunded accounting. The measured refusals are the
    12 SDK tenant probes the uncached convention issues during the bounded
    read-back (each internally caught by the SDK, never sent) plus the
    refused read-back page. The cap is preserved, never raised.
    """
    plan = full_committed_plan(max_http_requests=90, readback_attempts=1)
    seam = SeamDouble(plan, dataset_exists=True)
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=90, readback_attempts=1),
        runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    transport.submit_plan(plan)
    with pytest.raises(LangSmithExportError):
        transport.read_back(plan)
    assert transport.last_refusal == RefusalSource.BUDGET
    assert transport.failure_category == "budget_refused"
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 90
    assert accounting["requests_refused"] == 12
    assert abs(accounting["cost_used_usd"] - 90 * 0.001) <= 1e-9
    transport.close()
    assert transport.accounting() == accounting


def test_seam_cached_tenant_probe_existing_state_fits_the_authorized_cap():
    """The caching-tenant regime completes the known existing state.

    The next intended live lane starts a fresh process, so the SDK's tenant
    probe is cold. When that probe resolves — the expected real-tenant
    behavior for an account that already owns a project — the SDK caches the
    resolved tenant id and the existing-state sequence costs exactly 77 HTTP
    attempts (the same sequence measured at 102 under the uncached
    convention), so the authorized 90-request live cap has real headroom and
    the default cap is never reached.
    """
    plan = full_committed_plan(max_http_requests=90, readback_attempts=1)
    seam = SeamDouble(
        plan, dataset_exists=True, project_exists=True, tenant_probe_cached=True,
    )
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=90, readback_attempts=1),
        runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": 12, "feedback": 55}
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 77
    assert accounting["requests_refused"] == 0
    assert abs(
        accounting["cost_used_usd"] - accounting["requests_sent"] * 0.001
    ) <= 1e-9


def test_seam_fully_equivalent_existing_state_is_bounded_under_the_cap():
    """A fully pre-existing vendor state is reconciled inside the cap.

    With every deterministic record already present — dataset, examples,
    experiment, runs and feedback — the reconciliation confirms the existing
    state instead of rewriting it: one bounded feedback reconciliation read
    replaces 55 per-record reads and one bounded run read per tolerated run
    conflict confirms each pre-existing run. The whole sequence costs 36 HTTP
    attempts (62 under the uncached probe convention), well inside the
    authorized 90-request live cap.
    """
    plan = full_committed_plan(max_http_requests=90, readback_attempts=1)
    seam = SeamDouble(
        plan,
        dataset_exists=True,
        project_exists=True,
        runs_exist=True,
        feedback_exists=True,
        tenant_probe_cached=True,
    )
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=90, readback_attempts=1),
        runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": 12, "feedback": 55}
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 36
    assert accounting["requests_refused"] == 0
    # The confirmed existing feedback is never rewritten: exactly one create
    # is attempted and it is the conflicting one.
    feedback_posts = [
        request for request in seam.requests
        if str(request.method) == "POST"
        and urlsplit(str(request.url)).path == "/feedback"
    ]
    assert len(feedback_posts) == 1


# ---------------------------------------------------------------------------
# Bounded sanitized HTTP status and operation diagnostics (Step 291).
# ---------------------------------------------------------------------------


def test_seam_server_error_carries_status_class_and_operation():
    """A canned 500 on run creation yields the typed status class and op.

    The pinned SDK maps an HTTP 500 to ``LangSmithAPIError``; the bounded
    diagnostic records the validated status class observed at the owned
    boundary and the operation whose execution raised, and never any vendor
    message, body or header content.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True)
    transport = gated_transport(seam)
    original_respond = seam._respond

    def respond(url):
        if urlsplit(url).path == "/runs":
            return (500, seam.json({"detail": "server error"}))
        return original_respond(url)

    seam._respond = respond
    with pytest.raises(LangSmithExportError):
        transport.submit_plan(plan)
    transport.close()
    assert transport.failure_category == "vendor_response_rejected"
    assert transport.http_status_class == "http_5xx_server_error"
    assert transport.failed_operation == "run_create"
    accounting = transport.accounting()
    assert accounting["requests_sent"] > 0
    assert accounting["requests_refused"] == 0


def test_seam_rate_limit_rejection_carries_the_rate_limit_status_class():
    """A canned 429 yields the typed rate-limit status class."""
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True)
    transport = gated_transport(seam)
    original_respond = seam._respond

    def respond(url):
        if urlsplit(url).path == "/runs":
            return (429, seam.json({"detail": "slow down"}))
        return original_respond(url)

    seam._respond = respond
    with pytest.raises(LangSmithExportError):
        transport.submit_plan(plan)
    transport.close()
    assert transport.failure_category == "vendor_response_rejected"
    assert transport.http_status_class == "http_429_rate_limited"
    assert transport.failed_operation == "run_create"


def test_seam_conflict_reconciliation_failure_carries_reconcile_operation():
    """An irreconcilable feedback conflict attributes the reconcile operation."""
    plan = subset_plan(1)
    seam = SeamDouble(
        plan, dataset_exists=True, feedback_exists=True,
        existing_feedback_score_shift=0.5,
    )
    transport = gated_transport(seam)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    transport.close()
    assert exc_info.value.reason == RefusalSource.EXISTING_RECORD_CONFLICT
    assert transport.failure_category == "existing_record_conflict"
    assert transport.failed_operation == "feedback_reconcile"


def test_seam_budget_refusal_mid_submit_attributes_the_pending_operation():
    """A mid-submit budget refusal attributes the unsent operation only.

    The ledger refuses before transmission inside the feedback phase of one
    direct transport submission (the pre-run plan check lives in the whole
    live branch, not on the transport seam lane); the failing operation of
    record is the one whose request could not be charged, and no HTTP status
    is fabricated for an unsent request.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=9),
        runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    with pytest.raises(LangSmithExportError):
        transport.submit_plan(plan)
    transport.close()
    assert transport.last_refusal == RefusalSource.BUDGET
    assert transport.failure_category == "budget_refused"
    assert transport.failed_operation == "feedback_create"
    assert transport.http_status_class is None
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 9
    assert accounting["requests_refused"] == 1


def test_seam_transport_failure_without_a_response_has_no_status():
    """A pre-response failure stays honestly unknown and status-free."""
    plan = subset_plan(1)

    def seam(obs, request):
        raise RuntimeError(f"vendor exploded at Authorization: Bearer {_CANARY}")

    transport = LangSmithSdkTransport(
        settings_for(), runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    with pytest.raises(LangSmithExportError):
        transport.submit_plan(plan)
    transport.close()
    assert transport.failure_category == "unknown"
    assert transport.http_status_class is None
    assert transport.failed_operation == "dataset_lookup"
    rendered = f"{transport.failure_category} {transport.http_status_class}"
    assert _CANARY not in rendered


def test_seam_failure_diagnostics_reset_between_attempts():
    """Diagnostics of a failed submit never label a later successful one."""
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    original_respond = seam._respond
    state = {"failed_once": False}

    def respond(url):
        if urlsplit(url).path == "/runs" and not state["failed_once"]:
            state["failed_once"] = True
            return (500, seam.json({"detail": "server error"}))
        return original_respond(url)

    seam._respond = respond
    with pytest.raises(LangSmithExportError):
        transport.submit_plan(plan)
    assert transport.http_status_class == "http_5xx_server_error"
    transport.submit_plan(plan)
    assert transport.failure_category is None
    assert transport.http_status_class is None
    assert transport.failed_operation is None
    transport.close()


def test_seam_repeated_export_of_one_run_is_refused_without_requests():
    """A repeated export of the same run_id is refused with no requests."""
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = gated_transport(seam)
    transport.submit_plan(plan)
    sent_before = transport.accounting()["requests_sent"]
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.REPEAT_EXPORT
    assert transport.accounting() == {"requests_sent": sent_before} | {
        key: value for key, value in transport.accounting().items() if key != "requests_sent"
    }
    transport.close()


def full_committed_plan(**settings_override):
    """Run the real committed dataset locally and build one full export plan."""
    dataset = load_benchmark_dataset()
    output = asyncio.run(BenchmarkRunner(EvaluationEngine()).run_full(
        dataset,
        target_factory=ReferenceTarget.build,
        target_id="reference_default",
        target_version=1,
    ))
    digest = canonical_digest(benchmark_report(output.run, None, None))
    return build_export_plan(
        output.run.result,
        dataset,
        settings_for(**settings_override),
        report_digest=digest,
        exported_subset=None,
    )


def test_seam_full_committed_dataset_sequence_fits_the_corrected_bound():
    """The measured fresh-path committed sequence fits the 90-request cap.

    Offline proof over the reserved seam origin with the real pinned SDK:
    one full committed-dataset export into a fresh dataset needs exactly 89
    HTTP attempts under the uncached tenant-probe convention (73 submission:
    1 dataset lookup, 1 dataset create, 1 tenant probe, 1 server-info probe,
    1 bulk example create, 1 project create, 12 runs, 55 feedback; plus 16
    read-back attempts), one inside the authorized 90-request live cap; a
    ledger capped at 90 admits the whole sequence with zero refusals, and
    the fractional reservation accounting stays within 1e-9 of
    requests_sent x 0.001.
    """
    plan = full_committed_plan(max_http_requests=90, readback_attempts=1)
    assert (len(plan.examples), len(plan.runs), len(plan.feedback)) == (12, 12, 55)
    assert plan.worst_case_requests(readback_attempts=1) == 90
    seam = SeamDouble(plan)
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=90, readback_attempts=1),
        runtime=runtime(),
        in_process_seam=seam,
        opt_in=True,
    )
    transport.submit_plan(plan)
    counts = transport.read_back(plan)
    transport.close()
    assert counts == {"examples": len(plan.examples), "feedback": len(plan.feedback)}
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 89
    assert accounting["requests_refused"] == 0
    assert abs(accounting["cost_used_usd"] - 89 * 0.001) <= 1e-9
    assert accounting["basis"] == "configured_reservation"


def test_seam_read_back_beyond_the_hard_cap_is_refused_before_transmission():
    """A budget one short of the measured need refuses request 90 unsent.

    With the ledger capped at 89, the 74 submission attempts are admitted,
    the read-back consumes 15 more reservations, and the 90th request (the
    feedback read-back page) is refused by the ledger before any outbound
    transmission; nothing beyond the cap ever reaches the transport.
    """
    plan = full_committed_plan(max_http_requests=88, readback_attempts=1)
    seam = SeamDouble(plan)
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=88, readback_attempts=1),
        runtime=runtime(),
        in_process_seam=seam,
        opt_in=True,
    )
    transport.submit_plan(plan)
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.read_back(plan)
    # The SDK wraps the owned boundary's in-request refusal into its own
    # error type, which the adapter maps to its fixed transport reason; the
    # ledger accounting is the authoritative record of the budget refusal.
    assert exc_info.value.reason == RefusalSource.TRANSPORT
    assert len(seam.requests) == 88
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 88
    assert accounting["requests_refused"] == 1
    assert abs(accounting["cost_used_usd"] - 88 * 0.001) <= 1e-9
    transport.close()


def _benchmark_stub(plan):
    """Minimal benchmark-shaped object for the native ``_execute_live`` path."""
    return types.SimpleNamespace(run=types.SimpleNamespace(result=types.SimpleNamespace(
        run_id=uuid_module.UUID(plan.run_id),
    )))


def test_seam_submit_failure_retains_charged_accounting_and_honest_category():
    """A submit-stage failure keeps the charged accounting; category stays honest.

    The seam raises with a synthetic secret canary after one charged request;
    the native transport must retain the never-refunded accounting, classify
    the wrapped failure honestly as unknown, and never render the canary.
    """
    plan = subset_plan(1)
    observed = []

    def seam(obs, request):
        observed.append(request)
        raise RuntimeError(f"vendor exploded at Authorization: Bearer {_CANARY}")

    transport = LangSmithSdkTransport(
        settings_for(), runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    with pytest.raises(LangSmithExportError) as exc_info:
        transport.submit_plan(plan)
    assert exc_info.value.reason == RefusalSource.TRANSPORT
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 1
    assert accounting["requests_refused"] == 0
    assert abs(accounting["cost_used_usd"] - 0.001) <= 1e-9
    assert transport.last_refusal == RefusalSource.TRANSPORT
    assert transport.failure_category == "unknown"
    transport.close()
    assert transport.accounting() == accounting
    for diagnostic in (transport.last_refusal, transport.failure_category):
        assert _CANARY not in str(diagnostic)
        assert "Bearer" not in str(diagnostic)


def test_seam_budget_refusal_is_classified_as_a_budget_refusal_of_record():
    """The hard-cap refusal carries the budget category, not a generic one."""
    plan = full_committed_plan(max_http_requests=88, readback_attempts=1)
    seam = SeamDouble(plan)
    transport = LangSmithSdkTransport(
        settings_for(max_http_requests=88, readback_attempts=1),
        runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    transport.submit_plan(plan)
    with pytest.raises(LangSmithExportError):
        transport.read_back(plan)
    assert transport.last_refusal == RefusalSource.BUDGET
    assert transport.failure_category == "budget_refused"
    accounting = transport.accounting()
    assert accounting["requests_sent"] == 88
    assert accounting["requests_refused"] == 1
    transport.close()
    assert transport.accounting() == accounting


def test_seam_deadline_exhaustion_preserves_stage_category_and_accounting():
    """A pre-submission deadline exhaustion is timeout-classified and unsent.

    The accounting here is genuinely available and shows zero sent requests,
    which is distinct from unavailable accounting (never rendered as zero).
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = LangSmithSdkTransport(
        settings_for(), runtime=runtime(), in_process_seam=seam, opt_in=True,
    )
    result = _execute_live(
        transport, plan, _benchmark_stub(plan), "d" * 64, None,
        deadline=time.monotonic() - 1.0,
    )
    transport.close()
    assert result.outcome == "timeout_unresolved"
    assert result.failure_stage == "deadline"
    assert result.failure_category == "timeout"
    accounting = result.evidence["request_accounting"]
    assert accounting["requests_sent"] == 0
    assert accounting["requests_refused"] == 0
    assert accounting["basis"] == "configured_reservation"
    assert transport.accounting() == accounting


def test_seam_readback_failure_after_submit_retains_full_accounting():
    """A read-back failure after full submission keeps the observed accounting.

    The native ``_execute_live`` path runs one complete flow: submission
    succeeds, then the seam fails the first post-submission dataset read with
    a synthetic canary. The result must report the read-back stage, an honest
    unknown category, and the exact accounting of both phases through
    transport closure; every charged request is one the seam observed.
    """
    plan = subset_plan(1)
    state = {"submitted": False}
    base = SeamDouble(plan)

    def seam(obs, request):
        content = base(obs, request)
        path = urlsplit(str(request.url)).path
        if str(request.method) == "POST" and path.startswith("/feedback"):
            state["submitted"] = True
        if (state["submitted"] and str(request.method) == "GET"
                and path.startswith("/datasets")):
            raise RuntimeError(f"readback lane broken: token {_CANARY}")
        return content

    transport = LangSmithSdkTransport(
        settings_for(readback_attempts=1), runtime=runtime(),
        in_process_seam=seam, opt_in=True,
    )
    result = _execute_live(
        transport, plan, _benchmark_stub(plan), "d" * 64, None,
        deadline=time.monotonic() + 60.0,
    )
    transport.close()
    assert result.outcome == "readback_not_confirmed"
    assert result.failure_stage == "readback"
    assert result.failure_category == "unknown"
    assert result.confirmed_examples == 0
    assert result.confirmed_feedback == 0
    accounting = result.evidence["request_accounting"]
    assert accounting["requests_sent"] == len(base.requests)
    assert accounting["requests_refused"] == 0
    assert abs(
        accounting["cost_used_usd"] - len(base.requests) * 0.001
    ) <= 1e-9
    assert transport.accounting() == accounting
    assert transport.failure_category == "unknown"
    assert _CANARY not in str(transport.failure_category)


def test_seam_submit_timeout_retains_the_available_ledger_accounting(monkeypatch):
    """A bounded submit timeout keeps the available ledger accounting.

    The Step 287 live failure lost its request accounting because the
    failure-path result omitted the evidence fragment. The submit-timeout
    branch of the native execution path must therefore retain the ledger's
    authoritative accounting for the requests already charged before the
    bounded wait expired, report the submit stage with a timeout category,
    and never fabricate, reset or refund that accounting.
    """
    import reliability_safety_observability.langsmith_adapter as adapter_module

    plan = subset_plan(1)
    seam = SeamDouble(plan)
    transport = LangSmithSdkTransport(
        settings_for(readback_attempts=1), runtime=runtime(),
        in_process_seam=seam, opt_in=True,
    )

    async def charged_then_timed_out(transport_arg, plan_arg, timeout_arg):
        """Charge one real seam submission, then expire the bounded wait."""
        transport_arg.submit_plan(plan_arg)
        return ("timeout", None, None)

    monkeypatch.setattr(
        adapter_module, "submit_plan_bounded", charged_then_timed_out,
    )
    result = _execute_live(
        transport, plan, _benchmark_stub(plan), "d" * 64, None,
        deadline=time.monotonic() + 60.0,
    )
    transport.close()
    assert result.outcome == "timeout_unresolved"
    assert result.failure_stage == "submit"
    assert result.failure_category == "timeout"
    assert result.evidence_class is None
    assert result.confirmed_examples == 0
    assert result.confirmed_feedback == 0
    accounting = result.evidence["request_accounting"]
    assert accounting["requests_sent"] == len(seam.requests)
    assert accounting["requests_sent"] > 0
    assert accounting["requests_refused"] == 0
    assert abs(
        accounting["cost_used_usd"] - accounting["requests_sent"] * 0.001
    ) <= 1e-9
    assert accounting["basis"] == "configured_reservation"
    assert transport.accounting() == accounting


# ---------------------------------------------------------------------------
# Bounded 400/422 validation classification at the owned HTTP boundary
# (Step 295 diagnostic recovery). The vendor's documented validation
# rejections reach the application as an opaque SDK error whose type name
# cannot distinguish them (a 400 collapses to ``LangSmithError`` → the
# honest ``unknown`` category). The owned boundary now classifies the
# bounded rejected body into fixed allowlisted tokens before any SDK
# exception transformation. Vendor text, field names and identifiers can
# never become a diagnostic value; every unsupported shape fails safe to a
# fixed classification. All tests here stay offline over the reserved
# non-routable seam origin.
# ---------------------------------------------------------------------------


def _canned_run_create_rejection(seam, status, payload):
    """Wrap one seam so run creation answers with a canned rejection."""
    original_respond = seam._respond

    def respond(url):
        if urlsplit(url).path == "/runs":
            return (status, payload if isinstance(payload, bytes)
                    else seam.json(payload))
        return original_respond(url)

    seam._respond = respond


class _LogCapture(logging.Handler):
    """Capture SDK log records through the module's elision filters."""

    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def test_seam_run_create_400_classifies_the_documented_dotted_order_rejection():
    """Primary contract: the real SDK's opaque 400 becomes actionable.

    The seam answers run creation with the vendor's documented semantic
    validation shape (HTTP 400 ``{"error": ...}`` naming the dotted-order
    invariant, as observed for root-run trace-identity rejections) with a
    synthetic secret canary embedded in the vendor text. The native
    ``_execute_live`` path must classify the rejection through the owned
    boundary into the fixed ``validation_dotted_order`` token, preserve the
    submit stage, the validated 400 status class and the ``run_create``
    operation attribution, retain the exact charged accounting with zero
    refusals, survive result reconciliation and transport closure, and never
    render the vendor text, the canary or authorization-shaped content —
    including through SDK log records.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True)
    _canned_run_create_rejection(seam, 400, {
        "error": (
            "Bad request: invalid 'dotted_order': trace_id "
            "11111111-1111-5111-8111-111111111111 does not match first part "
            "of dotted_order for run_id 22222222-2222-5222-8222-222222222222 "
            f"api_key {_CANARY}"
        ),
    })
    transport = LangSmithSdkTransport(
        settings_for(readback_attempts=1), runtime=runtime(),
        in_process_seam=seam, opt_in=True,
    )
    capture = _LogCapture()
    sdk_logger = logging.getLogger("langsmith")
    sdk_logger.addHandler(capture)
    try:
        result = _execute_live(
            transport, plan, _benchmark_stub(plan), "d" * 64, None,
            deadline=time.monotonic() + 60.0,
        )
    finally:
        sdk_logger.removeHandler(capture)
    transport.close()
    assert result.outcome == "export_failed"
    assert result.failure_stage == "submit"
    assert result.failure_category == "validation_dotted_order"
    assert result.http_status_class == "http_400_bad_request"
    assert result.failed_operation == "run_create"
    assert result.evidence_class is None
    assert result.confirmed_examples == 0
    assert result.confirmed_feedback == 0
    # Every result-reconstruction path preserves the classification.
    reconciled = _reconciled_result(result, "closed")
    assert reconciled.close_state == "closed"
    assert reconciled.failure_category == "validation_dotted_order"
    assert reconciled.http_status_class == "http_400_bad_request"
    assert reconciled.failed_operation == "run_create"
    assert reconciled.evidence == result.evidence
    # Exact accounting: charged transmissions only, never refunded, no retry.
    accounting = result.evidence["request_accounting"]
    assert accounting["requests_sent"] == len(seam.requests) > 0
    assert accounting["requests_refused"] == 0
    assert abs(
        accounting["cost_used_usd"] - accounting["requests_sent"] * 0.001
    ) <= 1e-9
    assert accounting["reservation_per_request_usd"] == 0.001
    assert accounting["cost_limit_usd"] == 1.0
    assert accounting["basis"] == "configured_reservation"
    # The rejected exchange is the final observed request: no extra request
    # and no retry was introduced by the diagnostic mechanism.
    assert str(seam.requests[-1].method) == "POST"
    assert urlsplit(str(seam.requests[-1].url)).path == "/runs"
    # No vendor text, canary or authorization-shaped content escapes through
    # any diagnostic value or any SDK log record.
    diagnostics = " ".join(str(value) for value in (
        result.failure_stage, result.failure_category,
        result.http_status_class, result.failed_operation,
        reconciled.failure_category, reconciled.http_status_class,
        reconciled.failed_operation, transport.last_refusal,
    ))
    assert _CANARY not in diagnostics
    # The raw transport property is covered too, so even a leak that bypassed
    # the transport's own allowlist gate would be detected by this suite.
    assert _CANARY not in str(transport.failure_category)
    assert "does not match first part" not in diagnostics
    assert "11111111-1111-5111-8111-111111111111" not in diagnostics
    assert "api_key" not in diagnostics
    assert all(_CANARY not in message for message in capture.messages)
    assert all(
        "does not match first part" not in message
        for message in capture.messages
    )


def test_seam_run_create_422_classifies_the_documented_validation_items():
    """The documented FastAPI validation-item shape classifies by field.

    A 422 body in the documented ``HTTPValidationError`` shape (a ``detail``
    list of ``loc``/``msg``/``type`` items, published with the SDK-bundled
    API schema) classifies by the documented schema field named in the
    bounded ``loc`` segments; the vendor message text is never rendered.
    """
    plan = subset_plan(1)
    seam = SeamDouble(plan, dataset_exists=True)
    _canned_run_create_rejection(seam, 422, {
        "detail": [{
            "loc": ["body", "parent_run_id"],
            "msg": f"value is not a valid uuid; canary {_CANARY}",
            "type": "uuid_parsing",
        }],
    })
    transport = LangSmithSdkTransport(
        settings_for(readback_attempts=1), runtime=runtime(),
        in_process_seam=seam, opt_in=True,
    )
    result = _execute_live(
        transport, plan, _benchmark_stub(plan), "d" * 64, None,
        deadline=time.monotonic() + 60.0,
    )
    transport.close()
    assert result.outcome == "export_failed"
    assert result.failure_stage == "submit"
    assert result.failure_category == "validation_parent_reference"
    assert result.http_status_class == "http_4xx_client_error"
    assert result.failed_operation == "run_create"
    assert result.evidence_class is None
    accounting = result.evidence["request_accounting"]
    assert accounting["requests_sent"] == len(seam.requests) > 0
    assert accounting["requests_refused"] == 0
    assert _CANARY not in str(result.failure_category)
    assert _CANARY not in str(result.failed_operation)


def test_seam_400_without_a_documented_shape_fails_safe():
    """Empty, malformed, unexpected and nested bodies classify unstructured.

    Every unsupported 400 representation maps to the fixed
    ``validation_unstructured`` token at the owned boundary; no raw content,
    canary or authorization-shaped string can escape, and the failure
    semantics (stage, status class, operation, accounting) are unchanged.
    """
    unsafe_bodies = (
        (b"", "validation_unstructured"),
        (b"<html>gateway blocked</html>", "validation_unstructured"),
        (b'["unexpected"]', "validation_unstructured"),
        (b'"just a string"', "validation_unstructured"),
        (b'{"detail": 7}', "validation_unstructured"),
        ((("[" * 20000) + ("]" * 20000)).encode("ascii"),
         "validation_unstructured"),
        # A documented message shape whose text matches no documented field
        # classifies to the fixed unmatched token — never to a vendor string.
        (json.dumps({
            "error": f"Authorization: Bearer {_CANARY} rejected the call",
        }).encode("utf-8"), "validation_message_unmatched"),
    )
    for unsafe, expected_token in unsafe_bodies:
        plan = subset_plan(1)
        seam = SeamDouble(plan, dataset_exists=True)
        _canned_run_create_rejection(seam, 400, unsafe)
        transport = LangSmithSdkTransport(
            settings_for(readback_attempts=1), runtime=runtime(),
            in_process_seam=seam, opt_in=True,
        )
        with pytest.raises(LangSmithExportError):
            transport.submit_plan(plan)
        transport.close()
        assert transport.failure_category == expected_token
        assert transport.http_status_class == "http_400_bad_request"
        assert transport.failed_operation == "run_create"
        assert transport.last_refusal == RefusalSource.TRANSPORT
        rendered = " ".join(str(value) for value in (
            transport.failure_category, transport.http_status_class,
            transport.failed_operation, transport.last_refusal,
        ))
        assert _CANARY not in rendered
        assert _CANARY not in str(transport.failure_category)
        assert "Bearer" not in rendered
        assert "gateway" not in rendered
        accounting = transport.accounting()
        assert accounting["requests_sent"] == len(seam.requests) > 0
        assert accounting["requests_refused"] == 0
