# Module 10 Architecture

## Purpose

Module 10 implements a production-grade AI deployment system that demonstrates deployment, scaling, observability, reliability, security, cost control, and production operations.

The authoritative course source requires FastAPI, Docker, Azure Container Apps, Azure Monitor, asynchronous architectures, queue systems, caching, load balancing, performance optimisation, CI/CD, monitoring, cost optimisation, reliability engineering, security, deployment checklists, incident response, rollback strategies, and SLA considerations.

## Architecture Freeze

The approved Module 10 architecture is frozen before feature implementation. Structural changes require an explicit architecture decision rather than incidental refactoring.

## System Flow

![Module 10 architecture](../assets/architecture.png)

```mermaid
flowchart TD
    subgraph SC[Standalone Streamlit console - hosted or local]
        UI[Streamlit presentation: Offline or Live BYOK]
    end
    subgraph API[FastAPI Docker unit - deterministic only]
        F[HTTP boundary and validation]
    end
    UI --> APP
    F --> APP
    subgraph APP[Application core, in process]
        Q[Bounded async queue and fixed workers] --> C[TTL/LRU cache]
        C -- miss --> S[InferenceService]
        S --> D[Deterministic runtime]
        S -. console opt-in only .-> L[Live runtime: OpenAI or Anthropic]
        T[Provider-neutral telemetry]
    end
    G[GitHub Actions validation, no deployment] --> I[Tested Docker image]
    I -- operator publishes by digest --> R[Azure Container Registry]
    R --> ACA[Azure Container Apps: API and reviewer, now suspended]
    ACA -- container logs --> M[Azure Monitor]
```

The hosted console and the Azure deployment are separate deployment units. The
console calls the application core in its own process and never calls the Azure
API. The Azure applications are suspended under controlled retention.

The Streamlit console invokes the accepted application interfaces directly
(Story 10.7/10.9 M3 reviewer adapter); it does not query a running HTTP
container. Azure Monitor receives the application's bounded JSON telemetry
only in the deployed Container Apps unit, verified point-in-time by the M2
acceptance; local console evidence remains provider-neutral. The approved
S11-C01 amendment adds the separate Reviewer Console Unit: a second
deployment unit built from `Dockerfile.reviewer` that hosts the SAME
accepted console application with hosted-mode server-path evidence access
disabled; it reuses the existing environment, registry, workspace and
registry-scoped pull identity, adds no privilege, and is reachable only
through the same restricted reviewer /32 HTTPS ingress. No other accepted
architectural decision changed.

1. Module 10 is standalone and must not depend on or modify another module.
2. FastAPI is the production service boundary.
3. Streamlit is the unified reviewer-facing presentation and demonstration layer; authoritative business logic remains outside the UI.
4. Every material capability must produce reviewer-visible working results and appropriate execution evidence.
5. Deterministic no-key execution is the default reviewer path.
6. Optional live AI execution must be explicit opt-in and must not persist or expose user-supplied secrets.
7. Deterministic, local-runtime, and live-cloud evidence are classified separately and accurately.
8. External input and model output are untrusted until validated.
9. LLM output cannot directly authorize deployment, rollback, scaling, infrastructure mutation, or other privileged behavior.
10. Asynchronous work is bounded by explicit concurrency, queue, timeout, and retry controls.
11. Cache behavior is explicit, bounded, and independent from authoritative inference logic.
12. Docker is the production deployment unit and must run without embedded credentials.
13. Azure Container Apps is the production orchestration target.
14. Azure Monitor is the production monitoring target.
15. Production behavior includes health checks, structured failures, graceful degradation, and revision-aware rollback.
16. Observability must cover correlation identifiers, latency, failures, cache behavior, queue behavior, and AI execution timing without leaking secrets.
17. Security, reliability, interoperability, authorization, protocol, and business behavior are verified primarily by maintainable Python tests and reviewer-visible evidence.
18. Native quality gates run fail-fast: Ruff, pytest, compileall, then project-native integration and acceptance tests.
19. Safe deterministic repairs may be automated; unsafe fixes, weakened tests, and weakened quality rules are prohibited.
20. Cloud resources are created only when live-cloud evidence materially requires them and must have explicit cost boundaries and teardown procedures.
21. SLA and production-performance claims must be labeled measured, proposed, or illustrative according to the evidence available.
22. Public Python interfaces use type hints and appropriate Google-style docstrings.
23. Exception handling belongs at genuine failure boundaries and must preserve actionable context.

Live BYOK (E-006, ADR-003) runs from the console through the same application
service, queue, cache and telemetry; the HTTP API stays deterministic-only. See
[LIVE_BYOK.md](LIVE_BYOK.md).

## Reviewer Experience

A reviewer must be able to exercise real system capabilities through Streamlit, observe actual backend results, distinguish deterministic evidence from live evidence, and understand the operational state without reading source code first.

## Production Evidence

The module is not complete merely because its architecture exists. The production-ready deployment and scalable backend deliverables require executable and observable evidence.

## Recovery Authorization Architecture (planned R0)

Story 10.9 adds a planned recovery-authorization pipeline subject to the same
freeze principle: its stages are documented as a design plan and are not
implemented beyond the accepted offline structural validator.

- `src/module10_ai/recovery_authorization.py` performs offline structural
  validation of the Step 73 signed recovery grant (23 signed payload fields,
  `taie.module10.recovery-grant.v1`, action
  `restore_azure_container_app_scale`, issuer key id
  `TAIE-M10-Recovery-Grant-Issuer-v1`, `rsa-pss-sha256` envelope schema,
  RSA-3072 signature byte shape, canonical byte-preserving transport).
- Structural validation is not cryptographic authentication, human approval,
  replay prevention or recovery authorization; the authority chain remains
  fail-closed:
  structurally valid ≠ authenticated ≠ approved ≠ executable ≠ verified.
- The recovery trust boundary (non-exportable RSA-3072 issuer identity in
  protected Windows key storage, protected public trust-anchor location,
  distinct recovery identity, least-privilege recovery account) belongs to the
  operator's Windows environment and is out of reach for Module 10 code;
  implementation stages may only consume narrow explicitly authorized
  service surfaces (public-key verification; a separate mutation call family
  under fresh human authorization).
- Planned stages R1-R6 (trust-anchor loader/verifier, approval store,
  durable replay prevention, recovery planner, bounded executor, reviewer
  close-out) are recorded in `docs/RECOVERY_GRANTS.md`; the explicitly
  unresolved policy decisions remain standing human decisions documented in
  the Story 10.9 record (`docs/STORY_10_9.md`, "R0 recovery-grants
  architecture baseline" section). None is implemented, and operational
  activation remains conditional on separate human authorization.
- This plan does not modify the approved AI deployment architecture, the
  Azure read-only verifier boundary, the reviewer evidence model, or any
  module-isolation rule.
