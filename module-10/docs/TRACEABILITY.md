# Module 10 Traceability

The [Step 444.1 evidence reconciliation](#step-4441-current-evidence) records
the latest operational outcomes. Story sections retain their checkpoint scope.

| Requirement | Planned Story | Planned Evidence |
|---|---|---|
| C-001, C-003, C-019, C-022 | 10.3 | FastAPI contract and acceptance tests |
| C-002, C-020, C-023 | 10.5 | Container build and runtime acceptance |
| C-004, C-008, C-024 | 10.9 | Azure Container Apps live-cloud evidence |
| C-005, C-006, C-007, C-009 | 10.4 | Async, queue, cache, backpressure and performance tests |
| C-010, C-021 | 10.8 | CI/CD pipeline and gated container acceptance |
| C-011, C-025 | 10.6, 10.9 | Structured telemetry and Azure Monitor live-cloud evidence |
| C-012 | 10.9, 10.10 | Resource boundaries, cost controls and teardown evidence |
| C-013 | 10.3, 10.4, 10.10 | Reliability and failure-path evidence |
| C-014 | 10.2-10.10 | Security tests and operational evidence |
| C-015, C-016, C-017, C-018 | 10.10 | Operational runbooks and exercised evidence |
| C-026 | 10.11 | Independent production-deployment acceptance |
| C-027 | 10.4, 10.9, 10.11 | Scalable-backend acceptance evidence |
| E-001-E-012 | 10.1-10.11 | Architecture, tests, UI, operational and release evidence |

Traceability is updated as implementation evidence becomes concrete. Planned evidence must never be represented as completed evidence.

## Concrete Story 10.2 evidence

The table above retains the full-module planned evidence. The following evidence
is limited to the framework-independent deterministic core, not full requirement
completion across Stories 10.3–10.11.

| Requirement | Implementation | Verified evidence |
|---|---|---|
| E-001 | Standalone `pyproject.toml`, `src/module10_ai`, `uv.lock` | Installed-package subprocess import, no runtime dependencies; foreign-file preservation check |
| E-003 | Framework-independent `service.py` and `runtime.py` | `test_package_import_and_framework_isolation`; UI remains planned |
| E-005 | `RuntimeConfig` defaults and `DeterministicRuntime` | Valid inference, reproducibility, no-key and no-network tests |
| E-007 | `EvidenceClass` and result validation | Deterministic classification and mismatch tests; no local-runtime/live-cloud execution evidence |
| E-008, C-014 (partial) | Strict immutable contracts, bounded data-only output, safe errors | Request/result validation, prompt-as-data, repr/error protection, credential-presence/no-network tests |
| E-009 | Module-local Ruff, pytest, compileall configuration | Native gate results recorded in `STORY_10_2.md` |
| E-011 | Typed public interfaces and Google-style docstrings | Ruff includes Google-style docstring rules; source inspection |
| E-012 | Narrow service failure translation, preserved cancellation and defects | Failure translation, cause preservation, malformed output, cancellation, and programming-error tests |

E-002, E-004, E-006, E-010 and all remaining course deliverables retain planned
status. Unsupported live configuration is rejected; secure live execution itself
has not been implemented or verified.


## Concrete Story 10.3 evidence

| Requirement | Implementation | Verified evidence |
|---|---|---|
| C-001, C-022 | `api.py` factory, `http_schemas.py`, accepted service invocation | Typed deterministic HTTP inference and OpenAPI schema tests |
| C-003, C-019 (application portion only) | Runnable Uvicorn factory, liveness/readiness routes | In-process HTTP lifecycle checks; actual deployment remains planned |
| C-013 (API boundary) | Body-read and inference deadlines, lifecycle readiness | Timeout cleanup, external cancellation, disconnect and failure tests |
| C-014, E-008 (API boundary) | `http_boundary.py`, strict HTTP schemas, sanitized failures | Actual streamed body/header bounds, input rejection, no sensitive public/log details |
| E-001, E-003 | Module-local dependencies and separate transport files | Core import isolation regression; unchanged accepted core source |
| E-005, E-007 | Accepted deterministic service and explicit output evidence | HTTP deterministic output and no-key core regression tests |
| E-009, E-011, E-012 | Typed HTTP configuration/interfaces, bounded diagnostic logging | Ruff, pytest, compileall and expected/unexpected failure tests |
| E-004 (API reviewer interface only) | README runnable example and OpenAPI | HTTP contract checks; Streamlit reviewer interface remains Story 10.7 |

See `STORY_10_3.md` for exact gate results and limitations. No container,
local-model, live-provider, external deployment, scaling, queue/cache, or cloud
telemetry evidence has been added. Full requirement acceptance remains pending.


## Concrete Story 10.4 evidence — pending independent acceptance

| Requirement | Implementation | Tested evidence |
|---|---|---|
| C-005, C-006 | `execution.py` bounded `JobQueue` / `LocalExecution` | Fixed workers, pending capacity, saturation, states, success/failure, cancellation, timeout, startup/shutdown, invalid handles; `test_execution.py` |
| C-007 | `cache.py` explicit `InferenceCache`, TTL/LRU and hashed keys | Exact keys, hit/miss, TTL expiration, eviction, invalidation, concurrent access, counters and preserved deterministic evidence |
| C-009 | Reproducible local workload test | Two concurrent workers, eight cold calls, eight warm cache hits with zero additional runtime calls; actual batch timings in `STORY_10_4.md` |
| C-013 (local portion), E-012 | Queue/API lifecycle and controlled failures | Cleanup, surviving workers, cache defects, saturation 503, execution 504; accepted 10.2/10.3 regressions retained |
| C-014, E-008 | Pre-cache service admission, untrusted cached result revalidation | Runtime ceiling cannot be bypassed by prepopulated cache; bad evidence rejected; IDs/output grant no privileged authority |
| E-001, E-003, E-005, E-007, E-009, E-011 | Standalone standard-library application composition | No new dependency, no provider calls, separate HTTP/domain contracts, native gates and deterministic evidence |
| C-027 (partial only) | Bounded process-local backend behavior | Local invariants only; scalable-backend deliverable remains incomplete pending distributed/cloud and independent acceptance evidence |

No durable/distributed queue, distributed cache, C-004 orchestration, C-008 load
balancing, cloud performance, or production deployment is established here.

## Story 10.5 — local container integration; independently accepted

| Requirement | Implementation | Evidence status |
|---|---|---|
| C-002, C-020, C-023 | Multi-stage Dockerfile, allowlisted context, repeatable container acceptance command | Four fast artifact contracts and actual local image build/container acceptance pass |
| C-003, C-013, C-014 (partial only) | Direct Uvicorn startup, readiness probe, non-root execution, read-only source, no embedded application credentials | Effective UID 10001, separate liveness/readiness and Docker health, deterministic HTTP inference, safe invalid/malformed requests, targeted runtime content/permission checks, SIGTERM exit 0 and cleanup |
| E-001, E-005, E-007, E-009 | Module-only context, deterministic defaults, classified facts, separate integration gate | 160 tests and native gates pass; LOCAL CONTAINER INTEGRATION evidence with deterministic inference; no live-provider/cloud success claimed |

Human-supplied independent acceptance applies to commit
`1a010ca82bb88b90f2358af0bf7417f62d192d39`. See `STORY_10_5.md` for historical
implementation evidence. No broader deliverable is completed solely from local Docker evidence.
Azure deployment, Azure Container Apps orchestration, Azure Monitor, load balancing,
distributed queue/cache, CI/CD, production SLA evidence and overall C-026/C-027
completion remain deferred. Full-module Definition of Done stays unchanged.


## Concrete Story 10.6 evidence — pending independent acceptance

| Requirement | Implementation | Evidence and limit |
|---|---|---|
| C-011 (application side) | `telemetry.py` JSON sink, fixed event/status schema, internal snapshots | `test_telemetry.py`, local demo and container telemetry checks; no external pipeline delivery claim |
| C-013 (local operational foundation) | HTTP/worker monotonic durations, outcomes, readiness and occupancy | Backpressure, timeout, cancellation, failure and failure-isolation tests; no production reliability/SLA claim |
| C-014, E-008 | Field allowlist, correlation digests, fixed failure categories, no bodies/stacks/exception text | Adversarial headers/IDs/prompts/exception tests; telemetry grants no authority; secret detection is not claimed |
| E-001, E-003, E-005, E-007 | Standard-library boundary beneath HTTP/UI/cloud; module-local deterministic demo | No new runtime dependencies or cross-module coupling; local deterministic evidence |
| E-009, E-011, E-012 | Typed interfaces, fail-fast gates and tested telemetry failure boundaries | Exact gate results and ordered completion assessment in `STORY_10_6.md` |
| C-025 | Future adapter to event sink and aggregate snapshot | **DEFERRED**: actual Azure Monitor integration requires later real Azure evidence |

C-026/C-027 overall completion remains deferred. Azure deployment, Container Apps,
load balancing, distributed queue/cache, CI/CD and production traffic/SLA evidence
are deferred. The unified Streamlit reviewer UI belongs to Story 10.7.


## Concrete Story 10.7 evidence

Story 10.6 independent acceptance was supplied by the human for
`dabccead1b19e693f60f7fd7feef72dce9a0acb7` (local deterministic/container only).

| Requirement | Implementation | Evidence and limit |
|---|---|---|
| E-002 | `ui/app.py`, optional reviewer dependency group | Native AppTest and launched browser review; local Streamlit only |
| E-003 | Framework-independent `reviewer.exercise` calls accepted service/queue/cache/telemetry | Real cold/warm jobs, authoritative contract validation; no algorithm duplication |
| E-004 | Results, cache counters, queue outcomes, correlated events, readiness and evidence tabs | Reviewer-visible deterministic working results; no cloud completion claim |
| E-005, E-007 | Default no-key operation, explicit local and recorded container labels | No provider calls; planned Azure targets visibly deferred |
| E-008, E-012, C-014 (presentation) | Bounded native inputs, domain validation, safe output primitives and fixed errors | Invalid-input, defect minimization, capacity/deadline and rerun tests |
| E-001, E-009, E-011 | Module-local packaging, typed adapter, native gates | Story 10.7 verification record; Docker dependency separation regression |

Existing queue/cache/telemetry course evidence gains a presentation surface only.
CI/CD, Azure Container Apps deployment, Azure Monitor delivery, production load
balancing, distributed queue/cache, production traffic/SLA, live providers/E-006,
and final C-026/C-027 acceptance remain deferred. Story 10.8 status is recorded below.


## Story 10.8 implementation

Module-local fail-fast CI/CD specification, deterministic materializer, native
quality/container runner, bounded metadata and data-only promotion/rollback
contract are implemented. See [CI/CD](CI_CD.md) and [Story 10.8](STORY_10_8.md).
C-010/C-021 have local CI/CD contract evidence only; C-003/C-013/C-014/C-015/C-017
receive partial pipeline discipline evidence. Root workflow installation and actual
GitHub execution are deferred. Azure deployment and full C-026/C-027 remain deferred.

## Story 10.9 repository-side implementation

| Requirement | Implementation | Evidence boundary |
|---|---|---|
| C-003, C-004, C-008, C-024 | Native ARM app/environment, restricted managed HTTPS ingress, HTTP activation, min 0/max 2 | Offline contract/fixture tests plus M2 point-in-time cloud acceptance of the deployed single-revision app (configuration/revision/health/HTTPS gates); scaling/load-distribution demonstration remains deferred |
| C-010, C-021 | Accepted fail-fast pipeline retained; tested image ID to immutable registry manifest binding; human publication workflow | Local contract only; hosted Environment/OIDC deployment remains separately authorized |
| C-011, C-025 | Managed environment Log Analytics connection, fixed correlated aggregate KQL and bounded receipt gate | Deterministic fixture transport/query tests plus M2 correlated Azure Monitor receipt gate passed (point-in-time); no continuous-monitoring/SLA claim |
| C-012, E-010 | Basic registry, minimal Consumption compute, bounded replicas, retention/daily ingestion settings, explicit group teardown | Configuration tests and runbook; no dollar-cap, incurred-cost or completed-teardown claim |
| C-013, C-014, E-008, E-012 | Accepted probes/graceful shutdown, /32 ingress, no registry password, approved pull-only identity, fail-closed observations, minimized errors | Adversarial/failure-path tests; human approved exactly one identity with registry-only AcrPull, no broader runtime roles/admin credentials |
| E-001, E-003, E-005, E-007, E-009, E-011 | Standalone typed data contracts and read-only collector; accepted deterministic application unchanged | Offline/local gates; no live-provider, distributed cache/queue or final production acceptance |

See [Story 10.9](STORY_10_9.md) for gates and actual evidence. Templates, fixture
responses, synthetic revisions and successful local Docker acceptance cannot
establish genuine cloud deployment. The separately authorized M2 live
verification below is the accepted genuine point-in-time cloud evidence; its
provenance limitation and the C-026/C-027 deferral remain explicit.

## Story 10.9 M2/M3 verified and accepted evidence (published commit `63d194a`)

The five-file candidate (`scripts/azure_deployment.py`, `tests/test_azure.py`,
`src/module10_ai/reviewer.py`, `tests/test_reviewer.py`, `ui/app.py`) was
committed and pushed to the remote branch `origin/isolated/module-10` at
`63d194a856520df4ce85a34d6d527b8c54cc30b7` with 1155 tests passing on the
accepted bytes. The following rows record verified live-cloud and accepted
reviewer-console evidence without converting point-in-time results into
completion claims.

| Requirement | Verified/accepted evidence | Explicit boundary |
|---|---|---|
| C-004, C-008, C-024 (partial) | M2 cloud acceptance 8/8 checks on the deployed South Central US revision: inventory/configuration, registry digest, revision health, HTTPS health, deterministic inference, bounded rejection | Point-in-time only; no scaling/load-distribution demonstration; no SLA or current-state claim |
| C-011, C-025 (receipt) | `azure_monitor_receipt` gate passed via fresh correlated aggregate KQL against the owned workspace | Point-in-time receipt only; no continuous-monitoring pipeline or SLA claim |
| C-019 (deployed API) | HTTPS deterministic inference and bounded 422 rejection verified against the live deployed revision | Unauthenticated API restricted by reviewed /32 ingress; point-in-time |
| E-002, E-003, E-004 (M3) | Streamlit console plus framework-independent `cloud_evidence_report` adapter; operator-supplied evidence pathway independently accepted (Builder/reviewer/reciprocal loop) | Presentation-only; reads one operator-typed file read-only; no Azure CLI/network/deployment operation; invalid evidence fails closed |
| Provenance (C-026 precondition) | UNRESOLVED: binding of the tested local Docker content ID to the published registry manifest digest and accepted revision was not established at M2 acceptance | Open dependency; no provenance claim is made anywhere |
| C-026, C-027 | Explicitly deferred in formal M2 acceptance | Story 10.11 deliverables; not closable by M2/M3 evidence |
| C-012, E-010 (teardown) | Cost configuration verified; teardown runbook exists | Teardown of the validated dedicated resource group is a human-controlled action with no module-local execution record; requires fresh authorization |

## Story 10.10 implementation — operational readiness (offline deterministic)

| Requirement | Implementation | Evidence boundary |
|---|---|---|
| C-015 | Codified deployment-readiness checklist (eight accepted M2 gate items + three carried-open items) validated fail-closed by `module10_ai.operations` | Offline checklist exercise; consistency is not deployment authority; no live checklist run |
| C-016 | Incident scenario register (five fixed scenarios, per-scenario observation allowlists, fixed read-only guidance); live diagnostics reuse the accepted read-only verifier/KQL surface | Offline classification exercise; no live incident drill performed |
| C-017 | Data-only rollback-plan validator bound to `ci/promotion.json` (accepted triggers, post-rollback checks, execution authority, `deployment_authorized=false`, provenance precondition `unresolved`) | Plan validation exercised; ACTUAL ROLLBACK EXECUTION NOT VERIFIED; execution remains operator-gated |
| C-018 | Labeled SLO register enforcing measured/proposed/illustrative discipline (measured requires a bounded measurement and a real source) | Register mechanism exercised; no live SLO measurement exists |
| C-012 (share) | Configuration-bounded cost register (verified↔observed-configuration, assumption↔operator-judgment, optional bounded budget threshold, no dollar amounts) | Configuration evidence only; no billing review performed |
| C-013, C-014 (share) | Reliability posture in incident guidance; security carried by checklist gates and unchanged verifier boundaries | Accepted failure-path tests remain the reliability/security evidence base; no new security surface |
| E-007, E-008, E-009, E-010, E-011, E-012 | Deterministic fail-closed validators with fixed sanitized errors, native gates, zero new footprint, typed interfaces, tested failure paths | 30 new focused cases; full suite 1185 passed; OFFLINE DETERMINISTIC evidence only |

See [Story 10.10](STORY_10_10.md) and [operational runbooks](OPERATIONS.md).
VALIDATED ROLLBACK PLAN IS NOT AUTHORIZED EXECUTION; live operational
exercises (incident drills against the deployed app, rollback execution,
live SLO attainment) require fresh explicit human authorization and an
existing cloud footprint. M2 acceptance remains point-in-time 8/8 with
provenance UNRESOLVED; actual rollback execution is NOT VERIFIED; C-026/C-027
remain deferred to Story 10.11.

## Story 10.11 implementation — S11-C01 local implementation (live acceptance pending)

| Requirement | Implementation | Evidence boundary |
|---|---|---|
| C-004, C-008, C-024 (amendment) | Approved two-unit contract: separate reviewer Container App reusing the environment/registry/workspace/pull identity, 0.5 CPU / 1 GiB, min 1 / max 1, digest-bound image, same /32 HTTPS ingress, Streamlit health probes | Offline contract/fixture tests; NO live deployment or scaling evidence yet |
| E-002, E-004 (hosted) | Dedicated reviewer image (Dockerfile.reviewer, locked reviewer group, non-root, headless console, hosted server-path evidence access disabled) + reviewer container acceptance test | Local container acceptance pending Docker availability; hosted console NOT yet deployed; personal human demonstration pending |
| C-010, C-021 (hosted validation) | Module-specific validation-only workflow prepared at `.github/workflows/module-10-validation.yml` (read-only token, path isolation, pinned actions, no credentials/deployment/registry) | Prepared locally; HUMAN persistence and hosted execution NOT verified |
| C-017 (rollback readiness) | Mode-consistent rollback mechanism documented: verified-digest redeployment (Single revision mode) with the five post-rollback checks re-run; NO rollback without a verified target | Runbook only; live execution pending |
| Live session prerequisites | 15-step consolidated live runbook (provenance, scaling, distribution, rollback, incident, SLO, checklist, personal demo, cost/teardown disposition) | Runbook only; all live exercises remain LIVE_VERIFICATION_REQUIRED |
| E-006 / BYOK | Explicitly deferred by human decision (recorded, not silently waived); no provider/key surface exists or was added | Deferred disposition recorded in README and this row |
| C-026, C-027 | Deferred to the post-Chunk-A acceptance record | Not closable by local implementation |

## Planned Story 10.9 recovery-authorization evidence (R0 planning, not complete)

| Requirement | Planned evidence |
|---|---|
| RE-001 | `src/module10_ai/recovery_authorization.py` + `tests/test_recovery_authorization.py` (64 focused tests; committed) — structural scope only |
| RE-002 | Planned R1: trust-anchor loader + signature-verification tests; independent review gate |
| RE-003 | Planned R2: approval artifact loading + digest/version binding tests; independent review gate |
| RE-004 | Planned R3: durable replay ledger tests incl. concurrent/crash behavior; independent review gate |
| RE-005 | Planned R4: recovery planner with negative-plan failure tests; independent review gate |
| RE-006 | Planned R5: recovery executor with fixed mutation family, operator confirmation and telemetry tests; fresh live authorization required |
| RE-007 | Planned R5/R6: outcome verification reusing `validate_state`/HTTPS/Monitor contracts + exclusive-create audit; reviewer close-out |
| RE-008 | Documented protected Windows trust boundary; no repository or module-side key access permitted |

Planned evidence is never represented as completed on these rows until the
corresponding implementation, gates, and independent review have occurred.
No Azure, signing, grant-issuance, or deployment evidence exists on any of
these rows today.

## Story 10.11 Step 443 — E-006 live BYOK (pending hosted and genuine live-provider acceptance)

Supersedes the earlier "E-006 / BYOK explicitly deferred" row: that deferral was
not a waiver.

| Requirement | Implementation | Evidence boundary |
|---|---|---|
| E-005 | Offline deterministic remains the default; provider SDKs load only for a live runtime | `test_live.py`, existing deterministic suites |
| E-006 | `live.py`, `RuntimeConfig(mode="live")`, `reviewer.live_exercise`, console live mode | Real SDKs against transport doubles only; **no genuine provider call has been made** |
| E-007 | `EvidenceClass.LIVE_PROVIDER and EvidenceClass.MOCKED_PROVIDER`; `mocked-provider`/`none` report labels | Classification tests; hosted live evidence pending |
| E-008, C-014 | Schema-exact selection of submitted words; no tools; sanitized failures | Adversarial output, credential and cache isolation tests |
| C-005–C-007, C-011, C-012, C-013 (live path) | Existing queue, scoped cache keys, telemetry, deadlines, response and concurrency ceilings, zero retries | Deterministic and transport-double evidence; live latency and cost remain unmeasured |
| E-003, ADR-001 | Console calls application services; HTTP API stays deterministic-only | API rejection tests; HTTP live exposure not implemented |

Design, limits and the pending live runbook: [LIVE_BYOK.md](LIVE_BYOK.md).
C-026/C-027 are unchanged and not closed by this work.

## Step 444.1 current evidence

The published Community Cloud console on `3a4a31f` demonstrated default
OFFLINE operation and human-operated LIVE BYOK with OpenAI and Anthropic.
Each hosted provider run reported one validated call and a cold miss followed
by a warm hit. See [LIVE_BYOK.md](LIVE_BYOK.md).

On December 4, 2026, the separate deterministic Azure FastAPI deployment
exercised source `3a4a31fac32950bf53986ccdc1677528bd35e47b`, image index
`sha256:120ad977fb7549dae1c841d4cf2fa7a1e4e80109f85d395b082885b223096ca4`,
revision `m10-api-dm10ta17oct--0000011`. Local tested, registry and deployed
identities agree. The native verifier passed eight checks, including correlated
Azure Monitor receipt. The bounded workload returned 5,600 HTTP 200 responses
with no transport errors or retries and a 62 ms client p95. Six scale samples
showed two replicas. The logged successful completions were 3,333 and 2,155
during overlapping service intervals. The logged count is 112 lower than the
client success count (2.0%). The cause is undetermined and these aggregate
figures do not establish request-by-request correspondence. The two observed
replicas independently establish load distribution.

| Requirement | Current disposition and evidence boundary |
|---|---|
| C-001, C-019, C-022 | FastAPI HTTP contract and readiness/liveness tests, checked local Docker API, deployed deterministic Azure API with HTTPS inference and bounded rejection. |
| C-002, C-020, C-023 | API and reviewer Docker units and native acceptance contracts. Historical images and the exercised API image are preserved by digest. |
| C-003, C-004, C-024 | Digest-bound Azure deployment, restricted ingress, managed identity, health, revision and horizontal scaling evidence. |
| C-005, C-006, C-007 | Bounded asynchronous workers, process-local queue and TTL cache, failure-path and cold/warm tests, hosted cold/warm evidence. |
| C-008, C-009 | Accepted for the bounded two-replica Azure exercise. Client latency and replica event counts support different claims. |
| C-010, C-021 | Fail-fast build and container gates, hosted GitHub validation for `3a4a31f`, and a human-controlled digest-bound Azure publication and deployment lab. |
| C-011, C-025 | Structured operational events and genuine correlated Azure Monitor receipt. The standalone console displays local events. |
| C-012 | Bounded workload and live-provider cost controls, small Azure footprint, recorded cost review, suspended applications, a documented teardown procedure and an approved controlled retention. Final billing remains separate. |
| C-013, C-014 | Health and graceful shutdown, bounded admission, fail-closed contracts, protected credentials and least-privilege Azure configuration. Security acceptance of any new release depends on its candidate checks. |
| C-015 | Deployment-readiness register and operator preflight, ARM validation, digest and native acceptance evidence for the exercised deployment. |
| C-016 | Tested incident classification plus operator guidance based on actual signals. |
| C-017 | Validated rollback strategy with verified digest and post-rollback checks. The latest run preserved a restore target and did not invoke rollback. |
| C-018 | Measured bounded latency and receipt plus proposed service objectives and operational limitations. |
| C-026 | Historical production-ready deterministic API deployment is supported within the exercised application, configuration and time window. Azure reviewer and standalone hosted BYOK evidence refer to separate deployment units. The human operator accepted the later application release; the Azure evidence stays with `3a4a31f`. |
| C-027 | Accepted as a horizontally scalable backend within the bounded Azure exercise, with per-process queue/cache semantics. |

Latest recorded Azure disposition was API scaled to zero and reviewer stopped
on December 4, 2026. This does not establish current live resource state.
The standalone Streamlit service has no dependency on those Azure applications.
The console changes were then published as `a1e58ab`; hosted validation of that
push succeeded and a hosted offline check passed. The Azure evidence above
applies to `3a4a31f`, not to the upgraded dependency set of `a1e58ab`.

**Final Azure disposition (Step 444.4): controlled retention.** The human
authorized keeping the existing resource group and its six resources, with no
deletion, and accepted an estimated registry expense of about USD 5 per month,
subject to actual billing and usage charges. This replaces the planned teardown.
No retention end date or review date was stated. A read-only check on
December 4, 2026 found the reviewer stopped and the API at zero replicas with a
minimum of zero; traffic from its allowed address can start it and add charges.
The human operator then accepted the application release; see
[final release reconciliation](#final-release-reconciliation).

RE-001 retains structural validation. The human deferred RE-002 through RE-007.
Those stages are unimplemented and unsatisfied, and they no longer block release
or Azure disposition. RE-008 retains its existing protected trust boundary.

## Final release reconciliation

This section is the current status. Earlier sections are checkpoint records and
keep the wording that was true when written.

**Course requirements.** C-001 through C-027 are reconciled in
[current evidence](#step-4441-current-evidence): four topic groups, the three labs
(C-019 to C-021), the four required technologies (C-022 to C-025) and the two
deliverables (C-026, C-027). C-008, C-026 and C-027 are independently accepted
within the stated exercise boundaries.

| Item | Record |
|---|---|
| Independent technical acceptance | Step 444.1 correction and Step 444.2 reciprocal acceptance; 1,413 tests passed |
| Application release | Published `9652cd28b39bf424d66723bc5477fb010fcbd377`; accepted by the human operator |
| Visual design and Reset | Approved by the human operator |
| Hosted LIVE BYOK | OpenAI and Anthropic, human-operated on `3a4a31f` |
| Azure scale exercise | December 4, 2026 on `3a4a31f`: 8/8, 5,600 successful requests, 62 ms p95, 3,333 and 2,155 completions on two replicas, 112-entry difference unexplained |
| Rollback and restoration | December 3, 2026 (Step 441): incremental deployments of the previous and then the accepted API digest, each with native verifier 8/8. Predates the December 4 revision |
| Azure disposition | Controlled retention; about USD 5 per month registry estimate, subject to actual billing and usage |
| Deferred | RE-002 through RE-007: unimplemented and unsatisfied |

No claim is made of commercial production readiness, telemetry completeness, SLA
attainment, or distributed queue and cache behavior. The Azure results do not
extend to the upgraded dependency set of the later release.
