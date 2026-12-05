"""Native Streamlit presentation; application authority lives in module10_ai."""

import asyncio
import base64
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
APP_TITLE = "Enterprise AI Performance & Operations Console"
DEFAULT_TEXT = "Beta alpha beta gamma"
DEFAULT_LIMIT = 3
# Approved DM AI Engineering artwork, resolved beside this source file.
ASSETS = Path(__file__).resolve().parent / "assets"
TECHNOLOGIES = ("FastAPI", "Docker", "Azure Container Apps", "Azure Monitor", "GitHub Actions",
                "Streamlit", "OpenAI", "Anthropic")
# Approved presentation. Base colors live in .streamlit/config.toml; this covers only
# what the theme cannot express. Static markup: no user or provider data enters it.
STYLE = """<style>
.m10-eyebrow {color:#A3B8D0; font-size:0.8rem; font-weight:600; letter-spacing:0.08em;
  text-transform:uppercase; margin:0}
.m10-byline {color:#C5CBD5; font-size:1.05rem; line-height:1.6; max-width:52rem; margin:0}
.m10-label {color:#A3B8D0; font-size:0.75rem; font-weight:600; letter-spacing:0.08em;
  text-transform:uppercase; margin:0 0 0.5rem 0}
.m10-tech {border-top:1px solid #303640; border-bottom:1px solid #303640; padding:0.75rem 0}
.m10-chips {display:flex; flex-wrap:wrap; gap:0.5rem; list-style:none;
  margin:0 !important; padding:0 !important}
.m10-chips li {background:#202632; color:#E0E6F0; border:1px solid #303640; border-radius:999px;
  font-size:0.85rem; padding:0.2rem 0.75rem; margin:0 !important}
[data-testid="stForm"] {background:#1A1D25; border-color:#303640; border-radius:0.75rem}
.m10-footer {display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between;
  gap:1rem 2rem; background:#000f1f; border:1px solid #1565A8; border-radius:0.75rem;
  padding:0.75rem 1.25rem}
.m10-brand {display:flex; align-items:center; gap:1rem}
.m10-brand img {width:103px; height:auto}
.m10-name {color:#FFFFFF; font-weight:700; font-size:1.2rem; line-height:1.4;
  border-left:1px solid #1565A8; padding-left:1rem}
.m10-name span {display:block; color:#C5CBD5; font-weight:400; font-style:italic;
  font-size:1.05rem}
.m10-links {display:flex; flex-wrap:wrap; gap:0.75rem 1.75rem}
.m10-footer a {display:inline-flex; align-items:center; gap:0.5rem; color:#33CCFF !important;
  font-size:1.15rem; font-weight:600; line-height:1.5; text-decoration:underline}
.m10-footer a:hover {color:#FFFFFF !important}
.m10-footer a:focus-visible {outline:2px solid #33CCFF; outline-offset:4px}
.m10-footer a img {width:1.5rem; height:1.5rem}
</style>"""
# Fixed author destinations and icon paths for the footer.
FOOTER_LINKS = (
    (
        "GitHub",
        "https://github.com/dmortalla/dm-aiep-agent-engineering/tree/main/module-10",
        "M12 .5a12 12 0 0 0-3.8 23.4c.6.1.8-.3.8-.6v-2c-3.3.7-4-1.6-4-1.6-.6-1.4-1.3-1.8-1.3-1.8"
        "-1.1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1.1 1.8 2.8 1.3 3.5 1 .1-.8.4-1.3.8-1.6"
        "-2.7-.3-5.5-1.3-5.5-5.9 0-1.3.5-2.4 1.2-3.2-.1-.3-.5-1.5.1-3.2 0 0 1-.3 3.3 1.2"
        "a11.5 11.5 0 0 1 6 0c2.3-1.5 3.3-1.2 3.3-1.2.6 1.7.2 2.9.1 3.2.8.8 1.2 1.9 1.2 3.2"
        " 0 4.6-2.8 5.6-5.5 5.9.4.4.8 1.1.8 2.2v3.3c0 .3.2.7.8.6A12 12 0 0 0 12 .5z",
    ),
    (
        "LinkedIn",
        "https://www.linkedin.com/in/darrell-mortalla-77857012a",
        "M3 9h4v12H3zM5 3a2.3 2.3 0 1 1 0 4.6A2.3 2.3 0 0 1 5 3zm5 6h3.8v1.7"
        "c.5-1 1.8-2 3.8-2 4 0 4.7 2.6 4.7 6V21h-4v-5.6c0-1.3 0-3-1.9-3"
        "s-2.2 1.4-2.2 2.9V21h-4z",
    ),
    (
        "Portfolio",
        "https://dmortalla.dev",
        "M9 3h6a2 2 0 0 1 2 2v1h3a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8"
        "a2 2 0 0 1 2-2h3V5a2 2 0 0 1 2-2zm0 3h6V5H9z",
    ),
)


def icon_uri(path: str) -> str:
    """Encode one fixed icon path; Streamlit's sanitizer removes inline SVG."""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#33CCFF">'
           f'<path d="{path}"/></svg>')
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("ascii")).decode("ascii")


def brand_footer() -> None:
    """Render the author signature from fixed values and the local logo only."""
    logo = base64.b64encode((ASSETS / "ad-astra-logo.png").read_bytes()).decode("ascii")
    links = "".join(
        f'<a href="{url}" target="_blank" rel="noopener noreferrer">'
        f'<img src="{icon_uri(icon)}" alt="">{label}</a>'
        for label, url, icon in FOOTER_LINKS)
    st.html(
        '<footer class="m10-footer"><div class="m10-brand">'
        f'<img src="data:image/png;base64,{logo}" alt="DM Ad Astra logo">'
        '<div class="m10-name">Darrell Mortalla<span>Independent AI Engineering</span></div>'
        f'</div><nav class="m10-links" aria-label="Author links">{links}</nav></footer>')


def form_key(name: str) -> str:
    """Identify the active form and inputs, remounting drafts on Reset."""
    return f"{name}_reset" if st.session_state.get("form_reset_slot", False) else name


def take_credential() -> None:
    """Move the submitted key out of widget state and reset the per-run consent."""
    st.session_state.pending_key = st.session_state.get(form_key("live_key"), "")
    st.session_state.pending_consent = st.session_state.get(form_key("live_consent"), False)
    clear_credential()


def clear_credential() -> None:
    """Drop a typed key so it can never be sent to a newly selected provider."""
    st.session_state[form_key("live_key")] = ""
    st.session_state[form_key("live_consent")] = False


def reset_console() -> None:
    """Return inputs, results and telemetry to their initial state without executing.

    The execution mode and provider/model selection are kept. Change the form
    and widget identities so Streamlit discards pending browser-side drafts.
    """
    for name in ("offline_text", "offline_limit", "live_text", "live_limit",
                 "live_key", "live_consent"):
        st.session_state.pop(form_key(name), None)
    st.session_state.form_reset_slot = not st.session_state.get("form_reset_slot", False)
    for name in ("pending_key", "pending_consent", "report", "live_report", "cloud_evidence"):
        st.session_state.pop(name, None)
    st.session_state.evidence_path = ""


def render_reset() -> None:
    """Clear the console without submitting either form's pending values."""
    st.button("Reset", on_click=reset_console,
              help="Clear inputs, results, key and consent. No provider call.")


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


st.set_page_config(page_title=f"Module 10 · {APP_TITLE}",
                   page_icon=str(ASSETS / "favicon.png"), layout="wide")
st.html(STYLE)
st.image(str(ASSETS / "brand-header.png"), width="stretch", output_format="PNG",
         alt="DM AI Engineering. Enterprise AI/ML and Agentic Systems. "
             "Reliability, Safety, Observability.")
st.html('<p class="m10-eyebrow">Module 10 · Deployment &amp; Production AI Systems</p>')
st.title(APP_TITLE)
st.html('<p class="m10-byline">Deploy, execute, scale and monitor AI workloads through bounded '
        'asynchronous processing, intelligent caching, live model inference and production '
        'observability.</p>')
st.html('<div class="m10-tech"><p class="m10-label">Module technologies</p><ul class="m10-chips">'
        + "".join(f"<li>{name}</li>" for name in TECHNOLOGIES) + "</ul></div>")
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
        "the default; live AI runs only when you select it and supply your own key. See "
        "Evidence & limits for the recorded hosted and Azure exercises.")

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
        with st.form(form_key("inference"), enter_to_submit=False):
            text = st.text_area("Text to analyze", value=DEFAULT_TEXT, max_chars=4096,
                                key=form_key("offline_text"),
                                help="Local lexical analysis. Do not enter sensitive data.")
            limit = st.slider("Keyword limit", 1, 10, DEFAULT_LIMIT, key=form_key("offline_limit"))
            submitted = st.form_submit_button("Run cold + warm jobs", type="primary")
        render_reset()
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
            "Live runs are billed by the provider to your key. When you select Run live inference, "
            "your text and key go to this app's server. The key is used from memory for one "
            "run and sent only to the selected provider. It is not written to files, logs or "
            "caches. "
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
        with st.form(form_key("live"), enter_to_submit=False):
            text = st.text_area("Text to analyze", value=DEFAULT_TEXT, max_chars=4096,
                                key=form_key("live_text"), help="Sent to the selected provider.")
            limit = st.slider("Keyword limit", 1, 10, DEFAULT_LIMIT, key=form_key("live_limit"))
            st.text_input("Provider API key", type="password", key=form_key("live_key"),
                          autocomplete="off", max_chars=512,
                          help="Cleared from this field as soon as you submit.")
            st.checkbox("I accept the provider charges for this one run",
                        key=form_key("live_consent"))
            st.form_submit_button("Run live inference", type="primary", on_click=take_credential)
        render_reset()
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

    st.divider()
    st.subheader("Production Operations & Governance")
    st.caption("Operational procedures and verified engineering practices.")

    operations_url = (
        "https://github.com/dmortalla/dm-aiep-agent-engineering/"
        "blob/main/module-10/docs/OPERATIONS.md"
    )

    with st.container(border=True):
        st.markdown(
            f"**[Deployment Readiness Checklist]"
            f"({operations_url}#1-deployment-readiness-checklist-c-015)**"
        )
        st.caption("Eight deployment acceptance gates.")

        st.markdown(
            f"**[Incident Response Runbook]"
            f"({operations_url}#2-incident-response-c-016)**"
        )
        st.caption("Five operational incident scenarios and diagnostic guidance.")

        st.markdown(
            f"**[Rollback & Recovery Strategies]"
            f"({operations_url}#3-rollback-validation-c-017)**"
        )
        st.caption("Verified image rollback and service restoration.")

        st.markdown(
            f"**[SLA/SLO Considerations]"
            f"({operations_url}#4-slo-register-c-018-and-cost-register-c-012-share)**"
        )
        st.caption("Service-level objectives and performance measurement.")

        st.markdown(f"[View complete operational runbook]({operations_url})")

with evidence:
    st.subheader("Execution modes")
    st.write("Offline deterministic (default): no keys, no AI-provider charges. Live BYOK "
             "(opt-in): real provider call with your key; only a validated answer is labeled "
             "live-provider. The hosted exercise history below identifies the published revision.")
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
            "Exact acceptance artifact path", key="evidence_path",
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
    st.subheader("Hosted console and Azure exercise history")
    st.write("The standalone Streamlit console runs offline by default. On published revision "
             "3a4a31f, the human operator completed hosted LIVE BYOK exercises with OpenAI "
             "gpt-6-luna and Anthropic claude-haiku-5-5. Each used one provider call, followed "
             "by a warm cache hit.")
    st.write("The separate deterministic FastAPI image from 3a4a31f passed all eight native "
             "Azure checks on December 4, 2026, including Azure Monitor receipt. The bounded "
             "load exercise returned 5,600 successful client responses with 62 ms p95. Two "
             "replicas logged 5,488 successful completions. The difference of 112 has no "
             "established cause. Queue and cache state are process-local.")
    st.caption("After the exercise, the Azure API scaled to zero and the Azure reviewer "
               "stopped. This standalone console uses local telemetry and has no connection "
               "to those applications. The exercise establishes point-in-time behavior.")
    st.caption("The human operator chose controlled retention of the Azure resources instead "
               "of teardown; registry and usage charges can continue. Recovery requirements "
               "RE-002 through RE-007 are deferred and unimplemented. The human operator "
               "accepted the application release. The Azure results apply to 3a4a31f, "
               "not to this console's later dependency versions.")

# Required exact attribution, rendered at the bottom of the application outside
# all tab-specific content, in both local and hosted modes.
st.divider()
st.caption("Developed from Techademy AI Engineering program requirements. "
           "Independent implementation, engineering enhancements, and deployment.")
brand_footer()
