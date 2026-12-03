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

from module10_ai.reviewer import cloud_evidence_report, exercise  # noqa: E402

# Hosted mode is set only by the reviewer deployment unit. It disables the
# operator-supplied evidence-file section because a hosted server must not
# read arbitrary server filesystem paths supplied through the browser.
HOSTED = os.environ.get("MODULE10_HOSTED", "") == "1"

st.set_page_config(page_title="Module 10 · Production-system Console",
                   page_icon=":material/monitoring:", layout="wide")
st.title("Production-system Console")
# Deterministic execution never needs AI-provider keys. Where this console runs
# is a deployment property: the local console costs no cloud money, while a
# hosted console (whatever platform hosts it) may incur infrastructure
# expenditure. The hosted flag never implies a specific cloud platform.
st.caption("MODULE 10  /  DETERMINISTIC EXECUTION — NO AI-PROVIDER KEYS  /  "
           + ("HOSTED CONSOLE — INFRASTRUCTURE COSTS MAY APPLY" if HOSTED else
              "LOCAL CONSOLE — NO CLOUD COST"))
st.info("Exercise bounded AI execution, caching and telemetry. Live AI providers remain "
        "deferred; Azure cloud acceptance appears only from explicitly supplied, "
        "independently verified evidence.")

with st.expander("System path & review guide", expanded=True):
    st.write("Reviewer → application service → bounded async queue → TTL cache → "
             "deterministic runtime → provider-neutral telemetry")
    st.caption("The same application interfaces sit beneath the accepted FastAPI Docker unit. "
               "This console calls them locally; it does not query a running HTTP container.")
    st.write("Run the example: expect 4 words, beta/alpha/gamma, a cold cache miss and a warm "
             "cache hit. Inspect job outcomes and correlated events below.")

demo, operations, evidence = st.tabs(["Run an exercise", "Operations", "Evidence & limits"])
with demo:
    with st.form("inference"):
        text = st.text_area("Text to analyze", "Beta alpha beta gamma", max_chars=4096,
                            help="Local lexical analysis. Do not enter sensitive data.")
        limit = st.slider("Keyword limit", 1, 10, 3)
        submitted = st.form_submit_button("Run cold + warm jobs", type="primary")
    st.caption("Each click creates one isolated queue/cache, runs exactly two sequential jobs, "
               "and closes all workers. Widget reruns only redisplay the last report.")
    st.session_state.setdefault("report", None)
    if submitted:
        with st.spinner("Running bounded local exercise…"):
            st.session_state.report = asyncio.run(exercise(text, limit))
    report = st.session_state.report
    if report:
        if "error" in report:
            st.error(report["error"])
        else:
            st.success("Two jobs completed · local deterministic evidence")
            for index, run in enumerate(report["runs"], 1):
                with st.container(border=True):
                    st.subheader(f"Execution {index}")
                    st.text(f"{run['admission']} → {run['outcome']}")
                    with st.container(horizontal=True):
                        st.metric("Words", run["result"]["word_count"])
                        st.metric("Cache hits", run["cache"]["hits"])
                        st.metric("Cache misses", run["cache"]["misses"])
                    st.caption("Keywords · user-derived data, no operational authority")
                    st.text(", ".join(run["result"]["keywords"]))
            st.caption("The warm result retains deterministic classification. Cache reuse is "
                       "measured by backend counters; no speedup or SLA is implied.")

with operations:
    st.subheader("Local application observations")
    st.caption("Snapshots from the last exercise, not continuous monitoring or container state.")
    if report:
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
             "SLA attainment · live provider integration · final production deployment acceptance")
    st.caption("No API-key workflow exists. E-006 dual-mode completion and C-026/C-027 final "
               "deliverables remain deferred. Local results do not prove production readiness.")

# Required exact attribution, rendered at the bottom of the application outside
# all tab-specific content, in both local and hosted modes.
st.divider()
st.caption("Developed from Techademy AI Engineering program requirements. "
           "Independent implementation, engineering enhancements, and deployment.")
