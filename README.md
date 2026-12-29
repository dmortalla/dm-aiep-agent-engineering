![Portfolio brand header](module-10/ui/assets/brand-header.png)

# Agentic AI Engineering Program — Agent Engineering

![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![pytest](https://img.shields.io/badge/tests-pytest-brightgreen)
![Ruff](https://img.shields.io/badge/code%20quality-Ruff-brightgreen)
![Pydantic](https://img.shields.io/badge/validation-Pydantic-blueviolet)

![OpenAI](https://img.shields.io/badge/LLM-OpenAI-412991)
![Gemini](https://img.shields.io/badge/LLM-Gemini-4285F4)
![Google ADK](https://img.shields.io/badge/Agents-Google%20ADK-4285F4)
![MCP](https://img.shields.io/badge/Protocol-MCP-6C5CE7)

![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B)

![Techademy](https://img.shields.io/badge/Techademy-AI%20Engineering%20Program-informational)

**Portfolio stage 2 of 3:** [Foundations (Modules 1–6)](https://github.com/dmortalla/dm-aiep-modules) → **[Agent Engineering (Modules 6.5–10)](https://github.com/dmortalla/dm-aiep-agent-engineering) — you are here** → [Enterprise Agentic Systems (Module 11)](https://github.com/dmortalla/dm-aiep-agentic-systems)

## Executive Summary

- **What:** Agent-engineering systems for Modules 6.5–10: harness engineering, reliability and safety, MCP interoperability, multimodal and voice AI, and deployment.
- **How:** Architecture-first modules with typed boundaries, application-owned authorization, automated tests and Streamlit reviewer applications.
- **Why:** An AI agent is only useful to a business if its actions can be controlled, observed, recovered and deployed. This stage addresses those concerns.
- **Proof:** Each module section below records its verification evidence, reviewer application and boundaries.
- **Status:** All five modules are complete. No provider-level or commercial production-readiness claim is made, and module-specific partial and deferred requirements still apply.

Production-grade agent-engineering systems covering Modules 6.5–10 of the Techademy AI Engineering program.

This repository is standalone from the earlier program repository. Each module is independently source-faithful and isolated from the other modules while following a shared production-grade engineering standard.

## Engineering approach

The systems in this repository are built using an architecture-first, AI-assisted engineering workflow. Requirements and architecture are established before implementation, and material capabilities are validated through automated quality gates, adversarial review, security testing, independent acceptance, deployment verification, and human validation.

Engineering standards include:

- source-faithful requirements and explicit traceability from requirements through implementation and evidence;
- production-grade architecture with typed interfaces, intentional failure handling, reliability controls, and maintainable boundaries;
- security by design, including least-authority controls, untrusted-input boundaries, secrets protection, and prompt-injection defenses where applicable;
- fail-fast linting, automated tests, compilation checks, integration and acceptance testing, and bounded repair workflows;
- reviewer-visible evidence of working functionality rather than unsupported implementation claims;
- independently reviewable Git history, documentation, acceptance evidence, and release discipline;
- runnable Streamlit presentation layers that expose real system behavior while keeping authoritative business logic outside the UI; and
- verified deployment before a module is considered complete.

AI coding agents are used as engineering tools within this controlled process. Generated or agent-authored implementation is not accepted solely because it runs: it remains subject to the same architecture, security, testing, evidence, and human-acceptance requirements.

## Engineering Roadmap

| Module | Topic | Status |
| --- | --- | --- |
| 6.5 | Harness Engineering | ✅ Complete |
| 7 | Reliability, Safety and Observability | ✅ Complete |
| 8 | MCP and Modern AI Infrastructure | ✅ Complete |
| 9 | Multimodal and Voice AI Systems | ✅ Complete |
| 10 | Deployment and Production AI Systems | ✅ Complete |

Module development can proceed independently and out of numerical order. Consult each module's documentation for its authoritative implementation and acceptance state; completed modules also provide a deployed reviewer experience.

## Module 6.5 - Harness Engineering

Module 6.5 implements a harness-engineered agent runtime: an application that keeps end-to-end operational control and governance over an agent workflow from task decomposition through safe execution, state recovery, human oversight and cost governance. Model output is always treated as untrusted data; application-owned, typed policy retains every authority decision.

**Reviewer app:** https://dm-aiep-agent-engineering-module-06-5.streamlit.app/ — deterministic/no-key mode is the default; live-provider mode is explicit opt-in BYOK. Run locally with `streamlit run streamlit_app.py` from `module-06-5`.

### Architecture and control plane

A compiled LangGraph state graph owns the finite lifecycle (schedule → execute → complete or safe stop). Around it, separate application-owned services form the control plane: `planning.py` (decomposition, dependencies, priority scheduling), `context.py`/`memory.py` (prompt construction, token budgets, compression, sliding window, memory routing), `capabilities.py`/`permissions.py`/`execution.py` (discovery and selection kept strictly separate from authorization; per-attempt reauthorized, bounded tool execution), `providers.py`/`vendor_providers.py` (provider-neutral contracts with optional live-provider adapters), `persistence.py`/`recovery.py`/`effects.py` (SQLite checkpoints, crash recovery, committed-effect tracking with no replay), the approval family (`approvals.py`, `approval_persistence.py`, `approval_lifecycle.py`), and `observability.py`/`telemetry_projections.py`/`cost_governance.py`/`latency.py` (structured events, anomaly advisory signals, token/cost accounting, latency cohorts against a frozen p95 SLO). Selection never confers authority: the capability registry returns metadata candidates only, and an independent authorizer decides.

### Implemented capabilities

- Deterministic task planning with dependency validation, priority execution, cycle rejection and bounded plan size.
- Context construction with explicit budgets, summarization compression, sliding-window strategy and memory routing.
- Capability registry, explicit permission scopes, blocklists, approval-required metadata and an application-level bounded tool executor (sandbox is application-level, not OS isolation).
- Bounded execution controls: exponential backoff, circuit breaker, graceful degradation, hard stops, workflow deadlines and an application-owned off-switch.
- Durable checkpointing, crash recovery, safe resume and idempotent re-entry without replaying committed effects.
- Confidence-thresholded human-approval gates with asynchronous suspension/resume, durable stores, exact-action bindings, override handling and audit trails.
- MCP SDK integration where discovery is inert until explicit trusted binding; denied and cancelled calls stay inert and unbound candidates never register.
- Structured observability with optional offline-boundary LangSmith/Langfuse projections, a strict disabled Helicone boundary, spend alerts, hard token budgets and latency SLO measurement.
- Golden-set evaluation and an exact-comparison regression harness with bounded guided CLI.
- Dual-mode provider operation: deterministic/no-key reviewer mode (the default) plus secure explicit opt-in BYOK/live mode with allowlisted providers and models (OpenAI `gpt-6-luna`, Anthropic `claude-haiku-5-5`), fixed application-owned bounds, and credentials that grant connectivity only, never authority. Server-side credentials may supplement BYOK but are disabled by default and must stay disabled on a public deployment unless a separate operator-spend control exists.
- A composed deterministic story board executing four disjoint governance segments — the core governed workflow, the MCP SDK transport, the durable approval lifecycle with its out-of-band consumption redline, and recovery after commit — without credentials or paid inference.

### Testing and evidence posture

2,063 automated tests (full module suite) plus Ruff and compileall pass in fail-fast order on the accepted final-integration candidate. Tests actively cover security, authority, recovery, failure, budget, latency, off-switch and secret-handling paths, including zero-external-attempt guarantees in reviewer paths. Evidence classes remain separate: `deterministic` and `local-integration` for reviewer labs; `adapter` for the runtime and genuine provider SDK adapters; `live_provider` only for independently accepted bounded live-provider records; and `deployment` for the separately recorded hosted deployment verification. The hosted OpenAI BYOK call remains `adapter`-class evidence and does not create or replace `live_provider` evidence; Anthropic was not exercised through the hosted app. Provider-level production readiness remains not claimed.

### Boundaries and exact status

- No live OpenAI/Anthropic provider verification beyond the single bounded, independently accepted Story 13 exercise per provider (not an SLA, billing or deployment validation); no hosted LangSmith/Langfuse; no live Helicone routing; no live Mem0 service.
- Fixture monetary values are not provider prices; local latency cohorts are not production certification.
- No genuine production identity/authentication claim; approval identities are simulated fixtures.
- No provider-level production-readiness claim: provider adapters are verified only at their accepted boundaries. One bounded live exercise per provider (`gpt-6-luna`, `claude-haiku-5-5`; one attempt, no retries) was independently accepted on 2026-10-27 as `live_provider` evidence under ENG-008 (ADR 002). Separately, hosted deployment verification was recorded on 2026-10-30: the public Streamlit deployment started successfully and one bounded explicit OpenAI BYOK call completed through the governed path. That hosted call remains `adapter`-class evidence within the separate `deployment` record; it is not new `live_provider` evidence. Anthropic was not exercised through the hosted app. No SLA, billing certification, scale readiness, universal provider validation, or provider-level production-readiness claim is made.
- State: ✅ Complete. Stories 1-13 are implemented and independently accepted; Story 12 Slice 1 was accepted at `1666e99`, Story 12 Slice 2 release reconciliation at `d4d2fd0`, reviewer-UI reconciliation at `7ce1bd8`, and the accepted Module 6.5 filesystem state was integrated at `eedb143`. ENG-008 live-provider evidence, secure explicit opt-in BYOK/live mode, Deployment verification of the hosted Streamlit app, final root-documentation reconciliation, controlled publication to `main`, and the recruiter-facing LinkedIn closeout are complete. Evidence-class boundaries and provider-level production-readiness non-claims remain unchanged.

See [Module 6.5](module-06-5/docs/RELEASE_READINESS.md) and [Traceability](module-06-5/docs/TRACEABILITY.md) for exact requirement-to-implementation evidence and the full release non-claims record.

---

## Module 7 - Reliability, Safety and Observability

Module 7 implements an application-controlled reliability, safety, observability and evaluation system with a guided Streamlit reviewer console. Application code owns authorization, safety, retries, budgets, idempotency and evidence classification. Langfuse, LangSmith, Helicone and Guardrails AI sit behind application-owned adapters, and none of them can grant application authority.

**Reviewer app:** https://dm-aiep-agent-engineering-module-07.streamlit.app — deterministic/no-key mode is the default; hosted acceptance passed on 2026-12-04. [Published source](https://github.com/dmortalla/dm-aiep-agent-engineering/tree/main/module-07). Run locally from `module-07`:

```text
cd module-07
uv run streamlit run streamlit_app.py
```

### Implemented capabilities

- Application-owned authorization and safety boundaries, including local Guardrails AI validation, untrusted-content separation, heuristic prompt-injection inspection and rejection of forged authority.
- Bounded reliability controls for retries, timeouts, fallback, execution budgets and idempotency within in-process boundaries.
- Minimized, normalized telemetry with correlation identifiers.
- Deterministic evaluation, benchmarking, regression comparison and a human-review-only improvement cycle.
- A fixed S01-S20 simulated failure-recovery laboratory.
- Langfuse, LangSmith and Helicone adapters with explicit evidence classes.
- Deterministic no-key reviewer mode (the default) and an opt-in bounded BYOK check that uses only the visitor's own OpenAI key, with no operator-funded fallback.
- A read-only view of accepted historical vendor evidence from a bundled, digest-pinned asset. Operator-funded vendor verification is refused for browser sessions.

### Testing and evidence posture

The accepted engineering candidate and its dependency-remediated release passed Ruff, 939 offline tests (three opt-in live cases deselected) and compileall. All 17 advisories identified in the dependency review were addressed in the accepted lockfile; this is a dated result, not a claim that no vulnerability exists. Deterministic fixtures, simulated failures and mocked provider contracts remain local evidence and are never promoted to live evidence. All 8/8 hosted operational criteria (D1-D8) and formal personal acceptance passed, with 55/55 deterministic evaluator checks and 20/20 failure-recovery scenarios observed on the hosted app; no new real-provider execution was part of that verification. A later presentation-only branding release was verified with focused tests and hosted checks, not a repeat of the full suite, and accepted by the owner.

Live vendor evidence is **historical**; viewing it makes no vendor or model request.

| Vendor | Live acceptance | Basis |
| --- | --- | --- |
| Langfuse | Accepted (Step 294) | `live_vendor`, directly recorded |
| LangSmith | Executed at Step 298 (runner verdict `NOT_CONFIRMED`), formally accepted at Step 299 | `live_vendor`, derived from the recorded execution |
| Helicone | Deferred by human approval because of external vendor availability | None; adapter and contract tests only |

### Boundaries and exact status

- **Module status: ✅ Complete.** The release is published and accepted on the hosted app, the branded application is accepted by the owner, documentation is published, and LinkedIn publication is confirmed by the owner (not independently URL-verified).
- No visitor authentication or cross-session rate limiting; prompt-injection detection is heuristic.
- Intermittent Story 8 S19/S20 lifecycle behavior remains a recorded qualification.
- The hosting platform upgrades some packages, so the hosted environment is not byte-identical to local development.
- Local and hosted checks are not production availability, latency, security or cost certification.

See [Module 7](module-07/README.md), [user guide](module-07/docs/USER_GUIDE.md), [architecture](module-07/docs/ARCHITECTURE.md), [traceability](module-07/docs/TRACEABILITY.md), [deployment runbook](module-07/docs/DEPLOYMENT.md) and [project status](module-07/docs/PROJECT_STATUS.md) for exact implementation evidence and residual boundaries.

---

## Module 8 - MCP & Modern AI Infrastructure

Module 8 implements a standalone enterprise MCP capability plane in which OpenAI Agents SDK and Google ADK consumers interoperate with shared, application-controlled MCP capabilities. Application policy - not model output - retains authority.

**Reviewer app:** https://dm-aiep-module-08.streamlit.app

### Implemented capabilities

- MCP server and Streamable HTTP client integration over application-owned capabilities.
- Shared capability discovery and invocation across OpenAI Agents SDK and Google ADK.
- Independent application authorization and capability-policy enforcement.
- Deterministic reviewer mode requiring no API key and making zero external model calls.
- Explicit opt-in BYOK live-provider mode with bounded calls, tool use, tokens, stage deadlines, and run lifetime.
- Strict separation of discovery, capability exposure, and per-call authorization.
- Typed workflow envelopes, identity correlation, bounded execution, safe failure paths, and accurate evidence classification.
- Streamlit reviewer console demonstrating MCP discovery and interoperable multi-SDK workflows.

Verified Streamlit Cloud deployment discovered **3 MCP capabilities** and completed **3 interoperable workflow stages: OpenAI SDK -> Google ADK -> OpenAI SDK, with zero model calls** in the deterministic reviewer path. The allowed customer read completed through the MCP capability boundary.

Deployment verification also established `GOOGLE_API_USE_CLIENT_CERTIFICATE=false` as the accepted credential-free configuration preventing an unnecessary Google client-certificate/ambient-credential probe during bounded MCP discovery.

The reviewer services are integration and demonstration surfaces; they are not represented as an authenticated multi-host public MCP service or as production availability/performance certification.

Run locally:

```text
cd module-08
uv run streamlit run src/mcp_enterprise_integration/console.py
```

See [Module 8](module-08/README.md) for implementation, security, evidence, deployment, and live-provider boundaries.

---

## Module 9 - Multimodal & Voice AI Systems

Module 9 implements a production-grade reviewer-facing multimodal and voice AI platform spanning vision, documents, audio, cross-modal reasoning, voice orchestration, and genuine WebSocket streaming. Authoritative application logic remains outside the Streamlit presentation layer.

**Reviewer app:** https://dm-aiep-agent-engineering-module-09.streamlit.app

### Implemented capabilities

- Text, image, document, and audio workflows with bounded validated inputs and explicit provenance.
- Local image measurement and document extraction kept distinct from model-derived interpretation.
- Cross-modal reasoning over normalized observations with cited findings and untrusted-output boundaries.
- Voice orchestration through STT, bounded conversational state, reasoning, and TTS interfaces.
- Genuine loopback WebSocket streaming with incremental events, multi-turn interaction, cancellation, deadlines, and latency evidence.
- Deterministic no-key reviewer mode with zero provider spend.
- Explicit opt-in BYOK live mode with ephemeral credentials, bounded provider operations, and no silent fallback.
- Security controls for prompt-injection containment, malformed and oversized inputs, secret redaction, resource bounds, timeout/cancellation, and evidence integrity.

Production acceptance included **827 automated tests**, Ruff, compileall, integrated adversarial checks, and deployed reviewer verification. Deterministic multimodal, voice, browser-microphone, document/vision, WebSocket, cancellation, and opt-in live BYOK vision paths were exercised.

Five source requirements retain explicit partial status rather than being overstated: broader audio-format processing, semantic document understanding, genuine partial transcription, production latency/SLO evidence, and deployed live spoken interaction. The loopback WebSocket reviewer gateway is not represented as an authenticated TLS-protected public service.

Run locally:

```text
cd module-09
uv run streamlit run streamlit_app.py
```

See [Module 9](module-09/README.md) and [Release Readiness](module-09/docs/RELEASE_READINESS.md) for exact implementation evidence, requirement status, and residual boundaries.

---

## Module 10 - Deployment and Production AI Systems

Module 10 implements a deployable and scalable AI backend: bounded asynchronous execution with a queue and cache, a FastAPI boundary, Docker images, fail-fast GitHub Actions validation, an Azure Container Apps deployment with Azure Monitor telemetry, operational runbooks and a Streamlit reviewer console with offline and bring-your-own-key live modes.

**Reviewer app:** https://dm-aiep-agent-engineering-module-10.streamlit.app/ — offline deterministic mode is the default. The hosted console is standalone and does not call the Azure deployment.

### Verified results and boundaries

- All course topic groups, three hands-on labs and four required technologies (FastAPI, Docker, Azure Container Apps, Azure Monitor) are reconciled. Load balancing, the production-ready deployment deliverable and the scalable backend deliverable are independently accepted within their exercised boundaries.
- 1,413 automated tests passed on the accepted technical candidate.
- Bounded Azure exercise: 5,600 successful client requests, 62 ms p95, concurrent service on two replicas (3,333 and 2,155 logged completions). A 112-entry logging difference is unexplained.
- Rollback and restoration were deployed and verified on Azure. Genuine hosted OpenAI and Anthropic BYOK exercises were completed.
- Queue and cache are process-local. No SLA, telemetry-completeness or commercial production-readiness claim is made. The Azure evidence applies to an earlier revision than the current console release.
- Azure resources are under controlled retention with the applications suspended; the registry estimate is about USD 5 per month, subject to actual billing and usage. Recovery requirements RE-002 through RE-007 are deferred and unimplemented.

- **Module status: ✅ Complete (2026-12-05).** Academic and engineering acceptance, hosted application verification, professional branding, operational documentation publication and final human milestone acceptance are complete. LinkedIn publication is confirmed by the owner (not independently URL-verified). The branding release passed 1,415 automated tests; the subsequent documentation and navigation enhancement passed 166 focused regression tests. Existing evidence boundaries remain unchanged.

See [Module 10](module-10/README.md), [architecture](module-10/docs/ARCHITECTURE.md), [traceability](module-10/docs/TRACEABILITY.md) and [operations](module-10/docs/OPERATIONS.md).

---
## Provenance

Developed from Techademy AI Engineering program requirements, with independent implementation, engineering enhancements, security hardening, testing, and deployment.

The educational requirements establish the source objectives and constraints; the architecture, implementation, production-grade enhancements, verification, deployment, and supporting engineering evidence in this repository are independently developed.
