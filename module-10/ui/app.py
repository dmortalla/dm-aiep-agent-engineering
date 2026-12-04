"""Native Streamlit presentation; application authority lives in module10_ai."""

import asyncio
import os
import sys
from pathlib import Path

import streamlit as st

# Source-layout hosts (such as Streamlit Community Cloud) do not install the
# project package, so make the sibling src/ directory importable. Appended, so
# an installed package or PYTHONPATH entry keeps precedence; added once per process.
SOURCE_ROOT = str(Path(__file__).resolve().parents[1] / "src")
if SOURCE_ROOT not in sys.path:
    sys.path.append(SOURCE_ROOT)

from module10_ai.live import MAX_OUTPUT_TOKENS, PROVIDER_TIMEOUT_SECONDS, PROVIDERS  # noqa: E402
from module10_ai.reviewer import cloud_evidence_report, exercise, live_exercise  # noqa: E402

# Hosted mode is set only by the reviewer deployment unit. It disables the
# operator-supplied evidence-file section because a hosted server must not
# read arbitrary server filesystem paths supplied through the browser.
HOSTED = os.environ.get("MODULE10_HOSTED", "") == "1"
OFFLINE_MODE = "Offline deterministic"
LIVE_MODE = "Live BYOK (your API key)"


def take_credential() -> None:
    """Move the submitted key out of widget state and reset the per-run consent."""
    st.session_state.pending_key = st.session_state.get("live_key", "")
    st.session_state.pending_consent = st.session_state.get("live_consent", False)
    clear_credential()


def clear_credential() -> None:
    """Drop a typed key so it can never be sent to a newly selected provider."""
    st.session_state.live_key = ""
    st.session_state.live_consent = False


def render_runs(report: dict) -> None:
    """Render the cold and warm executions; provider output is shown as plain text."""
    for index, run in enumerate(report["runs"], 1):
        with st.container(border=True):
            st.subheader(f"Execution {index}")
            st.text(f"{run['admission']} → {run['outcome']}")
            with st.container(horizontal=True):
                st.metric("Words", run["result"]["word_count"])
                st.metric("Cache hits", run["cache"]["hits"])
                st.metric("Cache misses", run["cache"]["misses"])
            st.caption("Keywords · untrusted data, no operational authority")
            st.text(", ".join(run["result"]["keywords"]))


st.set_page_config(page_title="Module 10 · Production-system Console",
                   page_icon=":material/monitoring:", layout="wide")
st.title("Production-system Console")
mode = st.radio("Execution mode", [OFFLINE_MODE, LIVE_MODE], horizontal=True, key="mode",
                on_change=clear_credential)
api_key = st.session_state.pop("pending_key", None)
consent = st.session_state.pop("pending_consent", False)
clear_credential()
LIVE = mode == LIVE_MODE
# Deterministic execution never needs AI-provider keys. Where this console runs
# is a deployment property: the local console costs no cloud money, while a
# hosted console (whatever platform hosts it) may incur infrastructure
# expenditure. The hosted flag never implies a specific cloud platform.
st.caption("MODULE 10  /  "
           + ("LIVE BYOK EXECUTION — YOUR PROVIDER KEY, YOUR PROVIDER CHARGES" if LIVE else
              "DETERMINISTIC EXECUTION — NO AI-PROVIDER KEYS")
           + "  /  "
           + ("HOSTED CONSOLE — INFRASTRUCTURE COSTS MAY APPLY" if HOSTED else
              "LOCAL CONSOLE — NO CLOUD COST"))
st.info("Exercise bounded AI execution, caching and telemetry. Offline deterministic mode is "
        "the default; live AI runs only when you select it and supply your own key. Azure cloud "
        "acceptance appears only from explicitly supplied, independently verified evidence.")

with st.expander("System path & review guide", expanded=True):
    st.write("Reviewer → application service → bounded async queue → TTL cache → "
             "deterministic or live provider runtime → provider-neutral telemetry")
    st.caption("The same application interfaces sit beneath the accepted FastAPI Docker unit, "
               "which stays deterministic-only. This console calls them locally; it does not "
               "query a running HTTP container.")
    st.write("Offline example: expect 4 words, beta/alpha/gamma, a cold cache miss and a warm "
             "cache hit. Live runs make one provider call; the warm job reuses it.")

demo, operations, evidence = st.tabs(["Run an exercise", "Operations", "Evidence & limits"])
st.session_state.setdefault("report", None)
st.session_state.setdefault("live_report", None)
with demo:
    if not LIVE:
        with st.form("inference"):
            text = st.text_area("Text to analyze", "Beta alpha beta gamma", max_chars=4096,
                                help="Local lexical analysis. Do not enter sensitive data.")
            limit = st.slider("Keyword limit", 1, 10, 3)
            submitted = st.form_submit_button("Run cold + warm jobs", type="primary")
        st.caption("Each click creates one isolated queue/cache, runs exactly two sequential "
                   "jobs, and closes all workers. Widget reruns only redisplay the last report.")
        if submitted:
            with st.spinner("Running bounded local exercise…"):
                st.session_state.report = asyncio.run(exercise(text, limit))
        report = st.session_state.report
        if report:
            if "error" in report:
                st.error(report["error"])
            else:
                st.success("Two jobs completed · local deterministic evidence")
                render_runs(report)
                st.caption("The warm result retains deterministic classification. Cache reuse "
                           "is measured by backend counters; no speedup or SLA is implied.")
    else:
        st.warning(
            "Live runs are billed by the provider to your key. Your text and key leave this "
            "browser: the key goes to this app's server, is used from memory for one run and is "
            "sent only to the selected provider. It is not written to files, logs or caches. "
            "Use a restricted, spend-limited key you can revoke, and no sensitive text.")
        provider = st.selectbox("Provider", list(PROVIDERS), key="live_provider",
                                format_func=lambda name: PROVIDERS[name].label,
                                on_change=clear_credential)
        options = {option.id: option for option in PROVIDERS[provider].models}
        model = st.selectbox("Model", list(options), key=f"live_model_{provider}",
                             on_change=clear_credential)
        chosen = options[model]
        st.caption(f"List price per million tokens: \\${chosen.input_price:g} input / "
                   f"\\${chosen.output_price:g} output (may change; the provider bill governs). "
                   f"One call per run, no retries, at most {MAX_OUTPUT_TOKENS} output tokens, "
                   f"{PROVIDER_TIMEOUT_SECONDS:g} s time limit.")
        with st.form("live"):
            text = st.text_area("Text to analyze", "Beta alpha beta gamma", max_chars=4096,
                                key="live_text", help="Sent to the selected provider.")
            limit = st.slider("Keyword limit", 1, 10, 3, key="live_limit")
            st.text_input("Provider API key", type="password", key="live_key",
                          autocomplete="off", max_chars=512,
                          help="Cleared from this field as soon as you submit.")
            st.checkbox("I accept the provider charges for this one run", key="live_consent")
            st.form_submit_button("Run live inference", type="primary",
                                  on_click=take_credential)
        if api_key is not None:
            st.session_state.live_report = None
            try:
                with st.spinner("Calling the provider…"):
                    st.session_state.live_report = asyncio.run(live_exercise(
                        text, limit, provider=provider, model=model, api_key=api_key,
                        cost_accepted=consent))
            finally:
                del api_key
        report = st.session_state.live_report
        if report:
            st.caption(f"Last live attempt: {report['provider']} · {report['model']} · "
                       f"provider calls: {report['provider_calls']} · "
                       f"evidence: {report['evidence']}")
            if "error" in report:
                st.error(report["error"])
                st.caption("No deterministic result was substituted for this live attempt.")
            else:
                st.success(f"Provider answer validated · evidence: {report['evidence']}")
                render_runs(report)
                st.caption("Keywords were chosen by the model; the word count is computed by the "
                           "application. The warm job is a cache hit with no second charge. "
                           "Validation bounds the answer, it does not judge its quality.")

with operations:
    st.subheader("Local application observations")
    st.caption("Snapshots from the last exercise, not continuous monitoring or container state.")
    if report and "metrics" in report:
        ready = report.get("readiness_during_exercise", False)
        st.text(f"Worker readiness during exercise: {ready}"
                f" · Accepting after cleanup: {report['accepting_after_cleanup']}")
        st.write("Liveness means a process/service is alive. Readiness means its workers are "
                 "prepared for accepted work. The exercise is intentionally closed afterward.")
        with st.expander("Queue, cache and deadline configuration"):
            st.dataframe([report.get("configuration", {})], hide_index=True,
                         alt="Actual bounded execution configuration")
        st.caption("Pending capacity is bounded separately from workers. Saturated admission "
                   "rejects work; this two-job exercise does not deliberately saturate the queue.")
        st.metric("Telemetry failures", report["metrics"]["telemetry_failures"])
        st.dataframe(report["events"], hide_index=True,
                     column_order=["event", "status", "duration_seconds", "correlation_id"],
                     alt="Actual bounded application events, latency and correlation")
        with st.expander("Aggregate metrics & cleanup snapshot"):
            st.json(report["metrics"])
            st.json(report["queue_after_cleanup"])
        with st.expander("Structured event details"):
            st.json(report["events"])
    else:
        st.info("Run an exercise to collect actual queue, cache, readiness and telemetry evidence.")
    st.warning("Azure Monitor is not connected. These are local provider-neutral events.")

with evidence:
    st.subheader("Execution modes")
    st.write("Offline deterministic (default): no keys, no AI-provider charges. Live BYOK "
             "(opt-in): real provider call with your key; only a validated answer is labeled "
             "live-provider. Hosted live acceptance is not recorded here and is not claimed.")
    st.subheader("Verified locally")
    st.write("FastAPI service · deterministic AI runtime · bounded queue/concurrency · TTL cache · "
             "Docker deployment unit · provider-neutral telemetry · Streamlit reviewer console")
    with st.container(border=True):
        st.write("Recorded accepted container evidence — LOCAL CONTAINER")
        st.caption("Story 10.6 acceptance: dabccead1b19e693f60f7fd7feef72dce9a0acb7")
        st.write("Effective UID 10001; deterministic no-secret inference; health/readiness; "
                 "correlated minimized telemetry; graceful shutdown exit 0; container cleanup.")
        st.caption("Historical acceptance supplied by the reviewer. No live container status "
                   "is queried or claimed. Docker is not required for this console.")
    st.subheader("Azure cloud acceptance — operator-supplied evidence")
    if HOSTED:
        st.info("Operator-supplied evidence file loading is unavailable in the hosted "
                "console: a hosted server must not read server filesystem paths supplied "
                "through the browser. Supply the artifact to the locally run console "
                "instead; every other capability of this console works in hosted mode.")
    else:
        st.caption("Independent human verification writes one minimized JSON artifact (see "
                   "docs/AZURE_DEPLOYMENT.md). Paste that file's exact path; the console reads "
                   "only that one file read-only and never runs Azure CLI, network calls or "
                   "deployments. An existing file is not acceptance until it validates.")
        st.session_state.setdefault("cloud_evidence", None)
        evidence_path = st.text_input(
            "Exact acceptance artifact path",
            help="Full path to the verifier-written module10-azure-acceptance JSON file. "
                 "Single exact file only; no directory browsing.")
        if st.button("Load acceptance evidence"):
            st.session_state.cloud_evidence = cloud_evidence_report(evidence_path)
    st.session_state.setdefault("cloud_evidence", None)
    cloud = st.session_state.cloud_evidence
    if cloud and cloud["status"] == "verified":
        st.success("Independently verified Azure Container Apps acceptance — point in "
                   "time, no SLA or load-test claim.")
        with st.container(border=True):
            st.text(f"Verified at: {cloud['verified_at']}")
            st.text(f"Region: {cloud['region']}")
            st.text(f"Image (registry manifest identity): {cloud['image']}")
            st.text(f"Revision: {cloud['revision']}")
            st.text("Verifier gates passed: " + ", ".join(cloud["checks"]))
            st.text(f"Replica bounds (configuration): minimum "
                    f"{cloud['replicas']['minimum']} / maximum {cloud['replicas']['maximum']}")
            st.caption("Classification: AZURE CLOUD / DETERMINISTIC INFERENCE · "
                       "deployment_authorized=false: evidence grants no mutation authority.")
            st.caption("Evidence limitations (from the artifact):")
            for limitation in cloud["limits"]:
                st.text("· " + limitation)
            st.caption("Teardown: " + cloud["teardown"])
        if cloud["stale"]:
            st.warning("Point-in-time acceptance is more than 30 days old; treat it as "
                       "stale and do not claim a currently verified cloud state.")
    elif cloud:
        st.error(cloud["error"])
        st.caption("Evidence status: " + cloud["status"] + " · nothing was accepted for "
                   "display; supply a valid verifier-written artifact.")
    else:
        st.info("No cloud acceptance evidence loaded. The deterministic demonstration above "
                "is reproducible with the form in 'Run an exercise'; no Azure artifact is "
                "involved in it.")
    st.subheader("Deferred / not yet verified")
    if cloud and cloud["status"] == "verified":
        st.caption("Cloud acceptance above is operator-supplied point-in-time evidence; "
                   "this console still runs the local deterministic path by default.")
    else:
        st.warning(
            "No independently verified Azure acceptance artifact is loaded in this "
            "console instance, so no current cloud deployment state is asserted here. "
            "Azure Container Apps and Azure Monitor remain the accepted deployment and "
            "telemetry targets, and recorded operational history exists separately from "
            "this console: it executes the local deterministic path, does not query the "
            "separate deployed FastAPI service, and its telemetry is local, not Azure "
            "Monitor.")
    st.write("CI/CD · production load balancing · distributed queue/cache · production traffic · "
             "SLA attainment · independent hosted live-provider acceptance · "
             "final production deployment acceptance")
    st.caption("E-006 live BYOK is implemented in this console and awaits hosted verification "
               "and the personal human demonstration. C-026/C-027 final deliverables remain "
               "deferred. Local results do not prove production readiness.")

# Required exact attribution, rendered at the bottom of the application outside
# all tab-specific content, in both local and hosted modes.
st.divider()
st.caption("Developed from Techademy AI Engineering program requirements. "
           "Independent implementation, engineering enhancements, and deployment.")
