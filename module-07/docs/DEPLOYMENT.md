# Module 7 — Deployment, Verification and Rollback Runbook

## Status

Deployment **prepared and locally verified** (Step 300). The hosted app has
**not** been redeployed or re-verified for this candidate; that is a
separate, human-authorized release stage. Nothing in this document records
a remote observation unless it says so explicitly.

## Target

| Item | Value | Source |
| --- | --- | --- |
| Platform | Streamlit Community Cloud | Previously accepted configuration |
| Existing app | `https://dm-aiep-agent-engineering-module-07.streamlit.app` | Previously accepted configuration (not re-checked in Step 300) |
| Repository | `dmortalla/dm-aiep-agent-engineering` | `git remote` |
| Entrypoint (main file path) | `module-07/streamlit_app.py` | Repository layout |
| Python | 3.12 | `pyproject.toml` `requires-python = ">=3.12,<3.13"` |
| Deployed branch | Decided at release: `isolated/module-07` or `main` after controlled integration | Release handoff |
| Secrets | **None required.** | ADR-007-014 |

## How the hosted runtime resolves the app

- **Package import.** The entrypoint inserts its sibling `src/` directory
  into `sys.path` before importing the package, so no install step is needed
  for the application code. Verified locally by running the entrypoint by
  path from the repository root (`test_entrypoint_bootstraps_src_from_repository_root`).
- **Evidence asset.** `historical_vendor_evidence.json` is read through
  `importlib.resources`, independent of the working directory
  (`test_evidence_resolution_is_independent_of_working_directory`). Its
  canonical digest is pinned in code and is independent of checkout line
  endings.
- **Theme.** Streamlit 1.66.1 reads `.streamlit/config.toml` from the main
  script's directory as script-level configuration (verified in the
  installed `streamlit/config.py`, `get_config_files`), so
  `module-07/.streamlit/config.toml` applies even when the app is launched
  from the repository root.
- **Dependencies.** The app imports `guardrails`, `langsmith` and
  `requests` modules at startup through the accepted failure-lab
  composition (imports only; no client is constructed and no request is
  made). The entrypoint directory carries `uv.lock` and `pyproject.toml`,
  which lock all of them. The **repository-root** `requirements.txt` lists
  only `streamlit`, `httpx`, `pydantic` and `pydantic-settings`; if the
  platform installed from that file instead, startup would fail with
  `ModuleNotFoundError`. Community Cloud's published behavior is to prefer a
  dependency file in the entrypoint's directory, with `uv.lock` first.
  See [Streamlit's dependency-file search order](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies#other-python-package-managers).
  **This precedence is documented platform behavior, not something Step 300
  observed remotely; the first deployment of this candidate must confirm it
  in the build log** (acceptance criterion D2).

## Safe runtime defaults

- Default execution mode is deterministic and network-free.
- No vendor or model request happens on import, startup, navigation, tab
  switching or rerun (`test_startup_and_reruns_make_no_vendor_request_even_when_configured`).
- Operator-funded vendor verification is refused for every browser session,
  even if `MODULE7_*` settings are present ([ADR-007-014](adr/ADR-007-014-hosted-evidence-operator-funded-boundary.md)).
  Do **not** add `MODULE7_*`, Langfuse, LangSmith, Helicone or OpenAI
  secrets to the hosted app; they are unnecessary, and Community Cloud
  exposes root-level secrets as environment variables.
- BYOK live mode uses only the visitor's key, after explicit per-run
  authorization, with no retries and no operator fallback.

## Pre-deployment local verification

Run from `module-07` with the existing qualified environment:

```powershell
.venv\Scripts\python.exe -m ruff check .
```

```powershell
.venv\Scripts\python.exe -m pytest
```

```powershell
.venv\Scripts\python.exe -m compileall -q src tests streamlit_app.py
```

Optional interactive smoke test (local only):

```powershell
.venv\Scripts\python.exe -m streamlit run streamlit_app.py
```

All three gates must pass in order; a later pass never overrides an earlier
failure. Live vendor suites are opt-in and must not be run for deployment.

## Deployment steps (release stage, human-authorized)

1. Confirm the release commit is published and its manifest matches the
   accepted candidate (Step 300 Builder report plus independent review).
2. In Community Cloud, confirm the app's repository, branch and main file
   path `module-07/streamlit_app.py`, and Python 3.12. Change hosting
   settings only with explicit authorization.
3. Confirm the app's Secrets panel is empty, or contains nothing Module 7
   reads.
4. Trigger the redeploy (a push to the deployed branch, or *Reboot app*).
5. Read the build log and execute the acceptance criteria below.

## Hosted acceptance criteria (reviewer-visible)

| ID | Criterion | Pass condition |
| --- | --- | --- |
| D1 | Build | Build log ends successfully with Python 3.12. |
| D2 | Dependency source | Build log shows the `module-07` dependency file (`uv.lock`) being installed, including `guardrails-ai`, `langfuse` and `langsmith`. |
| D3 | Startup | App loads the dark theme and five tabs with no error and no credential prompt. |
| D4 | Historical evidence | Provider evidence shows Langfuse (accepted, directly recorded, 2/2), LangSmith (runner verdict not_confirmed, accepted at Step 299, derived, 12/12 and 55/55, 77/0/120, reservation 0.07700000000000005 of 0.12, not vendor billing) and Helicone (deferred). |
| D5 | Operator boundary | In a fresh anonymous session, the operator verifier checkbox and *Generate bounded live evidence* button are disabled. Changing the selected vendor and rerunning leaves both controls disabled and shows that no verifier ran. |
| D6 | Deterministic journeys | Run deterministic workflow, Run deterministic benchmark (twice, for the comparison) and Run complete matrix each render results. |
| D7 | BYOK default | Live mode (BYOK) shows the masked key field; *Run authorized live evaluation* without a key and confirmation reports the missing key and makes no request. |
| D8 | No sensitive evidence | Inspect all historical expanders and the credential-free default and failure views. They show no credential values, private paths, raw reports, vendor payloads, or vendor trace or run identifiers. Local workflow correlation IDs remain visible in deterministic views. |

Criteria D1–D8 constitute **deployed** verification only when executed
against the hosted app and recorded; a separate personal check by the human
owner constitutes **personally verified**.

## Failure handling

| Symptom | Likely cause | Action |
| --- | --- | --- |
| `ModuleNotFoundError: guardrails` / `langsmith` / `requests` | Platform installed the root `requirements.txt` instead of `module-07/uv.lock` | Confirm main file path is `module-07/streamlit_app.py`; confirm `module-07/uv.lock` is committed. Do not hand-edit the root file without a human decision, because it is shared by other modules. |
| Build fails resolving dependencies | Lock incompatible with the platform image | Roll back (below); reproduce locally with `uv sync --frozen`. |
| "Historical evidence unavailable" warning | Asset missing from the deployed commit, or altered | Confirm `src/reliability_safety_observability/evidence_data/historical_vendor_evidence.json` is committed unchanged; never edit it to silence the warning. |
| `Reviewer session ownership is unavailable.` | Platform Streamlit version differs from 1.66.1 | The session boundary intentionally fails closed; confirm the locked `streamlit==1.66.1` was installed. |
| Light theme instead of dark | `.streamlit/config.toml` not beside the entrypoint | Confirm `module-07/.streamlit/config.toml` is committed. |
| Operator verifier controls enabled | Code regression | Treat as a security defect: roll back immediately. |

## Rollback

The app is stateless: no database, no migrations, no persisted user data.
Rollback is therefore a code rollback.

1. Record the actual deployed branch, current revision, prior verified
   revision and release commit before rollback. Confirm the release is a
   single commit and inspect the revert diff for unrelated changes.
2. For an operator-boundary failure, take the app out of public access
   through the owner-authorized hosting controls before restoring service.
   Keep Module 7 operator settings and credentials absent. An earlier
   revision may predate the boundary and cannot safely use those settings.
3. On the deployed branch, create a revert commit of the release change
   (`git revert <release-commit>`) and push it without force. If the
   deployment includes a merge or unrelated changes, obtain a separately
   reviewed rollback commit before pushing.
4. Confirm the rollback revision in the build logs and check D1–D3 and
   D5–D8. For a revision that predates D4, record the expected absence of
   historical evidence. Restore public access only after the credential-free
   posture and applicable checks are verified.

Never roll back by force-pushing or rewriting the deployed branch history.

## Release handoff (not performed in Step 300)

1. Independent Codex review of the Step 300 candidate.
2. Human-authorized Git staging, commit and non-force push of the exact
   candidate manifest.
3. Decision on deployed branch and controlled `main` integration.
4. Human-authorized redeploy and execution of D1–D8, with evidence stored
   under `TECHADEMY/EVIDENCE`.
5. Personal hosted verification by the human owner.
6. Repository-root README Module 7 section update (see PROJECT_STATUS.md).
7. LinkedIn and final closeout.
