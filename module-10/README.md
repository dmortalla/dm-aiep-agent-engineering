# Module 10: Deployment and Production AI Systems

![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![Docker](https://img.shields.io/badge/container-Docker-2496ED)
![Azure Container Apps](https://img.shields.io/badge/cloud-Azure%20Container%20Apps-0078D4)
![Azure Monitor](https://img.shields.io/badge/telemetry-Azure%20Monitor-0078D4)
![GitHub Actions](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B)

Enterprise AI Performance & Operations Console: a standalone AI service that executes
bounded asynchronous work through a queue and cache, exposes a FastAPI boundary, ships
as Docker images, was deployed and load-exercised on Azure Container Apps, and has a
hosted reviewer console with offline and bring-your-own-key live modes.

Course objective: teach learners how to deploy, scale and manage production-grade AI systems.

**Reviewer app:** https://dm-aiep-agent-engineering-module-10.streamlit.app/

![Module 10 architecture](assets/architecture.png)

The hosted console is a standalone application. It runs the application service in its
own process and has no connection to the Azure resources, whose applications are
suspended. Diagram source and boundaries: [Architecture](docs/ARCHITECTURE.md).

## Reviewer path

1. Keep **Offline deterministic** and select **Run cold + warm jobs**. Expect 4 words,
   `beta, alpha, gamma`, a cache miss and then a cache hit. No key and no AI-provider charge.
2. Open **Operations** for the queue, cache, readiness and telemetry observations.
3. Open **Evidence & limits** for the recorded hosted and Azure exercises.
4. Optional: **Live BYOK** makes one billed call with your own OpenAI or Anthropic key
   after explicit consent. See [LIVE BYOK](docs/LIVE_BYOK.md).
5. **Reset** clears inputs, results, key and consent without running anything.

## Course coverage

| Topic group | Delivered |
|---|---|
| FastAPI for AI systems, Docker, API deployment, container orchestration | Typed bounded FastAPI service, separate API and reviewer images, digest-bound Azure Container Apps deployment |
| Async architectures, queues, caching, load balancing, performance | Fixed workers and bounded queue, TTL/LRU cache, concurrent service on two replicas, measured client latency |
| CI/CD for AI, monitoring pipelines, cost optimisation, reliability, security | Fail-fast GitHub Actions validation, structured telemetry and Azure Monitor receipt, resource and spend bounds, fail-closed contracts and least privilege |
| Deployment checklists, incident response, rollback, SLA considerations | Validated operational registers, incident classification, executed rollback and restoration, labeled SLO register |

| Hands-on lab | Result |
|---|---|
| Deploy an AI application using FastAPI | Deployed to Azure over HTTPS with health checks and bounded rejection |
| Dockerize AI workflows | Non-root, locked, native container acceptance |
| Build a scalable deployment pipeline | Hosted validation workflow plus human-gated image publication and promotion |

Required technologies, all exercised: **FastAPI, Docker, Azure Container Apps, Azure Monitor.**

| Deliverable | Acceptance |
|---|---|
| Production-ready AI deployment (C-026) | Independently accepted for the exercised deterministic API deployment, configuration and time window |
| Scalable AI backend system (C-027) | Independently accepted for the bounded Azure exercise; queue and cache are per process |

Load balancing (C-008) is independently accepted for the same two-replica exercise.
Requirement-by-requirement detail:
[final release reconciliation](docs/TRACEABILITY.md#final-release-reconciliation).

## Production Operations & Governance

This project includes executable operational validation tools
and documented procedures for managing production-grade AI systems.

| Operational artifact | Purpose |
|---|---|
| [Deployment Readiness Checklist](docs/OPERATIONS.md#1-deployment-readiness-checklist-c-015) | Eight deployment acceptance gates |
| [Incident Response Runbook](docs/OPERATIONS.md#2-incident-response-c-016) | Five operational incident scenarios and diagnostic guidance |
| [Rollback & Recovery Strategies](docs/OPERATIONS.md#3-rollback-validation-c-017) | Verified image rollback and service restoration |
| [SLA/SLO Considerations](docs/OPERATIONS.md#4-slo-register-c-018-and-cost-register-c-012-share) | Service-level objectives and performance measurement |

**[Explore the complete operational runbook](docs/OPERATIONS.md).**

## Verified results

- 1,413 automated tests passed on the accepted technical candidate, with Ruff,
  compileall and Docker acceptance.
- Azure exercise, December 4, 2026, source `3a4a31f`: native verifier 8/8; 5,600
  successful client requests; 62 ms client p95; two replicas logged 3,333 and 2,155
  successful completions.
- Rollback and restoration, December 3, 2026: each was deployed and passed the native
  verifier 8/8.
- Hosted LIVE BYOK, by the human operator on `3a4a31f`: one genuine OpenAI and one
  genuine Anthropic exercise, each one provider call followed by a warm cache hit.
- The human operator approved the visual design and accepted the application release.

## Limits

- The logs hold 5,488 successful completions against 5,600 client successes. The cause
  of the 112-entry difference is not established.
- Latency and scaling figures describe one bounded workload. They are no SLA, capacity
  or production-readiness certification.
- Queue and cache are process-local, not distributed or durable.
- The Azure evidence applies to `3a4a31f`. The later console release uses upgraded
  dependencies and was not deployed to Azure.
- The HTTP API is unauthenticated and deterministic-only; ingress was restricted to
  one address.
- Recovery requirements RE-002 through RE-007 are deferred, unimplemented and
  unsatisfied. RE-001 covers structural validation only; RE-008 keeps its trust boundary.

## Azure disposition and cost

The human operator chose **controlled retention** of the resource group and its six
resources instead of teardown. The applications are suspended: the reviewer app is
stopped and the API has zero replicas with a minimum of zero, so traffic from its
allowed address can still start it. The registry baseline is estimated at about USD 5
per month, subject to actual billing and applicable usage charges.

## Run locally

From `module-10/`:

```powershell
uv run --locked --group reviewer python -m streamlit run ui/app.py
```

FastAPI service:

```powershell
uv run --locked python -m uvicorn module10_ai.api:create_app --factory --host 127.0.0.1 --port 8000
```

Quality gates, fail-fast:

```powershell
uv run --locked --group reviewer python -m ruff check .
```

```powershell
uv run --locked --group reviewer python -m pytest
```

```powershell
uv run --locked --group reviewer python -m compileall -q src tests scripts ui
```

## Documentation

[Requirements](docs/REQUIREMENTS.md) · [Architecture](docs/ARCHITECTURE.md) ·
[Traceability](docs/TRACEABILITY.md) · [Definition of Done](docs/DEFINITION_OF_DONE.md) ·
[Operations](docs/OPERATIONS.md) · [Azure deployment](docs/AZURE_DEPLOYMENT.md) ·
[CI/CD](docs/CI_CD.md) · [LIVE BYOK](docs/LIVE_BYOK.md) ·
[Stories](docs/STORIES.md) · [Implementation history](docs/IMPLEMENTATION_HISTORY.md)

---

Developed from Techademy AI Engineering program requirements. Independent implementation, engineering enhancements, and deployment.
