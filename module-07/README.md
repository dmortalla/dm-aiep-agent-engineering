# Module 7 — Reliability, Safety and Observability

Module 7 is a standalone, application-controlled reliability, safety,
observability and evaluation system with a guided Streamlit reviewer console.
Application code owns authorization, safety, retries, budgets, idempotency
and evidence classification. Langfuse, LangSmith, Helicone and Guardrails AI
supply specialist capabilities behind owned adapters, and none of them can
grant application authority.

## Start here (reviewers)

| What you want | Where |
| --- | --- |
| Try the console with no credentials | [Run locally](#run-locally) or the hosted app listed in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| See accepted live vendor evidence | Console → **Provider evidence** → *Accepted historical vendor evidence* |
| Understand the design | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [ADRs](docs/adr/) |
| Check requirements coverage | [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md), [docs/TRACEABILITY.md](docs/TRACEABILITY.md) |
| Deploy, verify or roll back | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| Current status and open release work | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) |

## Console tour

| Tab | What it demonstrates | Evidence class |
| --- | --- | --- |
| Overview | Execution modes and the evidence legend. Optional BYOK live mode uses **your own** OpenAI key. | — / `live_model` |
| Workflow | One fixed workflow through authorization, safety, reliability and redacted telemetry. | `deterministic_fixture` |
| Evaluation | Committed benchmark, regression comparison and a human-review-only improvement cycle. | `deterministic_fixture` |
| Failure-recovery lab | The S01–S20 failure taxonomy with bounded retry, fallback, budget and authority facts. | `simulated_failure` |
| Provider evidence | Accepted **historical** Langfuse and LangSmith live verification, the approved Helicone deferral, and why operator-funded verification is disabled here. | historical `live_vendor` |

Every tab states what it demonstrates, what to do, what to expect and what
the result proves.

## Evidence classes — what each result proves

```mermaid
flowchart LR
    subgraph Console["Reviewer console (anonymous visitors)"]
        D[Deterministic workflow, benchmark, lab]
        H[Historical vendor evidence viewer]
        B[BYOK model check]
        O[Operator verifier controls]
    end
    D -->|local only| FIX[deterministic_fixture / simulated_failure]
    H -->|reads bundled, digest-pinned asset| HIST[historical live_vendor<br/>Langfuse: direct · LangSmith: derived]
    B -->|visitor's own key, explicit per-run authorization| LM[live_model]
    O -. refused at the session boundary .-> X[no operator-funded request]
```

- **Historical live vendor evidence** is shown read-only. Viewing it needs no
  credentials, makes no vendor or model request and is never a new invocation.
- **Current live model execution** happens only in BYOK mode, with a key the
  visitor supplies and an explicit authorization for exactly one bounded run.
- **Deterministic fixtures, simulated failures and mocked provider contracts**
  are local evidence and are never promoted to live evidence.
- **Helicone** live acceptance is deferred by human approval because of
  external vendor availability; its adapter and contract tests are preserved.

### Historical vendor evidence at a glance

| Vendor | Status | Basis | Counts | Accounting |
| --- | --- | --- | --- | --- |
| Langfuse | Accepted (Step 294) | `live_vendor`, directly recorded | 2/2 observations, resources closed | Cap 7; actual request count not captured |
| LangSmith | Executed Step 298 (runner verdict `NOT_CONFIRMED`), formally accepted Step 299 | `live_vendor`, derived from the recorded execution | 12/12 examples, 55/55 feedback, full export, resources closed | 77 charged, 0 refused, cap 120; nominal reservation 0.07700000000000005 of 0.12 USD (not vendor billing) |
| Helicone | Deferred by human approval | none | — | — |

The LangSmith runner verdict was `NOT_CONFIRMED` only because its extractor
rejected the `StrEnum` evidence-class value. That verdict is preserved; the
later formal acceptance and its derived classification are labelled as such.

## Security properties

| Property | How it is enforced | Verified by |
| --- | --- | --- |
| Anonymous visitors cannot spend operator funds | The browser boundary refuses operator-funded confirmation and consumption. Verifier dispatch requires an exact, unspent grant issued by a trusted boundary. [ADR-007-014](docs/adr/ADR-007-014-hosted-evidence-operator-funded-boundary.md) | `tests/test_historical_evidence.py` |
| No operator-funded BYOK fallback | An empty visitor key blocks the run before any request; operator environment keys are never read | `tests/test_historical_evidence.py`, `tests/test_byok_evaluation.py` |
| Credential lifecycle | Masked input, transient use, optional session-only retention with a 15-minute inactivity expiry, Clear key and End session controls | `tests/test_story9_console.py` |
| Untrusted content separation and prompt-injection containment | `UntrustedContent`, the safety pipeline and injection inspection; model text is displayed and scored, never executed | `tests/test_prompt_injection.py`, `tests/test_safety_pipeline.py` |
| Authorization boundary | Allowlisted tool permissions; model or vendor output cannot grant authority | `tests/test_authorization.py` |
| Bounded cost | BYOK ≤ 5 requests per authorization with no retries; LangSmith request cap and reservation ceiling | `tests/test_byok_evaluation.py`, LangSmith adapter tests |
| Evidence integrity | Historical evidence asset has exact field sets, a pinned canonical digest and refuses promotion, paths, URLs and identifiers | `tests/test_historical_evidence.py` |

**Known limitations.** The console has no visitor authentication or
cross-session rate limiting; BYOK use is funded by each visitor's own key.
Prompt-injection detection is heuristic. Session ownership relies on a narrow
compatibility check pinned to Streamlit 1.66.1. Network containment in tests
is in-process, not OS-level isolation. Intermittent Story 8 S19/S20
lifecycle behavior remains a recorded qualification.

## Run locally

From this `module-07` directory, with [uv](https://docs.astral.sh/uv/):

```powershell
uv sync --extra dev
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

Live vendor tests are opt-in (`live_vendor` marker) and skipped by default;
they require explicit human authorization and must never run in ordinary CI.

## Layout

```text
module-07/
├── streamlit_app.py            # reviewer console entrypoint
├── .streamlit/config.toml      # approved dark theme (script-level config)
├── pyproject.toml, uv.lock     # pinned runtime and dev dependencies
├── src/reliability_safety_observability/
│   ├── console_presenter.py    # session boundary (no Streamlit import)
│   ├── historical_evidence.py  # read-only historical vendor evidence boundary
│   ├── evidence_data/          # bundled, digest-pinned public evidence asset
│   ├── byok_evaluation.py      # visitor-funded bounded live model check
│   └── …                       # safety, reliability, telemetry, evaluation, adapters
├── tests/                      # offline suite; live suites opt-in only
└── docs/                       # requirements, traceability, architecture, ADRs, deployment, status
```

## Status vocabulary

The project distinguishes **implemented**, **independently accepted**,
**locally verified**, **published**, **deployed**, **personally verified** and
**deferred**. Current values for each are maintained only in
[docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md).

---

Developed from Techademy AI Engineering program requirements. Independent
implementation, engineering enhancements, and deployment.
