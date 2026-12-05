# Module 7 — Deployment, Verification and Rollback Runbook

## Status

**Deployed and accepted.** The dependency-remediated release was deployed to
Streamlit Community Cloud and passed hosted acceptance D1–D8 and formal
personal acceptance on 2026-12-04. See
[Hosted acceptance results](#hosted-acceptance-results-2026-12-04). The
runbook below remains the procedure for later releases.

## Target

| Item | Value | Source |
| --- | --- | --- |
| Platform | Streamlit Community Cloud | Previously accepted configuration |
| Application | `https://dm-aiep-agent-engineering-module-07.streamlit.app` | Hosted acceptance, 2026-12-04 |
| Repository | `dmortalla/dm-aiep-agent-engineering` | `git remote` |
| Entrypoint (main file path) | `module-07/streamlit_app.py` | Repository layout |
| Python | 3.12 | `pyproject.toml`; confirmed on the host by the owner |
| Deployed branch | `isolated/module-07` (`main` is the integrated portfolio branch) | Release, Step 309 |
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
  which lock all of them. The deployment branch also carries a
  repository-root `requirements.txt` (`main` does not); it is not Module 7's
  dependency source, and installing from it would leave required packages
  missing. Community Cloud's published behavior is to prefer a
  dependency file in the entrypoint's directory, with `uv.lock` first
  ([Streamlit's dependency-file search order](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies#other-python-package-managers)).
  The 2026-12-04 deployment confirmed `module-07/uv.lock` as the source,
  installed with uv-sync.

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

## Deployment steps (human-authorized)

1. Confirm the release commit is published and its manifest matches the
   accepted candidate.
2. In Community Cloud, confirm the repository, branch `isolated/module-07`,
   main file path `module-07/streamlit_app.py` and Python 3.12. Change
   hosting settings only with explicit authorization.
3. Confirm the app's Secrets panel is empty, or contains nothing Module 7
   reads.
4. Trigger the redeploy (a push to the deployed branch, or *Reboot app*), and
   confirm from the log that dependencies were installed afresh.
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

## Hosted acceptance results (2026-12-04)

### Deployment record

Repository `dmortalla/dm-aiep-agent-engineering`, branch
`isolated/module-07`, entrypoint `module-07/streamlit_app.py`, Python 3.12,
dependency source `module-07/uv.lock` via uv-sync. No hosting configuration
change was needed.

| Time (UTC) | Log event |
| --- | --- |
| 16:34:51 | Repository startup |
| 16:35:02 | Dependency source confirmed |
| 16:35:07 | Dependencies processed |
| 16:35:09.975 | Uvicorn server started |

An earlier running deployment still had pre-remediation dependency versions;
one reboot produced the fresh deployment above. The published lockfile at
isolated commit `1340da59dfee0a91d2b446143415f401cd4705bc` matched the
accepted Git blob `2dafcb07fe0b6dc19aad7cdf66575eb030caa336`. The logs did not
explicitly show the checked-out commit or the interpreter version: release
identity was reconciled from the published commit, branch, fresh clone and
targeted dependency versions, and the owner separately confirmed Python 3.12.

### Platform-managed dependency differences

| Package | Locked | Hosted |
| --- | --- | --- |
| guardrails-ai | 0.11.0 | 0.11.0 |
| langfuse | 4.17.0 | 4.17.0 |
| langsmith | 0.14.8 | 0.14.8 |
| certifi | 2026.10.19 | 2026.11.20 (platform upgrade) |
| filelock | 4.2.1 | 4.2.1 |
| litellm | 1.106.12 | 1.106.12 |
| opentelemetry-api | 1.45.2 | 1.45.2 |
| opentelemetry-sdk | 1.45.2 | 1.45.2 |
| semver | 3.1.3 | 3.1.3 |
| streamlit | 1.66.1 | 1.66.1 |
| pytest (development) | 9.0.3 | not listed in hosted observations |
| pip | not a locked target | 26.3 (platform upgrade) |

Only targeted packages were compared. The hosted environment is not claimed
to be byte-identical to the local one, and the accepted dependency audit
covered the lockfile, not platform-upgraded versions.

### D1–D8

| ID | Result | Observed |
| --- | --- | --- |
| D1 Build | PASS | Successful build; Python 3.12 confirmed by the owner |
| D2 Dependencies | PASS | Module lockfile used; fresh log showed `guardrails-ai==0.11.0`, `langfuse==4.17.0` and `langsmith==0.14.8`; targeted security-remediated runtime versions present |
| D3 Startup and presentation | PASS | Dark theme, five tabs, successful startup, no credential prompt |
| D4 Historical evidence | PASS | Langfuse (Step 294, direct `live_vendor`, 2/2, closed, cap 7, actual counts not recorded, no billing inferred); LangSmith (Step 298 `not_confirmed` preserved, accepted Step 299, derived, 12/12, 55/55, closed, 77 charged, 0 refused, cap 120, nominal 0.07700000000000005 of 0.12 USD, not billing); Helicone deferred, no live evidence |
| D5 Operator-funded boundary | PASS | Fresh anonymous InPrivate session; all three selections, also in reverse order, kept confirmation and execution disabled; no verifier reported as run |
| D6 Deterministic functionality | PASS | Workflow: one attempt, zero fallbacks, `allow`/`tool_allowlisted`, `allow`/`all_checks_passed`, zero reported cost, normalized telemetry, consistent correlation IDs. Two benchmark runs: 12 scenarios, 55/55 checks, compatibility pass, empty deltas and `new_regressions`, `comparable`, `pending_human_review`. Matrix: 20 passed, 0 failed (13 `simulated_failure`, 6 `mocked_provider_contract`, 1 `deterministic_fixture`) |
| D7 BYOK protection | PASS | Empty key and missing authorization rejected; dummy credential masked; malformed-key warning; retention unchecked; fresh authorization required; no live evaluation reported; credential cleared and session ended |
| D8 Sensitive evidence | PASS | Reviewed historical, telemetry and failure views showed no credentials, private paths, raw reports or private vendor payloads; synthetic canaries, deterministic correlation IDs and SHA-256 digests are intentional |

The owner then gave formal personal hosted acceptance (Step 310.3). No new
real-provider execution is claimed for this date, and these checks are not
exhaustive security testing.

## Branded release (2026-12-04)

A presentation-only change (header artwork, product title, technology badges,
author footer and favicon) was published as `3960226` on `main` and `c20439e`
on `isolated/module-07`. The hosted app still served the previous release
several minutes after the push, and the new one appeared after the owner
rebooted the app. If a push does not take effect, use *Reboot app*.

Observed afterwards: new title and branding, five tabs, deterministic workflow
succeeded, operator verifier controls disabled, no credential prompt. D1–D8
were not repeated. The owner formally accepted the branded application
(Step 315.2).

## Failure handling

| Symptom | Likely cause | Action |
| --- | --- | --- |
| `ModuleNotFoundError: guardrails` / `langsmith` / `requests` | Platform did not install from `module-07/uv.lock` (for example, used the root `requirements.txt`) | Confirm the main file path is `module-07/streamlit_app.py` and `module-07/uv.lock` is committed; read the dependency source in the log. Do not hand-edit the root file without a human decision. |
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

Reverting the dependency-remediation release would restore dependency versions
with known advisories; treat that as a human security decision.

Never roll back by force-pushing or rewriting the deployed branch history.

## Release gates

No Module 7 release gate remains open. See
[Project Status](PROJECT_STATUS.md).
