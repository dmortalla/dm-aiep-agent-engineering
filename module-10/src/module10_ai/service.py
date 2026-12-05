"""Application boundary validates input and output without HTTP or UI dependencies."""

from uuid import uuid4

from module10_ai.config import RuntimeConfig
from module10_ai.contracts import EvidenceClass, InferenceRequest, InferenceResult
from module10_ai.errors import ConfigurationError, ContractError, InferenceFailure, RuntimeFailure
from module10_ai.live import LiveRuntime
from module10_ai.runtime import DeterministicRuntime, InferenceRuntime


class InferenceService:
    """Inference orchestration with explicit configuration and provider injection."""

    def __init__(
        self, config: RuntimeConfig | None = None, runtime: InferenceRuntime | None = None,
    ) -> None:
        """Bind trusted configuration and a provider, defaulting to no-key execution.

        Args:
            config: Validated configuration; deterministic by default.
            runtime: Trusted provider implementation, or deterministic default.

        Raises:
            ConfigurationError: Configuration is not the required contract, or
                live mode lacks an explicit runtime (never a deterministic fallback).
        """
        self._config = RuntimeConfig() if config is None else config
        if type(self._config) is not RuntimeConfig:
            raise ConfigurationError("Service requires RuntimeConfig.")
        self._config.__post_init__()
        if self._config.mode == "live" and (
                runtime is None or isinstance(runtime, DeterministicRuntime)):
            raise ConfigurationError("Live mode requires an explicit live runtime.")
        if self._config.mode == "deterministic" and isinstance(runtime, LiveRuntime):
            raise ConfigurationError("Deterministic mode cannot bind a live runtime.")
        self._runtime = DeterministicRuntime() if runtime is None else runtime
        self._cache_namespace = None
        if self._config.mode == "live":
            self._cache_namespace = (runtime.cache_namespace if isinstance(runtime, LiveRuntime)
                                     else ("live", uuid4().hex))

    @property
    def mode(self) -> str:
        """Return the configured execution mode."""
        return self._config.mode

    @property
    def expected_evidence(self) -> EvidenceClass:
        """Return the only provenance this configuration accepts."""
        if self._config.mode == "deterministic":
            return EvidenceClass.DETERMINISTIC
        if isinstance(self._runtime, LiveRuntime):
            return self._runtime.evidence
        return EvidenceClass.LIVE_PROVIDER

    @property
    def cache_namespace(self) -> tuple[str, ...] | None:
        """Return the live runtime's isolated cache scope, or None for deterministic."""
        return self._cache_namespace

    async def infer(self, request: InferenceRequest) -> InferenceResult:
        """Execute once and validate untrusted provider output before returning it.

        Args:
            request: Validated domain request.

        Returns:
            Validated analysis data for the configured mode, with no privileged authority.

        Raises:
            ContractError: Caller input is invalid or exceeds configured bounds.
            InferenceFailure: Expected runtime failure or malformed provider output.
        """
        self.validate_request(request)
        try:
            result = await self._runtime.infer(request)
        except (RuntimeFailure, ContractError) as exc:
            raise InferenceFailure(
                "Inference failed; check provider availability or contract."
            ) from exc
        try:
            if type(result) is not InferenceResult:
                raise ContractError("Provider must return InferenceResult.")
            result.__post_init__()
            if result.evidence is not self.expected_evidence:
                raise ContractError("Provider evidence conflicts with configured mode.")
            if len(result.keywords) > request.keyword_limit:
                raise ContractError("Provider exceeds requested keyword limit.")
        except ContractError as exc:
            raise InferenceFailure("Provider returned an invalid inference result.") from exc
        return result

    def validate_request(self, request: InferenceRequest) -> None:
        """Validate admission before execution or cache reuse.

        Args:
            request: Domain request subject to this service's configured ceiling.

        Raises:
            ContractError: Request is malformed or exceeds the runtime ceiling.
        """
        if type(request) is not InferenceRequest:
            raise ContractError("Service requires an InferenceRequest.")
        request.__post_init__()
        if len(request.text) > self._config.max_text_characters:
            raise ContractError("Text exceeds the configured runtime ceiling.")
