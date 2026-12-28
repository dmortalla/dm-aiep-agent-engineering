# Module 10 — Deployment and Production AI Systems

![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![pytest](https://img.shields.io/badge/tests-pytest-brightgreen)
![Ruff](https://img.shields.io/badge/code%20quality-Ruff-brightgreen)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![Docker](https://img.shields.io/badge/container-Docker-2496ED)
![Azure Container Apps](https://img.shields.io/badge/cloud-Azure%20Container%20Apps-0078D4)
![Azure Monitor](https://img.shields.io/badge/telemetry-Azure%20Monitor-0078D4)
![GitHub Actions](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF)
![OpenAI SDK](https://img.shields.io/badge/SDK-OpenAI-412991)
![Anthropic SDK](https://img.shields.io/badge/SDK-Anthropic-D97757)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B)

An enterprise AI deployment and operations system demonstrating scalable asynchronous processing, containerized cloud deployment, performance optimization, observability, operational reliability, and secure dual-mode AI execution.

## Executive Summary

**What.** Module 10 delivers an **Enterprise AI Performance & Operations Console** and a scalable AI backend designed to demonstrate how AI applications can be deployed, monitored, scaled, and managed reliably.

**How.** A FastAPI service exposes a typed application boundary backed by bounded asynchronous workers, job queues, and TTL/LRU caching. Separate Docker images support Azure Container Apps deployment, while Azure Monitor receives structured operational telemetry. GitHub Actions provides fail-fast validation, and Streamlit provides an interactive operational demonstration.

**Why.** Businesses deploying AI systems need more than successful inference. They need predictable resource consumption, responsiveness under concurrent demand, visibility into failures, secure credential handling, controlled software releases, and practical recovery procedures.

**Proof.** The accepted project reconciles all four required topic groups, three hands-on labs, four named technologies, and two project deliverables. The latest full branding regression suite passed **1,415 automated tests**. A bounded Azure exercise completed **5,600 successful client requests**, measured **62 ms client p95 latency**, and demonstrated concurrent service on two replicas. Native cloud rollback and restoration, genuine OpenAI and Anthropic BYOK demonstrations, hosted application verification, and final milestone acceptance are recorded.

---

## Start Here / Reviewer Path

### Public reviewer path

Open the deployed Streamlit application:

**https://dm-aiep-agent-engineering-module-10.streamlit.app/**

Recommended review order:

1. **Offline deterministic** — select **Run cold + warm jobs**. Expect four words, `beta, alpha, gamma`, a cache miss followed by a cache hit.
2. **Operations** — inspect readiness, queues, caching, performance observations, telemetry, and operational documentation.
3. **Evidence & limits** — distinguish current console execution from recorded Azure deployment and performance exercises.
4. **Live BYOK** — optionally select OpenAI or Anthropic and supply your own key with explicit consent for the run.
5. **Reset** — clear inputs, results, credentials, and consent without initiating inference.

### Reviewer posture

The hosted console operates independently of Azure. Offline deterministic execution is the default and requires no provider key or paid inference.

Live BYOK is explicitly opt-in. Credentials provide provider connectivity, not infrastructure or application authority.

For operational procedures, begin with the [Production Operations Runbook](docs/OPERATIONS.md).

---

## Key Capabilities

| Capability | Implementation / evidence |
| --- | --- |
| AI service deployment | Typed FastAPI interface, HTTPS deployment, readiness and liveness checks |
| Asynchronous processing | Fixed workers, bounded job queues, deadlines, and controlled admission |
| Performance optimization | TTL/LRU caching and cold/warm execution observations |
| Containerization | Separate non-root API and reviewer Docker images |
| Horizontal scaling | Concurrent service on two Azure Container Apps replicas |
| Observability | Structured telemetry, correlation identifiers, latency measurements, and Azure Monitor receipts |
| Continuous integration | Fail-fast GitHub Actions validation and human-controlled release promotion |
| Operational governance | Deployment readiness, incident response, rollback strategies, and SLA/SLO considerations |
| Dual-mode AI execution | Deterministic default and explicit OpenAI/Anthropic Live BYOK |
| Interactive operations | Streamlit console with performance results, operational observations, and evidence navigation |

### Project requirements and coverage

| Topic group | Delivered |
| --- | --- |
| FastAPI, Docker, API deployment, and container orchestration | Typed service, separate containers, digest-bound Azure deployment |
| Async architectures, queues, caching, load balancing, and performance | Bounded workers, process-local cache, two-replica service, measured latency |
| CI/CD, monitoring, cost optimization, reliability, and security | Automated validation, correlated telemetry, execution bounds, least privilege |
| Deployment checklists, incident response, rollback, and SLA considerations | Operational registers, incident classification, executed rollback/restoration, documented SLOs |

### Hands-on labs

| Lab | Verified outcome |
| --- | --- |
| Deploy an AI application using FastAPI | Azure HTTPS deployment with health checks and bounded rejection |
| Dockerize AI workflows | Non-root images, locked dependencies, native container acceptance |
| Build a scalable deployment pipeline | Hosted validation and human-gated image publication and promotion |

### Project deliverables

| Deliverable | Acceptance |
| --- | --- |
| Production-ready AI deployment (C-026) | Independently accepted within the exercised deterministic Azure deployment scope |
| Scalable AI backend system (C-027) | Independently accepted within the measured two-replica workload |

Load distribution (C-008) is independently accepted for the bounded Azure exercise.

See [final requirements reconciliation](docs/TRACEABILITY.md#final-release-reconciliation).

---

## Architecture

![Module 10 architecture](assets/architecture.png)

The system separates application execution, presentation, cloud deployment, telemetry, and infrastructure authority.

Core architectural responsibilities include:

- **FastAPI service** — typed deterministic HTTP inference boundary.
- **Application core** — framework-independent inference and execution logic.
- **Async workers and queue** — bounded concurrent processing.
- **TTL/LRU cache** — process-local reuse of eligible results.
- **Provider boundary** — deterministic runtime plus opt-in OpenAI and Anthropic SDK adapters.
- **Docker deployment units** — independently packaged API and reviewer applications.
- **Azure Container Apps** — digest-bound cloud deployment and horizontal scaling.
- **Azure Monitor** — correlated operational telemetry for the Azure deployment.
- **GitHub Actions** — validation, without autonomous infrastructure mutation.
- **Streamlit** — standalone operational presentation and demonstration.

The hosted Streamlit application invokes the application service in its own process. It does not depend on the Azure API.

See the [frozen architecture](docs/ARCHITECTURE.md) and [architecture decision records](docs/adr/).

---

## Technology Stack

| Area | Technology |
| --- | --- |
| Language and environment | Python 3.12, uv, locked dependencies |
| HTTP service | FastAPI, Uvicorn |
| Asynchronous processing | Python asyncio, bounded workers and queues |
| Caching | Process-local TTL/LRU cache |
| Containerization | Docker |
| Cloud orchestration | Azure Container Apps |
| Image registry | Azure Container Registry |
| Cloud observability | Azure Monitor |
| Live inference | OpenAI SDK, Anthropic SDK |
| Continuous integration | GitHub Actions |
| Interactive console | Streamlit |
| Quality gates | Ruff, pytest, compileall, native container acceptance |

---

## Production-Grade Engineering

### Bounded execution and scalability

Application-owned limits govern queue admission, worker concurrency, execution deadlines, cache behavior, and resource consumption.

Horizontal scaling and concurrent request distribution were demonstrated on two Azure replicas. The queue and cache remain process-local rather than distributed or durable.

### Reliability and release integrity

The deployment process uses locked dependencies, tested container artifacts, immutable image digests, health checks, structured failures, and revision-aware rollback.

GitHub Actions validates the project. Consequential cloud deployments and recovery operations remain under explicit human authority.

### Observability

Structured operational events describe execution, correlation, latency, failures, cache activity, and queue behavior.

Azure Monitor evidence is associated with the exercised cloud deployment. The standalone Streamlit console displays local application observations rather than asserting current Azure telemetry.

### Dual-mode provider execution

Offline deterministic execution requires no provider credentials.

Live BYOK supports explicit OpenAI and Anthropic inference with a masked key, per-run charge consent, fixed provider endpoints, allowlisted models, bounded requests, validated output, and no automatic retries or fallback.

### Production operations and governance

The [Production Operations Runbook](docs/OPERATIONS.md) is the principal operational engineering document.

| Operational artifact | Purpose |
| --- | --- |
| [Deployment Readiness Checklist](docs/OPERATIONS.md#1-deployment-readiness-checklist-c-015) | Eight deployment acceptance gates |
| [Incident Response Runbook](docs/OPERATIONS.md#2-incident-response-c-016) | Five operational incident scenarios and diagnostic guidance |
| [Rollback & Recovery Strategies](docs/OPERATIONS.md#3-rollback-validation-c-017) | Verified image rollback and service restoration |
| [SLA/SLO Considerations](docs/OPERATIONS.md#4-slo-register-c-018-and-cost-register-c-012-share) | Service objectives, performance measurements, and operational boundaries |

**[Explore the complete Production Operations Runbook](docs/OPERATIONS.md).**

---

## Security and Trust Boundaries

- External input and model output are treated as untrusted data.
- Model output cannot authorize deployment, scaling, recovery, or other privileged operations.
- Provider credentials are not persisted, cached, or logged by application code.
- Live execution requires explicit per-run consent.
- Provider calls, response sizes, deadlines, and concurrency are bounded.
- Container images run without embedded credentials and use non-root execution.
- The exercised Azure deployment uses restricted HTTPS ingress and managed identity for registry access.
- Hosted evidence controls prevent arbitrary server-file access.
- The unauthenticated FastAPI boundary remains deterministic-only and does not accept provider keys.

Live credentials transit the hosted console's server and temporarily exist in process memory. Immediate cryptographic erasure is not claimed.

See [LIVE BYOK](docs/LIVE_BYOK.md) and [Azure deployment](docs/AZURE_DEPLOYMENT.md).

---

## Testing and Verification

| Recorded verification | Result |
| --- | --- |
| Latest full branding regression suite | 1,415 tests passed |
| Independent technical acceptance | 1,413 tests passed, including Docker acceptance |
| Ruff and compileall | PASS |
| Azure native acceptance | 8 of 8 checks passed |
| Successful client requests | 5,600 |
| Client-observed p95 latency | 62 ms |
| Concurrently serving Azure replicas | 2 |
| Successful logged completions by replica | 3,333 and 2,155 |
| Cloud rollback and restoration | 8 of 8 native checks passed at each stage |
| Hosted application and branding | Verified |
| Final milestone acceptance | Complete |

These are recorded engineering results, not a fresh test run performed during documentation harmonization.

### Accepted live-provider evidence

The human operator successfully exercised both supported providers through the hosted console on published revision `3a4a31f`.

| Provider | Model | Execution evidence |
| --- | --- | --- |
| OpenAI | `gpt-6-luna` | One genuine provider call, followed by a warm cache hit |
| Anthropic | `claude-haiku-5-5` | One genuine provider call, followed by a warm cache hit |

Automated provider regression tests use test doubles rather than paid inference.

### Verified deployment

The deterministic Azure deployment was exercised on December 4, 2026, from source revision `3a4a31f`. The workload demonstrated horizontal scaling, real request distribution, and correlated Azure Monitor telemetry.

The December 3 rollback and restoration exercise used earlier accepted images and passed native verification at both stages.

The standalone Streamlit deployment, subsequent branding, and final application release were verified separately. The Azure results do not certify later dependency versions.

---

## Run Locally

Install Python 3.12 and uv. From `module-10/`, launch the reviewer console:

```powershell
uv run --locked --group reviewer python -m streamlit run ui/app.py
```

Launch the deterministic FastAPI service:

```powershell
uv run --locked python -m uvicorn module10_ai.api:create_app --factory --host 127.0.0.1 --port 8000
```

Run the quality gates in fail-fast order:

```powershell
uv run --locked --group reviewer python -m ruff check .
uv run --locked --group reviewer python -m pytest
uv run --locked --group reviewer python -m compileall -q src tests scripts ui
```

Normal offline operation requires no provider key. Use synthetic, non-sensitive inputs when exploring the console.

---

## Documentation / Deep Dives

| Document | Contents |
| --- | --- |
| [OPERATIONS.md](docs/OPERATIONS.md) | Principal operational runbook: deployment readiness, incident response, rollback, SLA/SLO and cost governance |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | System design, deployment units, authority boundaries, and architectural invariants |
| [REQUIREMENTS.md](docs/REQUIREMENTS.md) | Authoritative project requirements and engineering additions |
| [TRACEABILITY.md](docs/TRACEABILITY.md) | Requirements, implementation evidence, and final release reconciliation |
| [AZURE_DEPLOYMENT.md](docs/AZURE_DEPLOYMENT.md) | Cloud configuration, deployment, verification, and operational procedures |
| [CI_CD.md](docs/CI_CD.md) | Validation pipeline and release controls |
| [LIVE_BYOK.md](docs/LIVE_BYOK.md) | Provider integration, credential handling, cost boundaries, and live evidence |
| [RECOVERY_GRANTS.md](docs/RECOVERY_GRANTS.md) | Recovery authorization design and implementation boundaries |
| [DEFINITION_OF_DONE.md](docs/DEFINITION_OF_DONE.md) | Engineering and milestone acceptance criteria |
| [STORIES.md](docs/STORIES.md) | Engineering implementation sequence |
| [IMPLEMENTATION_HISTORY.md](docs/IMPLEMENTATION_HISTORY.md) | Preserved story-by-story implementation history |
| [Architecture decision records](docs/adr/) | Accepted architectural decisions |
| [Portfolio README](../README.md) | Overall engineering portfolio and roadmap |

---

## Evidence and Limitations

| Area | Established | Limitation |
| --- | --- | --- |
| Performance | 5,600 successful client requests and 62 ms p95 | Bounded workload, not a commercial SLA or capacity guarantee |
| Load distribution | Concurrent service on two replicas | No claim of unlimited scalability |
| Telemetry | 5,488 successful logged completions | The 112-entry discrepancy against client successes remains unexplained |
| Queue and cache | Bounded process-local execution | Not distributed or durable |
| Azure deployment | Native acceptance of the exercised deterministic release | Later dependency versions were not deployed to Azure |
| FastAPI security | Deterministic-only, restricted cloud ingress | No public authenticated API service |
| Live BYOK | Genuine OpenAI and Anthropic demonstrations | No universal provider or model compatibility claim |
| Recovery authority | RE-001 structural validation and RE-008 trust boundary | RE-002 through RE-007 explicitly deferred, unimplemented, and unsatisfied |

### Azure disposition and cost

The human operator approved **controlled retention** rather than teardown of the six Azure resources.

At the last recorded observation, the reviewer application was stopped and the API had zero replicas. Authorized traffic can start the scaled-to-zero API.

The recorded registry baseline estimate is approximately USD 5 per month, subject to actual billing and applicable usage charges. This historical estimate is not a guaranteed current price.

The hosted Streamlit application remains independent of those Azure resources.

Module 10 is **complete and published**. Engineering acceptance, deployment verification, genuine Live BYOK demonstrations, portfolio documentation, LinkedIn publication, and final human milestone acceptance are complete.

For the broader progression from harness engineering through reliability, MCP infrastructure, multimodal systems, and production deployment, see the [Repo 2 portfolio README](../README.md).

---

Developed from Techademy AI Engineering Program requirements with independent architecture, implementation, production-grade engineering enhancements, security controls, testing, and deployment verification.
