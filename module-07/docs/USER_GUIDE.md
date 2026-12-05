# Module 7 User Guide

## Reliability, Safety and Observability — Reviewer Walkthrough

This guide describes the Module 7 reviewer console, titled **Enterprise AI
Reliability, Safety & Observability Console**.

## 1. What You Need

### Public reviewer path

A web browser. Open
https://dm-aiep-agent-engineering-module-07.streamlit.app. No account or API
key is needed.

### Local reviewer path

Python 3.12 and [uv](https://docs.astral.sh/uv/). From `module-07`:

```powershell
uv sync --locked --extra dev
```

```powershell
uv run streamlit run streamlit_app.py
```

### Optional live-model review

Your own OpenAI API key. Each selected evaluation case is one real request
billed to you. There is no operator-funded fallback.

## 2. Understand the Evidence Classes

| Class | What it proves | What it does not prove |
| --- | --- | --- |
| `deterministic_fixture` | Local deterministic behavior | Live vendor or model behavior |
| `simulated_failure` | Controlled recovery behavior | A live incident |
| `mocked_provider_contract` | Adapter contract behavior offline | Vendor ingestion |
| `live_vendor` | Only the exact qualified vendor verification | Anything beyond that run |
| `live_model` | Only the exact qualified model-backed result | General model quality |

The console has five tabs: **Overview**, **Workflow**, **Evaluation**,
**Failure-recovery lab** and **Provider evidence**.

# Walkthrough 1 — Orientation

## Goal

Understand the modes and the evidence legend.

## Steps

1. Open **Overview**.
2. Keep the default deterministic **Execution mode**.
3. Read the **Evidence legend**.

## Expected result

A deterministic, network-free mode with no credential prompt.

## What this demonstrates

Evidence labels state what each result proves.

# Walkthrough 2 — Workflow and Observability

## Goal

Run the fixed workflow through authorization, safety, reliability and telemetry.

## Steps

1. Open **Workflow**.
2. Select **Run deterministic workflow**.
3. Open **Full telemetry records** and choose a record.

## Expected result

Authorization `allow` (`tool_allowlisted`), safety `allow`
(`all_checks_passed`), one attempt, zero fallbacks, zero reported execution
cost, normalized telemetry and consistent correlation IDs.

## What this demonstrates

Application-owned controls run locally and their facts are observable.

# Walkthrough 3 — Evaluation and Regression

## Goal

Run the committed benchmark and compare two runs.

## Steps

1. Open **Evaluation**.
2. Select **Run deterministic benchmark**.
3. Select it a second time.

## Expected result

12 scenarios with 55/55 evaluator checks. After the second run, a comparison
with status `comparable`, a compatibility pass, empty deltas and
`new_regressions`, and decision `pending_human_review`.

## What this demonstrates

Automated evaluation and regression comparison, with improvement decisions
left to a human.

# Walkthrough 4 — Failure-Recovery Lab

## Goal

Observe bounded recovery from simulated failures.

## Steps

1. Open **Failure-recovery lab**.
2. Choose a scenario and select **Run selected scenario**.
3. Select **Run complete matrix**.

## Expected result

The matrix reports 20 passed and 0 failed: 13 `simulated_failure`, 6
`mocked_provider_contract` and 1 `deterministic_fixture`.

## What this demonstrates

Recovery is bounded and never grants authority. These are not live incidents.

# Walkthrough 5 — Provider Evidence

## Goal

Inspect accepted historical vendor evidence and the operator-funded boundary.

## Steps

1. Open **Provider evidence**.
2. Expand the Langfuse, LangSmith and Helicone records.
3. Change the **Existing verifier** selection.

## Expected result

Langfuse accepted (directly recorded), LangSmith accepted at Step 299
(derived, with the original runner verdict `not_confirmed` preserved) and
Helicone deferred. The confirmation checkbox and **Generate bounded live
evidence** stay disabled for every selection, and no verifier runs.

## What this demonstrates

Viewing history is not a new request, and anonymous visitors cannot spend
operator funds.

# Walkthrough 6 — Live Mode (BYOK), Optional

## Goal

Run one bounded model check with your own key, or inspect its protections
without one.

## Steps

1. On **Overview**, select **Live mode (BYOK)**.
2. Without a key, select **Run authorized live evaluation**. It reports the
   missing key.
3. To run for real: choose a model (`gpt-4.1-mini`, `gpt-4o-mini` or
   `gpt-4o`), select one to five evaluation cases, set the output-token limit
   (50–400, default 200), enter your key, tick the authorization checkbox and
   run.
4. Select **Clear key** or **End live session and clear credentials**.

## Expected result

The key is masked and retention is unchecked by default. Each authorization
permits one run, with one request per case and no automatic retries. Changing
inputs requires fresh authorization. A successful API call is not the same as
a passed evaluation.

## What this demonstrates

Credentials provide connectivity only. They never grant application authority.

The console records that all three models are deprecated, with provider API
shutdown scheduled for 2027-01-14. Check the provider's current deprecation
page.

## 3. Troubleshooting

| Symptom | Meaning |
| --- | --- |
| Comparison unavailable | Run the benchmark a second time |
| Fresh authorization required | An input changed; tick the authorization again |
| Check the API key | The value does not look like an OpenAI key |
| Operator verification disabled | Intended on this console |
| Historical evidence unavailable | The bundled asset failed verification; nothing is shown in its place |

## 4. Boundaries

No visitor authentication or cross-session rate limiting. Do not enter
sensitive data. Prompt-injection detection is heuristic. See
[Project Status](PROJECT_STATUS.md) and [Deployment](DEPLOYMENT.md) for the
full limitations.
