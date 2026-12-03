"""Historical vendor evidence, anonymous-execution boundary and deployment tests.

Every test here is offline.  An autouse guard refuses non-loopback sockets
and non-local name resolution, so an accidental vendor request fails the
test instead of reaching a network.
"""

import copy
import json
import os
import socket
import subprocess
import sys
import tomllib
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from reliability_safety_observability import historical_evidence as he
from reliability_safety_observability.config import RuntimeSettings
from reliability_safety_observability.console_presenter import ConsoleBoundary, LiveGrant
from reliability_safety_observability.domain import EvidenceClass

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "streamlit_app.py"
ASSET = (
    ROOT / "src" / "reliability_safety_observability" / "evidence_data" / he.ASSET_NAME
)
LIVE_ENV = {
    "MODULE7_MODE": "live",
    "MODULE7_LIVE_INTEGRATIONS_ENABLED": "true",
    "MODULE7_PROVIDER_API_KEY": "operator-credential-canary",
    "MODULE7_LANGFUSE_ENABLED": "true",
    "MODULE7_LANGFUSE_PUBLIC_KEY": "operator-public-canary",
    "MODULE7_LANGFUSE_SECRET_KEY": "operator-secret-canary",
    "MODULE7_LANGFUSE_HOST": "https://langfuse.invalid",
    "OPENAI_API_KEY": "operator-openai-canary",
}
SENSITIVE_PUBLIC_FRAGMENTS = (
    "1c83cc2121b24f2e992fa1a30c21e90d",  # historical Langfuse trace identifier
    "f35c18f4-25b4-57eb-a653-d6f8f92d7829",  # historical LangSmith run identifier
    "e65a91f14d8b239101ae568063d11f525c0c826ee46e705db292dc5179ca3f98",
    "TECHADEMY",
    "EVIDENCE",
    "ONEDRIVE",
    "/mnt/",
    ":\\",
    ".txt",
    ".md",
    "credential_retrieval",
    "WCM",
    "canary",
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Refuse non-loopback connections and non-local resolution."""
    attempts: list[object] = []
    original_connect = socket.socket.connect
    original_resolve = socket.getaddrinfo

    def connect(sock: socket.socket, address: object) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host not in {"127.0.0.1", "::1", "localhost"}:
            attempts.append(address)
            raise AssertionError(f"external network access is blocked: {host}")
        return original_connect(sock, address)

    def resolve(host: object, *args: object, **kwargs: object) -> object:
        if host not in {"127.0.0.1", "::1", "localhost", None}:
            attempts.append(host)
            raise AssertionError(f"name resolution is blocked: {host}")
        return original_resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    return attempts


def _payload() -> dict[str, object]:
    return json.loads(ASSET.read_text(encoding="utf-8"))


def _reject(payload: object) -> None:
    with pytest.raises(he.HistoricalEvidenceError):
        he.parse_historical_evidence(payload, expected_digest=None)


def _record(payload: dict[str, object], vendor: str) -> dict[str, object]:
    return next(item for item in payload["records"] if item["vendor"] == vendor)


# --- accepted historical evidence --------------------------------------------------


def test_accepted_evidence_loads_without_credentials_or_network(
    monkeypatch: pytest.MonkeyPatch, _offline: list[object]
) -> None:
    """The bundled asset validates offline with no credential in the environment."""
    for name in list(os.environ):
        if name.startswith(("MODULE7_", "LANGSMITH", "LANGFUSE", "HELICONE", "OPENAI")):
            monkeypatch.delenv(name, raising=False)
    evidence = he.load_historical_vendor_evidence()
    assert evidence.digest == he.ACCEPTED_ASSET_DIGEST
    assert tuple(record.vendor for record in evidence.records) == he.VENDOR_ORDER
    assert _offline == []


def test_langfuse_record_is_direct_live_vendor_acceptance() -> None:
    """Step 294 Langfuse acceptance is directly recorded, confirmed and closed."""
    langfuse = he.load_historical_vendor_evidence().records[0]
    assert langfuse.status is he.HistoricalStatus.ACCEPTED
    assert langfuse.evidence_class is EvidenceClass.LIVE_VENDOR
    assert langfuse.classification_basis is he.ClassificationBasis.DIRECTLY_RECORDED
    assert (langfuse.execution_step, langfuse.acceptance_step) == ("294", "294")
    assert langfuse.runner_verdict == "confirmed" and langfuse.close_state == "closed"
    assert [(c.expected, c.confirmed) for c in langfuse.counts] == [(2, 2)]
    # Uncaptured request counts and billing stay unrecorded, never invented.
    assert langfuse.request_accounting.requests_charged is None
    assert langfuse.request_accounting.requests_refused is None
    assert langfuse.nominal_reservation is None


def test_langsmith_record_preserves_runner_verdict_and_derived_basis() -> None:
    """Step 298 NOT_CONFIRMED verdict and Step 299 derived acceptance stay distinct."""
    langsmith = he.load_historical_vendor_evidence().records[1]
    assert langsmith.status is he.HistoricalStatus.ACCEPTED
    assert langsmith.evidence_class is EvidenceClass.LIVE_VENDOR
    assert (
        langsmith.classification_basis
        is he.ClassificationBasis.DERIVED_FROM_RECORDED_EXECUTION
    )
    assert (langsmith.execution_step, langsmith.acceptance_step) == ("298", "299")
    assert langsmith.runner_verdict == "not_confirmed"
    assert [(c.expected, c.confirmed) for c in langsmith.counts] == [(12, 12), (55, 55)]
    assert langsmith.export_subset == "full" and langsmith.close_state == "closed"
    accounting = langsmith.request_accounting
    assert (accounting.authorized_request_cap, accounting.requests_charged) == (120, 77)
    assert accounting.requests_refused == 0
    reservation = langsmith.nominal_reservation
    assert reservation.reserved_usd == Decimal("0.07700000000000005")
    assert reservation.ceiling_usd == Decimal("0.12")
    assert reservation.vendor_billing_evidence is False
    assert abs(reservation.reserved_usd - Decimal("0.001") * 77) <= Decimal("1e-9")
    text = " ".join(langsmith.limitations)
    assert "not directly captured" in text and "not proof of actual vendor billing" in text
    assert "not established" in text


def test_helicone_is_deferred_without_any_evidence_claim() -> None:
    """The approved Helicone deferral carries no class, counts or accounting."""
    helicone = he.load_historical_vendor_evidence().records[2]
    assert helicone.status is he.HistoricalStatus.DEFERRED
    assert helicone.evidence_class is None and helicone.counts == ()
    assert helicone.request_accounting is None and helicone.nominal_reservation is None
    assert he.public_projection(helicone)["evidence_class"] == "none"


def test_public_projection_is_allowlisted_and_free_of_sensitive_content() -> None:
    """Only allowlisted primitives are published; no vendor ids, paths or secrets."""
    evidence = he.load_historical_vendor_evidence()
    projections = [he.public_projection(record) for record in evidence.records]
    expected_keys = {
        "vendor", "status", "presentation", "evidence_class", "classification_basis",
        "execution_step", "acceptance_step", "execution_date_utc", "outcome",
        "runner_verdict", "export_subset", "close_state", "counts", "request_accounting",
        "nominal_reservation", "source_evidence_sha256", "limitations",
    }
    assert all(set(view) == expected_keys for view in projections)
    assert all(view["presentation"] == "historical_record_read_only" for view in projections)
    rendered = json.dumps(projections) + ASSET.read_text(encoding="utf-8")
    for fragment in SENSITIVE_PUBLIC_FRAGMENTS:
        assert fragment not in rendered, fragment


# --- fail-closed validation ---------------------------------------------------------


def test_altered_asset_fails_the_pinned_digest() -> None:
    """Any value change, even a plausible one, is refused against the pin."""
    payload = _payload()
    _record(payload, "langsmith")["counts"][0]["confirmed"] = 12  # unchanged value
    assert he.parse_historical_evidence(payload).digest == he.ACCEPTED_ASSET_DIGEST
    _record(payload, "langsmith")["request_accounting"]["requests_charged"] = 76
    with pytest.raises(he.HistoricalEvidenceError, match="accepted digest"):
        he.parse_historical_evidence(payload)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda p: _record(p, "helicone").update(evidence_class="live_vendor"),
                     id="deferred-promoted-to-live"),
        pytest.param(lambda p: _record(p, "langfuse").update(
            evidence_class="deterministic_fixture"), id="fixture-class"),
        pytest.param(lambda p: _record(p, "langfuse").update(
            evidence_class="mocked_provider_contract"), id="mocked-class"),
        pytest.param(lambda p: _record(p, "langfuse").update(evidence_class="live_model"),
                     id="live-model-class"),
        pytest.param(lambda p: _record(p, "langfuse").update(status="confirmed"),
                     id="unknown-status"),
        pytest.param(lambda p: _record(p, "langsmith")["counts"][1].update(confirmed=54),
                     id="incomplete-readback"),
        pytest.param(lambda p: _record(p, "langsmith").update(close_state=None),
                     id="unclosed-resources"),
        pytest.param(lambda p: _record(p, "langsmith").update(acceptance_step="298"),
                     id="derived-without-later-acceptance"),
        pytest.param(lambda p: _record(p, "langsmith").update(
            classification_basis="directly_recorded"), id="derived-claimed-direct"),
        pytest.param(lambda p: _record(p, "langsmith")["nominal_reservation"].update(
            reserved_usd="0.5"), id="reservation-over-ceiling"),
        pytest.param(lambda p: _record(p, "langsmith")["nominal_reservation"].update(
            reserved_usd="0.08"), id="reservation-unreconciled"),
        pytest.param(lambda p: _record(p, "langsmith")["nominal_reservation"].update(
            vendor_billing_evidence=True), id="reservation-claimed-as-billing"),
        pytest.param(lambda p: _record(p, "langsmith")["request_accounting"].update(
            requests_charged=121), id="requests-over-cap"),
        pytest.param(lambda p: _record(p, "langsmith")["request_accounting"].update(
            requests_refused=None), id="partial-accounting"),
        pytest.param(lambda p: _record(p, "langfuse").update(trace_id="x"),
                     id="extra-field"),
        pytest.param(lambda p: _record(p, "langfuse").pop("limitations"),
                     id="missing-field"),
        pytest.param(lambda p: p["records"].reverse(), id="vendor-order"),
        pytest.param(lambda p: p["records"].append(copy.deepcopy(p["records"][0])),
                     id="duplicate-vendor"),
        pytest.param(lambda p: _record(p, "helicone").update(vendor="openai"),
                     id="unsupported-vendor"),
        pytest.param(lambda p: p.update(schema="module7.historical_vendor_evidence.v2"),
                     id="unsupported-schema"),
        pytest.param(lambda p: _record(p, "langfuse")["counts"][0].update(expected="2"),
                     id="string-count"),
        pytest.param(lambda p: _record(p, "langfuse")["counts"][0].update(expected=True),
                     id="bool-count"),
        pytest.param(lambda p: _record(p, "langfuse").update(execution_step="../294"),
                     id="step-shape"),
        pytest.param(lambda p: _record(p, "langfuse").update(execution_date_utc="2026-02-30"),
                     id="invalid-calendar-date"),
        pytest.param(lambda p: _record(p, "helicone").update(execution_date_utc="2026-11-30"),
                     id="deferred-with-execution-date"),
        pytest.param(lambda p: _record(p, "helicone").update(
            source_evidence=_record(p, "langfuse")["source_evidence"]),
            id="deferred-with-execution-source"),
        pytest.param(lambda p: _record(p, "langsmith")["source_evidence"].reverse(),
                     id="provenance-out-of-order"),
    ],
)
def test_unsupported_or_promoted_evidence_fails_closed(mutate) -> None:
    """Promotion, incompleteness, accounting errors and shape drift are refused."""
    payload = _payload()
    mutate(payload)
    _reject(payload)


@pytest.mark.parametrize(
    "text",
    [
        "Report at E:\\ONEDRIVE\\evidence.md",
        "See /mnt/e/evidence for details",
        "Open https://smith.langchain.com/run",
        "Contact operator@example.com",
        "key sk-proj-abcdef123456",
        "api_key=abc",
        "Bearer abc.def",
        "trace 1c83cc2121b24f2e992fa1a30c21e90d",
        "run f35c18f4-25b4-57eb-a653-d6f8f92d7829",
        "line\nbreak",
        "x" * 401,
        "   ",
    ],
)
def test_sensitive_or_unbounded_text_is_refused(text: str) -> None:
    """Free text that resembles a path, URL, secret or vendor id is never published."""
    payload = _payload()
    _record(payload, "langfuse")["limitations"].append(text)
    _reject(payload)


@pytest.mark.parametrize(
    "payload",
    [None, [], "text", 7, {"schema": he.SCHEMA_ID}, {"schema": he.SCHEMA_ID, "records": {}}],
)
def test_malformed_documents_fail_safely(payload: object) -> None:
    """Non-object, partial and wrongly typed documents raise the typed error only."""
    _reject(payload)


def test_unreadable_or_oversized_asset_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Missing, undecodable, malformed, deeply nested and oversized bytes fail closed."""
    asset = tmp_path / he.ASSET_DIRECTORY / he.ASSET_NAME
    asset.parent.mkdir()
    monkeypatch.setattr(he.resources, "files", lambda _: tmp_path)
    with pytest.raises(he.HistoricalEvidenceError, match="unavailable"):
        he.load_historical_vendor_evidence()
    for raw in (b"\xff\xfe", b"{not json"):
        asset.write_bytes(raw)
        with pytest.raises(he.HistoricalEvidenceError, match="UTF-8 JSON"):
            he.load_historical_vendor_evidence()
    asset.write_bytes(b"[" * 2000 + b"]" * 2000)
    with pytest.raises(he.HistoricalEvidenceError):
        he.load_historical_vendor_evidence()
    asset.write_bytes(b" " * (he.MAX_ASSET_BYTES + 1))
    with pytest.raises(he.HistoricalEvidenceError, match="size bound"):
        he.load_historical_vendor_evidence()


def test_duplicate_asset_key_cannot_disappear_before_digest_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Even duplicate keys whose final values match the pinned document are refused."""
    original = ASSET.read_bytes()
    duplicated = original.replace(
        b'"outcome": "confirmed"', b'"outcome": 0, "outcome": "confirmed"', 1
    )
    assert duplicated != original and json.loads(duplicated) == json.loads(original)
    asset = tmp_path / he.ASSET_DIRECTORY / he.ASSET_NAME
    asset.parent.mkdir()
    asset.write_bytes(duplicated)
    monkeypatch.setattr(he.resources, "files", lambda _: tmp_path)
    with pytest.raises(he.HistoricalEvidenceError, match="duplicate keys"):
        he.load_historical_vendor_evidence()


# --- reviewer console presentation -----------------------------------------------


def _all_text(at: AppTest) -> str:
    parts = [item.value for item in at.markdown]
    parts += [item.value for item in at.caption]
    parts += [str(item.value) for item in at.json]
    parts += [str(table.value) for table in at.table]
    parts += [item.label for item in at.expander]
    return " ".join(parts)


def test_console_renders_historical_evidence_read_only(_offline: list[object]) -> None:
    """The Provider tab shows all three records with explicit historical labels."""
    at = AppTest.from_file(str(APP), default_timeout=30).run(timeout=30)
    assert not at.exception
    labels = [item.label for item in at.expander]
    assert "Langfuse — accepted historical live_vendor (directly recorded)" in labels
    assert "Langfuse lane verdict" in _all_text(at)
    assert "LangSmith — accepted historical live_vendor (derived from recorded execution)" in (
        labels
    )
    assert "Helicone — live acceptance deferred" in labels
    text = _all_text(at)
    assert "historical records, not new invocations" in text
    assert "not vendor billing" in text and "0.07700000000000005" in text
    assert "not_confirmed" in text
    assert "sends no vendor or model request" in text
    for fragment in SENSITIVE_PUBLIC_FRAGMENTS:
        assert fragment not in text, fragment
    at.run(timeout=30)
    assert not at.exception and _offline == []


def test_console_reports_unverifiable_evidence_without_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected asset renders one safe warning and no partial evidence."""
    monkeypatch.syspath_prepend(str(ROOT))
    import streamlit_app

    def refuse() -> object:
        raise he.HistoricalEvidenceError("internal-detail-do-not-display")

    monkeypatch.setattr(streamlit_app, "load_historical_vendor_evidence", refuse)
    at = AppTest.from_string("import streamlit_app\nstreamlit_app.main()").run(timeout=30)
    assert not at.exception
    assert any(item.proto.title == "Historical evidence unavailable" for item in at.warning)
    assert "internal-detail" not in _all_text(at) + " ".join(w.value for w in at.warning)
    assert not any("accepted historical" in item.label for item in at.expander)


def test_startup_and_reruns_make_no_vendor_request_even_when_configured() -> None:
    """Startup, reruns and evidence viewing open no connection and build no vendor client.

    Adapter modules are imported at startup by the accepted failure lab, so
    the property verified is behavioral: with full operator live
    configuration present, no socket, resolution, HTTP session request,
    LangSmith client, or Langfuse SDK use occurs.
    """
    script = f"""
import socket, sys
attempts = []
def refuse(kind):
    def guard(*args, **kwargs):
        attempts.append(kind)
        raise ConnectionRefusedError(kind)
    return guard
original_connect = socket.socket.connect
def connect(sock, address):
    host = address[0] if isinstance(address, tuple) else address
    if host not in ("127.0.0.1", "::1", "localhost"):
        attempts.append(("connect", host))
        raise ConnectionRefusedError(host)
    return original_connect(sock, address)
original_resolve = socket.getaddrinfo
def resolve(host, *args, **kwargs):
    if host not in ("127.0.0.1", "::1", "localhost", None):
        attempts.append(("resolve", host))
        raise socket.gaierror(host)
    return original_resolve(host, *args, **kwargs)
socket.socket.connect = connect
socket.getaddrinfo = resolve
import requests, langsmith, httpx
requests.Session.request = refuse("requests")
langsmith.Client.__init__ = refuse("langsmith_client")
httpx.Client.send = refuse("httpx")
sys.path.insert(0, {str(ROOT)!r})
from streamlit.testing.v1 import AppTest
at = AppTest.from_file({str(APP)!r}, default_timeout=30).run(timeout=30)
assert not at.exception
at.run(timeout=30)
at.run(timeout=30)
assert any("accepted historical" in item.label for item in at.expander)
print("ATTEMPTS=" + repr(attempts))
print("LANGFUSE_SDK_LOADED=" + str("langfuse" in sys.modules))
"""
    env = {**os.environ, **LIVE_ENV}
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    lines = completed.stdout.splitlines()
    assert "ATTEMPTS=[]" in lines, completed.stdout[-2000:]
    assert "LANGFUSE_SDK_LOADED=False" in lines


# --- anonymous operator-funded execution boundary --------------------------------


def _live_settings() -> RuntimeSettings:
    return RuntimeSettings(
        mode="live", live_integrations_enabled=True, provider_api_key="operator-credential"
    )


def test_default_boundary_refuses_operator_funded_execution() -> None:
    """Complete live configuration alone never yields an operator-funded grant."""
    console = ConsoleBoundary(
        _live_settings(), live_config_resolver=lambda _: ("https://vendor.invalid", 5)
    )
    assert console.live_configured and not console.operator_funded_execution
    assert not console.live_available
    for provider in ("Langfuse", "LangSmith", "Helicone"):
        assert console.issue_live_confirmation(provider) is None
        assert console.consume_live_confirmation(None, provider) is None


@pytest.mark.parametrize("flag", [1, "true", "yes", object(), [True]])
def test_only_exact_true_grants_trusted_operator_composition(flag: object) -> None:
    """Truthy non-boolean values cannot unlock operator-funded execution."""
    console = ConsoleBoundary(
        _live_settings(),
        live_config_resolver=lambda _: ("https://vendor.invalid", 5),
        operator_funded_execution=flag,
    )
    assert not console.live_available
    assert console.issue_live_confirmation("Langfuse") is None


def test_trusted_composition_still_requires_live_configuration() -> None:
    """The trusted flag never substitutes for explicit live configuration."""
    console = ConsoleBoundary(RuntimeSettings(), operator_funded_execution=True)
    assert not console.live_available
    assert console.issue_live_confirmation("Langfuse") is None


def test_anonymous_session_cannot_trigger_operator_verifier_even_when_configured(
    monkeypatch: pytest.MonkeyPatch, _offline: list[object]
) -> None:
    """With full server live configuration, a browser session still cannot run a verifier."""
    for name, value in LIVE_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(str(ROOT))
    import streamlit_app

    calls: list[object] = []
    monkeypatch.setattr(streamlit_app, "run_live_verifier", lambda _, grant: calls.append(grant))
    at = AppTest.from_string("import streamlit_app\nstreamlit_app.main()").run(timeout=30)
    assert not at.exception
    console = at.session_state["_console_boundary"]
    assert console.live_configured and not console.live_available
    assert at.checkbox(key="live_confirmation").disabled
    assert at.button(key="run_live_verifier").disabled
    # Bypass the presentation entirely: the boundary itself refuses.
    assert console.issue_live_confirmation("Langfuse") is None
    at.session_state["live_confirmation"] = True
    at.run(timeout=30)
    assert at.session_state["_live_confirmation"] is None
    assert console.consume_live_confirmation(object(), "Langfuse") is None
    assert calls == [] and _offline == []
    assert "canary" not in _all_text(at)


def test_dispatch_requires_exact_unspent_grant(
    monkeypatch: pytest.MonkeyPatch, _offline: list[object]
) -> None:
    """Direct dispatch rejects forged, foreign and replayed grants before provider code."""
    monkeypatch.syspath_prepend(str(ROOT))
    import streamlit_app

    runtime = _live_settings()
    settings = object()
    trusted = ConsoleBoundary(
        runtime, live_config_resolver=lambda _: settings, operator_funded_execution=True
    )
    browser = ConsoleBoundary(runtime, live_config_resolver=lambda _: settings)
    receipt = trusted.issue_live_confirmation("Langfuse")
    assert receipt is not None
    forged = LiveGrant("Langfuse", runtime, settings)
    with pytest.raises(PermissionError):
        streamlit_app.run_live_verifier(trusted, forged)

    class Impostor:
        def claim_live_grant(self, grant: object) -> object:
            raise AssertionError("dispatch must reject an impostor before invoking it")

    with pytest.raises(PermissionError):
        streamlit_app.run_live_verifier(Impostor(), forged)
    assert browser.consume_live_confirmation(receipt, "Langfuse") is None
    grant = trusted.consume_live_confirmation(receipt, "Langfuse")
    assert grant is not None
    with pytest.raises(PermissionError):
        streamlit_app.run_live_verifier(browser, grant)
    # The fixture deliberately fails the verifier's provider-settings type check.
    with pytest.raises(TypeError, match="confirmed configuration"):
        streamlit_app.run_live_verifier(trusted, grant)
    with pytest.raises(PermissionError):
        streamlit_app.run_live_verifier(trusted, grant)
    assert _offline == []


def test_browser_replaces_same_session_trusted_boundary(
    monkeypatch: pytest.MonkeyPatch, _offline: list[object]
) -> None:
    """Even a server-side trusted object inserted into browser state cannot survive a rerun."""
    monkeypatch.syspath_prepend(str(ROOT))
    import streamlit_app

    anchor = object()
    monkeypatch.setattr(streamlit_app, "_session_anchor", lambda: anchor)
    at = AppTest.from_string("import streamlit_app\nstreamlit_app.main()").run(timeout=30)
    assert not at.exception
    trusted = ConsoleBoundary(
        _live_settings(),
        live_config_resolver=lambda _: object(),
        session_anchor=anchor,
        operator_funded_execution=True,
    )
    receipt = trusted.issue_live_confirmation("Langfuse")
    assert receipt is not None
    at.session_state["_console_boundary"] = trusted
    at.session_state["_live_confirmation"] = receipt
    at.run(timeout=30)
    assert not at.exception and at.session_state["_console_boundary"] is not trusted
    assert at.button(key="run_live_verifier").disabled
    assert _offline == []


def test_byok_never_falls_back_to_operator_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty visitor key fails closed even when operator keys exist in the environment."""
    from reliability_safety_observability import byok_evaluation as byok

    for name, value in LIVE_ENV.items():
        monkeypatch.setenv(name, value)
    calls: list[str] = []

    class RecordingTransport:
        def complete(self, *, api_key: str, **_: object) -> dict[str, object]:
            calls.append(api_key)
            raise AssertionError("no provider request may be attempted")

    request = byok.LiveRunRequest(
        model=byok.ALLOWED_BYOK_MODELS[0],
        case_ids=(byok.BYOK_CASES[0].case_id,),
        max_requests=1,
        max_output_tokens=200,
    )
    for supplied in ("", "   "):
        result = byok.execute_live_run(request, api_key=supplied, transport=RecordingTransport())
        assert result.blocked_category is not None
        assert result.blocked_category.value == "missing_credentials"
    assert calls == []


# --- deployment readiness -------------------------------------------------------


def test_evidence_resolution_is_independent_of_working_directory(tmp_path: Path) -> None:
    """Package-resource loading works from any cwd, as on a hosted runner."""
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from reliability_safety_observability.historical_evidence import "
        "load_historical_vendor_evidence as load; print(load().digest)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script, str(ROOT / "src")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    assert completed.stdout.strip() == he.ACCEPTED_ASSET_DIGEST


def test_entrypoint_bootstraps_src_from_repository_root(tmp_path: Path) -> None:
    """Running the entrypoint by path from the repository root resolves the package."""
    repo_root = ROOT.parent
    script = (
        "import runpy, sys;"
        "sys.argv=['streamlit_app.py'];"
        f"ns = runpy.run_path({str(Path('module-07') / 'streamlit_app.py')!r}, "
        "run_name='not_main');"
        "print(ns['load_historical_vendor_evidence']().digest)"
    )
    # Keep inherited interpreter hooks but never a path that pre-resolves the package.
    inherited = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    kept = [item for item in inherited if item and Path(item).resolve() != ROOT / "src"]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(kept)}
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    assert completed.stdout.strip().splitlines()[-1] == he.ACCEPTED_ASSET_DIGEST


def test_hosted_dependency_and_configuration_files_are_complete() -> None:
    """The entrypoint directory carries the locked runtime dependencies and theme."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["requires-python"] == ">=3.12,<3.13"
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {package["name"] for package in lock["package"]}
    for name in ("streamlit", "guardrails-ai", "langfuse", "langsmith", "httpx", "requests"):
        assert name in locked, name
    assert "evidence_data/historical_vendor_evidence.json" not in (
        (ROOT / ".gitignore").read_text(encoding="utf-8")
    )
    theme = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
    assert theme["theme"]["base"] == "dark"
