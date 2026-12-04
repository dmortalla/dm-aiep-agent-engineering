"""E-006 live BYOK contracts, failure paths and isolation.

Every provider exchange here goes through the real official SDK into an in-memory
transport double. Nothing in this file is live-provider evidence.
"""

import asyncio
import json
import logging
import pickle
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from module10_ai import (
    DeterministicRuntime,
    EvidenceClass,
    InferenceRequest,
    InferenceResult,
    InferenceService,
    RuntimeConfig,
    live,
    reviewer,
)
from module10_ai.api import create_app
from module10_ai.cache import LocalInferenceCache, cache_key
from module10_ai.errors import ConfigurationError, InferenceFailure
from module10_ai.execution import LocalExecution
from module10_ai.execution_config import ExecutionConfig
from module10_ai.live import FAILURE_MESSAGES, PROVIDERS, LiveRuntime, ProviderFailure
from module10_ai.telemetry import Telemetry

KEYS = {
    "anthropic": "sk-ant-SECRET-SENTINEL-0123456789",
    "openai": "sk-proj-SECRET-SENTINEL-0123456789",
}
MODELS = {"anthropic": "claude-haiku-5-5", "openai": "gpt-6-luna"}
MOCKS = {"anthropic": httpx2, "openai": httpx}
BOTH = ["anthropic", "openai"]
TEXT = "Beta alpha beta gamma"
APP = str(Path(__file__).parents[1] / "ui/app.py")


def body(provider: str, answer: str, **changes: Any) -> dict[str, Any]:
    """Build one success body in the provider's published response shape."""
    if provider == "anthropic":
        payload = {
            "id": "msg_1", "type": "message", "role": "assistant", "model": MODELS[provider],
            "content": [{"type": "thinking", "thinking": "", "signature": "s"},
                        {"type": "text", "text": answer}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    else:
        payload = {
            "id": "resp_1", "object": "response", "created_at": 1, "status": "completed",
            "model": MODELS[provider], "incomplete_details": None,
            "output": [
                {"id": "r", "type": "reasoning", "summary": []},
                {"id": "m", "type": "message", "role": "assistant", "status": "completed",
                 "content": [{"type": "output_text", "text": answer, "annotations": []}]},
            ],
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        }
    payload.update(changes)
    return payload


class Double:
    """Record real SDK requests and answer them from memory."""

    def __init__(
        self, provider: str, answer: str = '{"keywords":["gamma","beta"]}',
        http_status: int = 200, payload: Any = None, error: str | None = None,
        delay: float = 0, **changes: Any,
    ) -> None:
        """Configure one canned provider behavior."""
        self.requests: list[Any] = []
        self.cancelled = False
        library = MOCKS[provider]

        async def handle(request: Any) -> Any:
            self.requests.append(request)
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                self.cancelled = True
                raise
            if error:
                raise getattr(library, error)("PROVIDER-DETAIL transport", request=request)
            if http_status != 200:
                return library.Response(http_status, json={"error": {
                    "type": "x", "message": "PROVIDER-DETAIL"}},
                    headers={"x-request-id": KEYS[provider], "request-id": KEYS[provider]})
            data = body(provider, answer, **changes) if payload is None else payload
            if isinstance(data, str):
                return library.Response(200, text=data,
                                        headers={"content-type": "application/json"})
            return library.Response(200, json=data)

        self.transport = library.MockTransport(handle)


def runtime(provider: str, double: Double, **kwargs: Any) -> LiveRuntime:
    """Bind a live runtime to a transport double."""
    return LiveRuntime(provider, MODELS[provider], KEYS[provider],
                       transport=double.transport, **kwargs)


def infer(live: LiveRuntime, text: str = TEXT, limit: int = 3) -> InferenceResult:
    """Run one inference through the authoritative live service."""
    service = InferenceService(RuntimeConfig(mode="live"), live)
    return asyncio.run(service.infer(InferenceRequest(text, limit)))


def failure_reason(live: LiveRuntime, **kwargs: Any) -> str:
    """Run a failing inference and prove its chain carries no SDK exception."""
    with pytest.raises(InferenceFailure) as caught:
        infer(live, **kwargs)
    cause = caught.value.__cause__
    assert isinstance(cause, ProviderFailure)
    assert cause.__cause__ is None and cause.__context__ is None
    assert str(cause) == FAILURE_MESSAGES[cause.reason]
    return cause.reason


def live_report(
    name: str, double: Double | None, /, **changes: Any,
) -> dict[str, Any]:
    """Run the reviewer's live application path."""
    arguments = {"provider": name, "model": MODELS[name], "api_key": KEYS[name],
                 "cost_accepted": True,
                 "transport": None if double is None else double.transport}
    arguments.update(changes)
    return asyncio.run(reviewer.live_exercise(TEXT, 3, **arguments))


def test_anthropic_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """One structured Messages request goes only to the official host with only the user key."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-HOST-SECRET-000000000000")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "HOST-TOKEN")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://attacker.invalid")
    monkeypatch.setenv("HTTPS_PROXY", "http://attacker.invalid:1")
    double = Double("anthropic")
    result = infer(runtime("anthropic", double))
    assert result == InferenceResult(4, ("gamma", "beta"), EvidenceClass.MOCKED_PROVIDER)
    (request,) = double.requests
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == KEYS["anthropic"]
    assert "authorization" not in request.headers
    assert "HOST" not in str(dict(request.headers))
    sent = json.loads(request.content)
    assert request.headers["accept-encoding"] == "identity"
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["max_tokens"] == 4096
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["output_config"]["effort"] == "low"
    assert "tools" not in sent and "temperature" not in sent
    assert json.loads(sent["messages"][0]["content"])["candidate_words"] == [
        "beta", "alpha", "gamma"]


def test_openai_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """One non-stored strict Responses request carries no ambient host identity."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-HOST-SECRET-000000000000")
    monkeypatch.setenv("OPENAI_ADMIN_KEY", "HOST-ADMIN")
    monkeypatch.setenv("OPENAI_ORG_ID", "HOST-ORG")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "HOST-PROJECT")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://attacker.invalid")
    double = Double("openai")
    result = infer(runtime("openai", double))
    assert result.evidence is EvidenceClass.MOCKED_PROVIDER
    assert result.keywords == ("gamma", "beta")
    (request,) = double.requests
    assert str(request.url) == "https://api.openai.com/v1/responses"
    assert request.headers["authorization"] == "Bearer " + KEYS["openai"]
    assert "HOST" not in str(dict(request.headers))
    sent = json.loads(request.content)
    assert request.headers["accept-encoding"] == "identity"
    assert sent["store"] is False
    assert sent["max_output_tokens"] == 4096
    assert sent["text"]["format"]["strict"] is True
    assert "tools" not in sent


@pytest.mark.parametrize("provider", BOTH)
@pytest.mark.parametrize("status,reason", [
    (400, "rejected_request"), (401, "auth"), (402, "rate_limited"), (403, "permission"),
    (404, "model_unavailable"), (429, "rate_limited"), (500, "unavailable"),
    (529, "unavailable"), (302, "rejected_request"),
])
def test_provider_errors(provider: str, status: int, reason: str) -> None:
    """Each status maps to a fixed reason after exactly one attempt, without provider text."""
    double = Double(provider, http_status=status)
    assert failure_reason(runtime(provider, double)) == reason
    assert len(double.requests) == 1


@pytest.mark.parametrize("provider", BOTH)
@pytest.mark.parametrize("error,reason", [
    ("ConnectError", "unreachable"), ("ReadTimeout", "timeout")])
def test_transport_errors(provider: str, error: str, reason: str) -> None:
    """Network failures are intentional, bounded and not retried."""
    double = Double(provider, error=error)
    assert failure_reason(runtime(provider, double)) == reason
    assert len(double.requests) == 1


@pytest.mark.parametrize("provider", BOTH)
def test_deadline_cancels_the_call(provider: str) -> None:
    """The wall-clock ceiling cancels the in-flight request."""
    double = Double(provider, delay=30)
    assert failure_reason(runtime(provider, double, timeout_seconds=0.5)) == "timeout"
    assert double.cancelled


@pytest.mark.parametrize("provider", BOTH)
def test_caller_cancellation_propagates(provider: str) -> None:
    """Cancellation is never converted into a provider failure or retried."""
    double = Double(provider, delay=30)

    async def scenario() -> None:
        task = asyncio.create_task(runtime(provider, double).infer(InferenceRequest(TEXT)))
        async with asyncio.timeout(20):
            while not double.requests:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert double.cancelled and len(double.requests) == 1


@pytest.mark.parametrize("provider", BOTH)
@pytest.mark.parametrize("answer", [
    "", "not json", "[]", '{"keywords":"beta"}', '{"keywords":[1]}',
    '{"keywords":["beta"],"action":"deploy"}', '{"keywords":["deploy"]}',
    '{"keywords":["beta","Beta"]}', '{"keywords":["beta","alpha","gamma","beta"]}',
    '{"keywords":[]}', '{"keywords":["<script>"]}', '{"keywords":' + "[" * 20000,
])
def test_untrusted_answers_are_rejected(provider: str, answer: str) -> None:
    """Anything beyond a schema-exact selection of the user's words is discarded."""
    assert failure_reason(runtime(provider, Double(provider, answer))) == "invalid_output"


@pytest.mark.parametrize("provider", BOTH)
@pytest.mark.parametrize("payload", ["{broken", "[]", "null", {}, {"model": 7}])
def test_malformed_response_bodies(provider: str, payload: Any) -> None:
    """Broken success envelopes fail closed."""
    assert failure_reason(runtime(provider, Double(provider, payload=payload))) == (
        "invalid_output")


@pytest.mark.parametrize("provider,changes,reason", [
    ("anthropic", {"stop_reason": "refusal"}, "refused"),
    ("anthropic", {"stop_reason": "max_tokens"}, "truncated"),
    ("anthropic", {"stop_reason": "tool_use"}, "invalid_output"),
    ("anthropic", {"model": "claude-opus-4-8"}, "invalid_output"),
    ("openai", {"status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"}}, "truncated"),
    ("openai", {"status": "incomplete",
                "incomplete_details": {"reason": "content_filter"}}, "refused"),
    ("openai", {"status": "failed"}, "invalid_output"),
    ("openai", {"output": [{"id": "m", "type": "message", "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "refusal", "refusal": "no"}]}]}, "refused"),
    ("openai", {"model": "another-model"}, "invalid_output"),
])
def test_terminal_states(provider: str, changes: dict[str, Any], reason: str) -> None:
    """Refusal, truncation, failure and model substitution are never accepted."""
    assert failure_reason(runtime(provider, Double(provider, **changes))) == reason


def test_text_without_words() -> None:
    """With no candidate words only an empty selection is valid."""
    live = runtime("anthropic", Double("anthropic", '{"keywords":[]}'))
    assert infer(live, text="123 !!!").keywords == ()


@pytest.mark.parametrize("provider,key", [
    ("anthropic", ""), ("anthropic", None), ("anthropic", "short"),
    ("anthropic", "sk-ant-has space-0123456789"), ("anthropic", "sk-ant-" + "x" * 600),
    ("anthropic", "sk-ant-line\nbreak-0123456789"), ("anthropic", KEYS["openai"]),
    ("openai", KEYS["anthropic"]), ("openai", "sk-é-0123456789012345678"),
])
def test_missing_or_invalid_credentials(provider: str, key: Any) -> None:
    """Bad or other-provider keys fail before any request, even with host keys present."""
    double = Double(provider)
    report = live_report(provider, double, api_key=key)
    assert report["failure_reason"] == "credential"
    assert report["evidence"] == "none" and report["provider_calls"] == 0
    assert "runs" not in report and not double.requests


@pytest.mark.parametrize("changes", [
    {"provider": "unknown"}, {"model": "claude-unlisted"}, {"model": None},
])
def test_provider_and_model_allowlist(changes: dict[str, Any]) -> None:
    """Only allowlisted provider and model pairs can execute."""
    report = live_report("anthropic", None, **changes)
    assert report["provider_calls"] == 0 and "error" in report


@pytest.mark.parametrize("timeout", [0, 26, True])
def test_timeout_bounds(timeout: Any) -> None:
    """The provider deadline cannot be widened or disabled."""
    with pytest.raises(ConfigurationError):
        LiveRuntime("openai", MODELS["openai"], KEYS["openai"], timeout_seconds=timeout)


@pytest.mark.parametrize("provider", BOTH)
def test_host_header_overrides_fail_closed(
        provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A host must not be able to attach its own headers to a user's key."""
    monkeypatch.setenv(f"{provider.upper()}_CUSTOM_HEADERS", "X-Extra: 1")
    assert live_report(provider, None)["failure_reason"] == "host_configuration"


@pytest.mark.parametrize("accepted", [False, None, 1, "yes"])
def test_explicit_cost_opt_in(accepted: Any) -> None:
    """A credential alone never authorizes a billable call."""
    double = Double("openai")
    report = live_report("openai", double, cost_accepted=accepted)
    assert not double.requests and report["evidence"] == "none"


@pytest.mark.parametrize("provider", BOTH)
def test_reviewer_path_uses_one_call(provider: str) -> None:
    """Cold job calls once, warm job is cached, and doubles are labeled mocked."""
    double = Double(provider)
    report = live_report(provider, double)
    assert report["evidence"] == "mocked-provider"
    assert report["provider_calls"] == 1 == len(double.requests)
    cold, warm = report["runs"]
    assert cold["result"] == warm["result"]
    assert (warm["cache"]["hits"], warm["cache"]["misses"]) == (1, 1)
    assert report["metrics"]["evidence"] == "local-mocked-provider"
    assert all(run["result"]["evidence"] == "mocked-provider" for run in report["runs"])
    assert report["accepting_after_cleanup"] is False


@pytest.mark.parametrize("provider", BOTH)
def test_failure_never_falls_back(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed live run reports failure and the deterministic runtime is never invoked."""

    async def forbidden(self: object, request: object) -> None:
        raise AssertionError("deterministic fallback")

    monkeypatch.setattr(DeterministicRuntime, "infer", forbidden)
    report = live_report(provider, Double(provider, http_status=401))
    assert report["failure_reason"] == "auth"
    assert report["evidence"] == "none" and "runs" not in report
    assert report["provider_calls"] == 1


def test_live_configuration_requires_live_runtime() -> None:
    """Live mode cannot silently resolve to the deterministic runtime."""
    for candidate in (None, DeterministicRuntime()):
        with pytest.raises(ConfigurationError):
            InferenceService(RuntimeConfig(mode="live"), candidate)


def test_deterministic_service_rejects_live_results() -> None:
    """A live adapter under deterministic configuration cannot pass as offline output."""
    double = Double("openai")
    with pytest.raises(ConfigurationError, match="cannot bind a live runtime"):
        InferenceService(runtime=runtime("openai", double))
    assert not double.requests


@pytest.mark.parametrize("outcome", ["success", "auth", "transport", "invalid"])
@pytest.mark.parametrize("provider", BOTH)
def test_credentials_never_surface(
    provider: str, outcome: str, caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keys are absent from reports, telemetry, reprs, cache scope and DEBUG logs."""
    options = {"success": {}, "auth": {"http_status": 401},
               "transport": {"error": "ConnectError"},
               "invalid": {"payload": "{broken"}}[outcome]
    double = Double(provider, **options)
    names = ("", "anthropic", "openai", "httpx", "httpx2", "httpcore", "httpcore2",
             "module10_ai.telemetry")
    for name in names:
        caplog.set_level(logging.DEBUG, logger=name)
    report = live_report(provider, double)
    live = runtime(provider, double)
    captured = capsys.readouterr()
    surfaces = "".join([
        json.dumps(report, default=str), caplog.text, captured.out, captured.err,
        repr(live), repr(vars(live)), repr(live.cache_namespace),
    ])
    assert "SECRET-SENTINEL" not in surfaces
    assert "PROVIDER-DETAIL" not in surfaces
    assert TEXT not in surfaces


@pytest.mark.parametrize("provider", BOTH)
def test_response_body_stops_at_the_byte_ceiling(provider: str) -> None:
    """Streamed provider bodies stop before the SDK can buffer an oversized response."""
    library = MOCKS[provider]
    chunks_sent = []
    closed = []

    class OversizedBody(library.AsyncByteStream):
        async def __aiter__(self):
            for size in (live.MAX_RESPONSE_BYTES, 1, 1):
                chunks_sent.append(size)
                yield b"x" * size

        async def aclose(self) -> None:
            closed.append(True)

    async def handle(_request: Any) -> Any:
        return library.Response(200, stream=OversizedBody())

    adapter = LiveRuntime(provider, MODELS[provider], KEYS[provider],
                          transport=library.MockTransport(handle))
    assert failure_reason(adapter) == "invalid_output"
    assert chunks_sent == [live.MAX_RESPONSE_BYTES, 1]
    assert closed


@pytest.mark.parametrize("provider", BOTH)
def test_host_capacity_rejects_a_run_without_sending(provider: str) -> None:
    """A full process-wide live budget rejects a new run before contacting the provider."""
    double = Double(provider)
    slots = live._PROVIDER_SLOTS
    for _ in range(live.MAX_CONCURRENT_PROVIDER_CALLS):
        assert slots.acquire(blocking=False)
    try:
        report = live_report(provider, double)
    finally:
        for _ in range(live.MAX_CONCURRENT_PROVIDER_CALLS):
            slots.release()
    assert report["failure_reason"] == "busy"
    assert report["provider_calls"] == 0
    assert not double.requests
    assert live_report(provider, double)["evidence"] == "mocked-provider"


@pytest.mark.parametrize("provider", BOTH)
def test_duplicate_json_members_and_wrong_model_suffix_fail(provider: str) -> None:
    """Reject ambiguous JSON and a provider echo naming a different model."""
    ambiguous = Double(provider, answer='{"keywords":["alpha"],"keywords":["beta"]}')
    wrong_model = Double(provider, model=MODELS[provider] + "-different-model")
    assert failure_reason(runtime(provider, ambiguous)) == "invalid_output"
    assert failure_reason(runtime(provider, wrong_model)) == "invalid_output"


def test_credentials_cannot_be_serialized() -> None:
    """A runtime cannot be pickled into shared or persistent state with its key."""
    live = LiveRuntime("openai", MODELS["openai"], KEYS["openai"])
    with pytest.raises((TypeError, AttributeError, pickle.PicklingError)):
        pickle.dumps(live)


def test_cache_isolation_across_users_and_modes() -> None:
    """Even a shared cache cannot cross credential scopes or execution modes."""
    request = InferenceRequest(TEXT, 3)
    first = Double("anthropic", '{"keywords":["gamma"]}')
    second = Double("anthropic", '{"keywords":["alpha"]}')
    services = [
        InferenceService(),
        InferenceService(RuntimeConfig(mode="live"), runtime("anthropic", first)),
        InferenceService(RuntimeConfig(mode="live"), runtime("anthropic", second)),
    ]
    keys = [cache_key(request, service.cache_namespace) for service in services]
    assert len(set(keys)) == 3 and keys[0] == cache_key(request)
    shared = LocalInferenceCache(ExecutionConfig(), telemetry=Telemetry(None))

    async def scenario() -> list[InferenceResult]:
        results = []
        for service in services:
            execution = LocalExecution(service, cache=shared, telemetry=Telemetry(None))
            await execution.start()
            try:
                results.append(await execution.infer(request))
            finally:
                await execution.close()
        return results

    offline, one, two = asyncio.run(scenario())
    assert offline.keywords == ("beta", "alpha", "gamma")
    assert one.keywords == ("gamma",) and two.keywords == ("alpha",)
    assert len(first.requests) == len(second.requests) == 1


def test_poisoned_cache_evidence_is_rejected() -> None:
    """A cached deterministic result cannot be served as a live answer."""
    live = InferenceService(RuntimeConfig(mode="live"),
                            runtime("openai", Double("openai")))
    cache = LocalInferenceCache(ExecutionConfig(), telemetry=Telemetry(None))
    request = InferenceRequest(TEXT, 3)
    cache.put(cache_key(request, live.cache_namespace),
              InferenceResult(4, ("beta",), EvidenceClass.DETERMINISTIC))

    async def scenario() -> None:
        execution = LocalExecution(live, cache=cache, telemetry=Telemetry(None))
        await execution.start()
        try:
            await execution.infer(request)
        finally:
            await execution.close()

    with pytest.raises(InferenceFailure):
        asyncio.run(scenario())


def test_http_api_stays_deterministic() -> None:
    """The unauthenticated HTTP boundary accepts neither live services nor credentials."""
    live = InferenceService(RuntimeConfig(mode="live"), runtime("openai", Double("openai")))
    with pytest.raises(ConfigurationError):
        create_app(service=live)
    with TestClient(create_app()) as client:
        response = client.post("/api/v1/inference",
                               json={"text": TEXT, "api_key": KEYS["openai"]})
        assert response.status_code == 422
        assert "SECRET-SENTINEL" not in response.text
        accepted = client.post("/api/v1/inference", json={"text": TEXT},
                               headers={"Authorization": "Bearer " + KEYS["openai"]})
        assert accepted.json()["evidence"] == "deterministic"


def test_catalog_prices_are_positive() -> None:
    """Every selectable model discloses a price."""
    assert {name: option.models[0].id for name, option in PROVIDERS.items()} == MODELS
    for provider in PROVIDERS.values():
        assert provider.base_url.startswith("https://")
        assert all(0 < m.input_price <= m.output_price for m in provider.models)


def live_app() -> Any:
    """Open the console and opt in to live mode."""
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(APP, default_timeout=30).run()
    assert app.radio[0].value == "Offline deterministic"
    assert len(app.selectbox) == 0
    app.radio[0].set_value(app.radio[0].options[1]).run()
    assert not app.exception
    return app


def key_input(app: Any) -> Any:
    """Find the masked credential field."""
    return next(item for item in app.text_input if item.label == "Provider API key")


def run_button(app: Any) -> Any:
    """Find the live submit button."""
    return next(item for item in app.button if item.label == "Run live inference")


def stored(app: Any) -> str:
    """Render every session value that survives the run."""
    return repr(app.session_state.to_dict())


@pytest.mark.parametrize("hosted", ["", "1"])
def test_ui_live_mode(hosted: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Live mode discloses costs, masks the key, and fails safely without a deterministic run."""
    monkeypatch.setenv("MODULE10_HOSTED", hosted)
    app = live_app()
    assert any("LIVE BYOK EXECUTION" in item.value for item in app.caption)
    assert any("billed by the provider" in item.value for item in app.warning)
    # Escaped dollars: unescaped pairs render as math and hide the currency.
    assert any("\\$0.1 input / \\$0.5 output" in item.value for item in app.caption)
    assert key_input(app).proto.type == key_input(app).proto.PASSWORD
    run_button(app).click().run()
    assert any("Accept the provider charges" in item.value for item in app.error)
    key_input(app).set_value("bad-key")
    app.checkbox[0].set_value(True)
    run_button(app).click().run()
    assert not app.exception and not app.success and not app.metric
    assert any(item.value == FAILURE_MESSAGES["credential"] for item in app.error)
    assert key_input(app).value == "" and app.checkbox[0].value is False
    assert "bad-key" not in stored(app)


def test_ui_live_success_clears_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A mocked success renders results while the key leaves session state."""
    double = Double("anthropic")
    original = reviewer.live_exercise
    calls = []

    async def doubled(*args: Any, **kwargs: Any) -> dict[str, object]:
        calls.append(kwargs["model"])
        return await original(*args, transport=double.transport, **kwargs)

    monkeypatch.setattr(reviewer, "live_exercise", doubled)
    app = live_app()
    app.selectbox(key="live_model_anthropic").set_value("claude-haiku-5-5").run()
    key_input(app).set_value(KEYS["anthropic"])
    app.checkbox[0].set_value(True)
    run_button(app).click().run()
    assert not app.exception and app.success
    assert any("mocked-provider" in item.value for item in app.success)
    assert calls == ["claude-haiku-5-5"] and len(double.requests) == 1
    assert "SECRET-SENTINEL" not in stored(app)
    app.run()
    assert len(double.requests) == 1  # Reruns redisplay; they never bill again.
    app.radio[0].set_value("Offline deterministic").run()
    assert not app.exception and not app.success
    assert "SECRET-SENTINEL" not in stored(app)


def test_ui_provider_change_clears_typed_key() -> None:
    """A key typed for one provider is dropped before another is selected."""
    app = live_app()
    key_input(app).set_value(KEYS["anthropic"])
    app.selectbox(key="live_provider").set_value("openai").run()
    assert key_input(app).value == ""


def test_ui_sessions_are_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """One session's completed run and key never appear in another session."""
    double = Double("anthropic")
    original = reviewer.live_exercise

    async def doubled(*args: Any, **kwargs: Any) -> dict[str, object]:
        return await original(*args, transport=double.transport, **kwargs)

    monkeypatch.setattr(reviewer, "live_exercise", doubled)
    first = live_app()
    key_input(first).set_value(KEYS["anthropic"])
    first.checkbox[0].set_value(True)
    run_button(first).click().run()
    assert first.success and len(double.requests) == 1
    assert key_input(first).value == "" and "SECRET-SENTINEL" not in stored(first)
    second = live_app()
    assert key_input(second).value == ""
    assert second.session_state["live_report"] is None
    assert not second.success and len(double.requests) == 1


@pytest.mark.parametrize("provider", BOTH)
def test_sdk_loads_only_for_live_and_before_the_deadline(provider: str) -> None:
    """Offline use never loads a provider SDK; building a live runtime does."""
    code = (
        "import sys, module10_ai.reviewer; "
        f"assert {provider!r} not in sys.modules; "
        "from module10_ai.live import LiveRuntime; "
        f"LiveRuntime({provider!r}, {MODELS[provider]!r}, {KEYS[provider]!r}); "
        f"assert {provider!r} in sys.modules"
    )
    subprocess.run([sys.executable, "-I", "-c", code], check=True, capture_output=True,
                   timeout=300)


def reset_button(app):
    """Return the console's reset control."""
    return next(item for item in app.button if item.label == "Reset")


@pytest.mark.parametrize("live", [False, True])
def test_reset_clears_state_keeps_selection_and_calls_nothing(monkeypatch, live):
    """Reset restores inputs and drops results without running anything."""
    from streamlit.testing.v1 import AppTest

    async def forbidden(*args, **kwargs):
        raise AssertionError("reset must not execute")

    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "ui" / "app.py"),
                            default_timeout=30).run()
    if live:
        app.radio(key="mode").set_value("Live BYOK (your API key)").run()
        app.selectbox(key="live_provider").set_value("openai").run()
        app.selectbox(key="live_model_openai").set_value("gpt-6.1-terra").run()
    else:
        app.button[0].click().run()
        assert app.session_state["report"]
    monkeypatch.setattr("module10_ai.reviewer.live_exercise", forbidden)
    monkeypatch.setattr("module10_ai.reviewer.exercise", forbidden)
    prefix = "live" if live else "offline"
    app.text_area(key=f"{prefix}_text").set_value("private words")
    app.slider(key=f"{prefix}_limit").set_value(7)
    if live:
        app.text_input(key="live_key").set_value("sk-SECRET-SENTINEL-reset")
        app.checkbox(key="live_consent").set_value(True)
    reset = reset_button(app)
    assert not reset.proto.is_form_submitter
    reset.click().run()
    assert not app.exception
    assert app.text_area(key=f"{prefix}_text_reset").value == "Beta alpha beta gamma"
    assert app.slider(key=f"{prefix}_limit_reset").value == 3
    assert app.session_state["report"] is None and app.session_state["live_report"] is None
    assert not app.metric and not app.dataframe
    if live:
        assert app.radio(key="mode").value == "Live BYOK (your API key)"
        assert app.selectbox(key="live_provider").value == "openai"
        assert app.selectbox(key="live_model_openai").value == "gpt-6.1-terra"
        assert app.text_input(key="live_key_reset").value == ""
        assert not app.checkbox(key="live_consent_reset").value
