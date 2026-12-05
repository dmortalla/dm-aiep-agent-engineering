# Module 7 — Reliability, Safety and Observability

![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![pytest](https://img.shields.io/badge/tests-pytest-brightgreen)
![Ruff](https://img.shields.io/badge/code%20quality-Ruff-brightgreen)
![Pydantic](https://img.shields.io/badge/validation-Pydantic-blueviolet)
![Guardrails AI](https://img.shields.io/badge/validation-Guardrails%20AI-purple)
![LangSmith](https://img.shields.io/badge/observability-LangSmith-1C3C3C)
![Langfuse](https://img.shields.io/badge/observability-Langfuse-0A0A0A)
![Helicone](https://img.shields.io/badge/gateway-Helicone%20(live%20deferred)-informational)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B)

A standalone reliability, safety, observability and evaluation system that keeps authorization, safety, retries, budgets, idempotency and evidence classification under application-owned control.

## Executive Summary

**What.** Module 7 delivers the two course deliverables, an observability platform and an evaluation pipeline, behind a guided Streamlit reviewer console.

**How.** A fixed workflow passes through authorization, safety, bounded reliability controls and redacted normalized telemetry. A deterministic evaluator, benchmark and regression comparison feed a human-review-only improvement cycle. Langfuse, LangSmith, Helicone and Guardrails AI sit behind application-owned adapters, and none of them can grant application authority.

**Why.** Teams need to see why an AI workflow behaved as it did, how it fails and recovers, and whether a change made it worse, without mistaking simulated results for live ones or letting a vendor or model decide what is allowed.

**Proof.** The accepted engineering candidate and its dependency-remediated release each passed Ruff, **939 automated tests** (three opt-in live tests deselected) and compileall. The release is published, deployed and accepted on the hosted app (8/8 criteria, D1–D8, 2026-12-04), where the benchmark passed 55/55 deterministic evaluator checks and the failure-recovery matrix passed 20/20 scenarios. Langfuse and LangSmith have accepted historical live evidence; Helicone live verification is deferred.

**Status.** ✅ Complete. The branded application is accepted by the owner and LinkedIn publication is confirmed by the owner (not independently URL-verified). [Live application](https://dm-aiep-agent-engineering-module-07.streamlit.app/) · [Published source](https://github.com/dmortalla/dm-aiep-agent-engineering/tree/main/module-07)

---

## Start Here / Reviewer Path

### Public reviewer path

Start with the [User Guide](docs/USER_GUIDE.md) for walkthroughs and expected results. Then open the deployed reviewer application:

**https://dm-aiep-agent-engineering-module-07.streamlit.app**

Recommended review order:

1. **Overview** — read the execution modes and the evidence legend.
2. **Workflow** — run the deterministic workflow and inspect decisions, correlation IDs and telemetry.
3. **Evaluation** — run the benchmark twice and inspect the regression comparison.
4. **Failure-recovery lab** — run one scenario, then the complete matrix.
5. **Provider evidence** — inspect the accepted historical vendor records and the disabled operator controls.
6. **Live mode (BYOK)**, optional, on the Overview tab — a bounded model check with your own OpenAI key.

### Reviewer posture

Deterministic mode is the default. It needs no credentials and makes no vendor or model request. Live model execution happens only in BYOK mode, with a key the visitor supplies and an explicit authorization for one bounded run. Viewing historical vendor evidence is never a new invocation.

---

## Key Capabilities

| Capability | Evidence / reviewer surface |
| --- | --- |
| Authorization boundary | Allowlisted tool permissions; model or vendor output cannot grant authority |
| Safety and guardrails | Local Guardrails AI validation, moderation checks, untrusted-content separation, heuristic prompt-injection inspection |
| Reliability and resilience | Bounded retries, timeouts, fallback, execution budgets and in-process idempotency |
| Observability | Minimized, normalized, redacted telemetry with correlation IDs, latency and cost facts |
| Evaluation and regression | Committed dataset, automated evaluators, benchmark and regression comparison |
| Continuous improvement | Improvement-cycle evidence that stays pending human review; no automatic policy or baseline change |
| Failure-recovery lab | Fixed S01–S20 simulated failure taxonomy with recovery, budget and authority facts |
| Vendor integrations | Langfuse, LangSmith and Helicone adapters with explicit evidence classes |
| Historical evidence | Read-only, digest-pinned record of accepted vendor verification |
| BYOK model check | Visitor-funded, explicitly authorized, bounded; no operator-funded fallback |

### Evidence classes

- `deterministic_fixture` — local deterministic behavior
- `simulated_failure` — controlled recovery behavior
- `mocked_provider_contract` — offline adapter-contract tests
- `live_vendor` — only the exact qualified vendor verification
- `live_model` — only the exact qualified model-backed result

Lower evidence classes are never promoted to live evidence.

---

## Architecture

![Module 7 architecture: reviewer console, application-owned control plane, telemetry and evaluation, vendor adapter boundaries, BYOK model check, historical evidence and evidence classes](assets/architecture.png)

A workflow request passes through authorization, the safety pipeline (local Guardrails AI), then resilience, idempotency and budget controls. Redacted, normalized telemetry feeds the Langfuse and LangSmith adapters; evaluation, benchmark and regression run beside it. The historical evidence view and the BYOK model check are separate paths, and operator-funded verification is refused for visitors.

This is a portfolio overview. The [frozen architecture record](docs/ARCHITECTURE.md) and [ADRs](docs/adr/) are the technical source, including the Helicone gateway boundary.

### What each console path proves

![Four console paths. A: deterministic workflow, benchmark and failure-recovery lab run locally and yield deterministic_fixture or simulated_failure evidence. B: the historical vendor evidence viewer reads a bundled asset showing historical live_vendor results, Langfuse directly recorded and LangSmith derived. C: the BYOK model check needs a visitor key and per-run authorization and yields live_model evidence. D: operator verifier controls are refused at the anonymous session boundary, so no operator-funded request is made.](assets/console-paths.png)

Viewing historical evidence is never a new invocation, and a lower evidence class is never promoted.

---

## Technology Stack

| Area | Technology |
| --- | --- |
| Language and environment | Python 3.12, uv, locked module dependencies |
| Reviewer UI | Streamlit 1.66.1 |
| Contracts and configuration | Pydantic, pydantic-settings |
| Guardrails | Guardrails AI (local validation) |
| Observability and evaluation vendors | Langfuse, LangSmith, Helicone (adapter and contract tests; live acceptance deferred) |
| Live model check | OpenAI chat completions, BYOK only, allowlisted models |
| Quality | pytest, Ruff, compileall |

---

## Production-Grade Engineering

### Application-owned authority

Authorization, safety, budgets and evidence classification are decided by application code. Model text is displayed and scored, never executed.

### Bounded execution

Retries, timeouts, fallback and budgets are bounded. A BYOK authorization covers at most five requests, with no automatic retries. Vendor verification uses request caps and, for LangSmith, a reservation ceiling.

### Evidence integrity

The historical evidence asset has exact field sets and a pinned canonical digest, and refuses promotion, paths, URLs and identifiers.

---

## Security and Trust Boundaries

| Property | How it is enforced | Verified by |
| --- | --- | --- |
| Anonymous visitors cannot spend operator funds | The browser boundary refuses operator-funded confirmation and consumption; dispatch requires an exact, unspent grant from a trusted boundary ([ADR-007-014](docs/adr/ADR-007-014-hosted-evidence-operator-funded-boundary.md)) | `tests/test_historical_evidence.py` |
| No operator-funded BYOK fallback | An empty visitor key blocks the run before any request; operator environment keys are never read | `tests/test_historical_evidence.py`, `tests/test_byok_evaluation.py` |
| Credential lifecycle | Masked input, transient use, optional session-only retention with 15-minute inactivity expiry, Clear key and End session controls | `tests/test_story9_console.py` |
| Prompt-injection containment | Untrusted-content separation, safety pipeline and injection inspection | `tests/test_prompt_injection.py`, `tests/test_safety_pipeline.py` |
| Authorization | Allowlisted tool permissions | `tests/test_authorization.py` |
| Bounded cost | BYOK request and token bounds; vendor request caps | `tests/test_byok_evaluation.py`, LangSmith adapter tests |
| Evidence integrity | Pinned digest and exact-shape checks | `tests/test_historical_evidence.py` |

**Dependency security.** A dependency review identified 17 advisories in the locked dependency set. All 17 were addressed in the accepted, audited lockfile, which was independently reviewed and then published. This is a dated result, not a claim that no vulnerability exists or will appear.

---

## Testing and Verification

Ruff, 939 offline tests (three opt-in live tests deselected) and compileall passed in fail-fast order. Network containment in tests is in-process, not OS-level isolation. The later presentation-only branding release was verified with focused test files and hosted checks; the full suite was not repeated for it.

### Accepted historical vendor evidence

| Vendor | Status | Basis | Counts | Accounting |
| --- | --- | --- | --- | --- |
| Langfuse | Executed and accepted (Step 294) | `live_vendor`, directly recorded | 2/2 observations, resource closed | Cap 7; actual charged and refused counts not recorded |
| LangSmith | Executed Step 298 (runner verdict `not_confirmed`), reconciled and accepted Step 299 | `live_vendor`, derived from the recorded execution | 12/12 examples, 55/55 feedback, resource closed | 77 charged, 0 refused, cap 120; nominal reservation 0.07700000000000005 of a 0.12 USD ceiling (not vendor billing) |
| Helicone | Live acceptance deferred by human approval | none | — | — |

The LangSmith runner verdict was `not_confirmed` because its extractor rejected the `StrEnum` evidence-class value. The verdict is preserved and the later classification is labelled derived.

### Verified deployment

The published release was deployed to Streamlit Community Cloud and passed hosted criteria D1–D8 on 2026-12-04, followed by the owner's formal personal acceptance. No new real-provider execution was part of that verification. The branded release was later published, checked on the hosted app after a reboot, and accepted by the owner. Details and platform-managed dependency differences are in the [deployment runbook](docs/DEPLOYMENT.md).

---

## Run Locally

From this `module-07` directory, with [uv](https://docs.astral.sh/uv/):

```powershell
uv sync --locked --extra dev
```

```powershell
uv run streamlit run streamlit_app.py
```

Quality gates (fail-fast, credential-free):

```powershell
uv run ruff check .
```

```powershell
uv run pytest
```

```powershell
uv run python -m compileall -q src tests streamlit_app.py
```

Live vendor tests (`live_vendor` marker) are opt-in and skipped by default. They require explicit human authorization and must never run in ordinary CI.

### Layout

```text
module-07/
├── streamlit_app.py            # reviewer console entrypoint
├── .streamlit/config.toml      # approved dark theme
├── pyproject.toml, uv.lock     # declared and locked dependencies
├── src/reliability_safety_observability/
│   ├── console_presenter.py    # session boundary (no Streamlit import)
│   ├── historical_evidence.py  # read-only historical vendor evidence
│   ├── evidence_data/          # bundled, digest-pinned public evidence
│   ├── byok_evaluation.py      # visitor-funded bounded model check
│   └── …                       # safety, reliability, telemetry, evaluation, adapters
├── tests/                      # offline suite; live suites opt-in only
└── docs/                       # source, requirements, architecture, guides, status
```

---

## Documentation / Deep Dives

| Document | Purpose |
| --- | --- |
| [User Guide](docs/USER_GUIDE.md) | Reviewer walkthroughs and expected results |
| [Authoritative Source](docs/AUTHORITATIVE_SOURCE.md) | Course source record |
| [Requirements](docs/REQUIREMENTS.md) | Approved requirements baseline |
| [Traceability](docs/TRACEABILITY.md) | Source and requirement mapping |
| [Architecture](docs/ARCHITECTURE.md) and [ADRs](docs/adr/) | Frozen design and decisions |
| [Implementation Plan](docs/IMPLEMENTATION_PLAN.md) and [Stories](docs/stories/) | Delivery record |
| [Deployment](docs/DEPLOYMENT.md) | Hosting, hosted acceptance results and rollback |
| [Project Status](docs/PROJECT_STATUS.md) | Current status and release record |

Requirements, traceability, architecture and story documents record status as of their own dates. [Project Status](docs/PROJECT_STATUS.md) is the current release record.

---

## Evidence and Limitations

| Area | Established | Not established |
| --- | --- | --- |
| Workflow, benchmark, lab | Deterministic and simulated behavior, locally and on the hosted app | Live incidents, production reliability or latency |
| Langfuse | Accepted historical live verification | A new invocation by the hosted app |
| LangSmith | Accepted historical live verification on a derived basis | A directly recorded confirmation by the original runner |
| Helicone | Adapter and mocked contract tests | Any live Helicone evidence |
| BYOK | Boundary checks on the hosted app; earlier accepted live evidence kept separate | A live model run during the 2026-12-04 verification |
| Security | Tested boundaries and a dated dependency review | Exhaustive security testing or guaranteed security |
| Deployment | Hosted operational and personal acceptance | Production SLA, load or cost certification; a hosted environment byte-identical to local development |

Further limitations: no visitor authentication and no cross-session rate limiting; BYOK use is funded by each visitor's own key; prompt-injection detection is heuristic; session ownership relies on a compatibility check pinned to Streamlit 1.66.1; intermittent Story 8 S19/S20 lifecycle behavior remains a recorded qualification.

For the wider program, see the [Repo 2 portfolio README](../README.md).

---

Developed from Techademy AI Engineering Program requirements with independent architecture, application-owned safety and authority controls, adversarial testing, explicit evidence classification and verified reviewer-facing deployment.
