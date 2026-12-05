# E-006 Live BYOK execution

The human operator completed the personal demonstration and both genuine hosted
LIVE BYOK exercises on published revision `3a4a31f`. Automated provider tests
continue to use transport doubles.

## History

Step 443 implements E-006, which earlier stories recorded as deferred.

## Design

| Concern | Behavior |
|---|---|
| Default | Offline deterministic: no key, no provider call, no provider SDK loaded |
| Opt-in | Select Live BYOK, enter a key, accept charges for that one run |
| Path | Console → `reviewer.live_exercise` → `InferenceService(mode="live")` → bounded queue → TTL cache → `LiveRuntime` → official SDK |
| Providers | Anthropic Messages and OpenAI Responses with fixed HTTPS endpoints and a model allowlist |
| Live model defaults | Claude Haiku 5.5 and GPT-6 Luna. Users may select the other allowlisted models. |
| Task | The model selects keywords from words present in the text; the application counts words |
| Bounds | One attempt, zero retries, 25 s provider / 28 s job / 30 s exercise deadlines, 4096 output tokens, 4096 input characters, 256 KiB response body, four concurrent provider attempts per process |
| Output | Untrusted: exact JSON schema, selection from the submitted words only, no tools, no authority |
| Fallback | None. A failure is shown as a failure; no deterministic or alternate-model substitution |
| Evidence | Validated real answers use LIVE_PROVIDER, transport doubles use MOCKED_PROVIDER, and failed reports use none. Local telemetry labels the attempt separately. |
| Cache | Per run; live keys include provider, model, prompt version and a random runtime scope, never the key |
| Telemetry | Existing fixed event schema; no provider, model, key, text or provider message |

Anthropic server-side refusal fallbacks are deliberately not enabled: they would
run a model the user did not select, at its price.

## Credential handling

The key is typed into a masked field, moved out of widget state on submit, held by
one runtime for one run and sent only to the selected provider. It is never read
from the environment or Streamlit secrets and never written to files, logs,
caches, telemetry or reports. Environment proxies, redirects, host organization,
project and admin identities are excluded from requests. The SDK clients receive
explicit values to bypass ambient webhook credentials. Provider custom-header
overrides disable live mode for that provider. SDK and HTTP diagnostics for an
active BYOK request are suppressed at the library loggers, and fixed application
errors replace SDK exceptions. The adapter checks the expected API key prefix
and syntax before any request.

Limits: the key does transit the console's server and exists in process memory
until garbage collection; memory is not zeroed. Anyone operating the host is
trusted. On a shared host, keep platform WebSocket payload logging and
third-party HTTP instrumentation disabled. The application suppresses its
provider SDK and HTTP wire diagnostics during the BYOK request.

## HTTP API

The FastAPI boundary stays deterministic-only and rejects a live service and
credential fields. It is unauthenticated, so accepting third-party keys there
would need a separate human architecture and security decision.

## Cost

The user's provider account is billed. Listed prices are disclosure estimates; the
provider invoice governs. A timed-out or rejected-output call may still be billed.

## Hosted operational evidence

On `3a4a31f`, the operator exercised OpenAI `gpt-6-luna` and Anthropic
`claude-haiku-5-5`. Each recorded one validated provider call, a cold cache miss
and a warm hit. The key field and per-run consent cleared after submission. The
retained application log was checked for credential and provider diagnostics.
The records cover the human demonstration and the visible application log.
Hosted cross-session and invalid-key behavior were not exercised.

Published revision `a1e58ab` uses a Reset control outside the inference form.
Run live inference submits the credential and consent. Reset clears drafts and
reports, retaining the selected mode, provider and model.

The historical Azure reviewer image predates LIVE BYOK. The standalone
Community Cloud console executes the application service in its own process.
The hosted check of `a1e58ab` covered an offline run, Reset of its results and
the empty live form. It entered no key and made no provider call; hosted Reset of
a typed key draft was not exercised.

The human operator accepted the application release at `9652cd2`.
