# ADR-007-014 - Hosted historical evidence and operator-funded execution boundary

## Status

APPROVED - Human-approved as written, 2026-12-01. Proposed by the Step 300
Builder within the human-approved WP4 scope, corrected in Step 300.1 and
verified in Step 300.2. Extends
ADR-007-008, ADR-007-010, ADR-007-012 and ADR-007-013 without replacing them.

## Context

The reviewer console is publicly hosted and has no visitor authentication,
so every browser session is an anonymous visitor.

Before this decision, the Provider evidence tab enabled its operator
verifier controls whenever server configuration opted into live mode. On
Streamlit Community Cloud, root-level secrets are exposed as environment
variables, so configuring `MODULE7_*` settings on the host would have let any
visitor confirm and start a Langfuse, LangSmith or Helicone verification
funded by the operator's credentials and budget.

Genuine live vendor verification was accepted historically (Langfuse at
Step 294; LangSmith executed at Step 298 and formally accepted at Step 299).
Reviewers need to inspect that evidence without credentials and without new
vendor requests. Helicone live acceptance is deferred by human approval.

## Decision

1. **Operator-funded execution is refused at the session boundary by
   default.** `ConsoleBoundary` accepts a keyword-only
   `operator_funded_execution` flag (default `False`; only the exact boolean
   `True` is honored). `live_available` requires both that flag and live
   configuration. The Streamlit entrypoint constructs the boundary with
   the flag `False` and replaces any cached trusted boundary. The verifier
   requires an exact grant from the same boundary and claims it once before
   dispatch. The refusal also holds when the caller bypasses the controls.
2. **Operator verification runs only from a trusted, non-browser operator
   process** with explicit human authorization, as the accepted native
   executions did.
3. **Historical vendor evidence is presented from one bundled,
   allowlisted asset** (`evidence_data/historical_vendor_evidence.json`),
   validated by `historical_evidence.py`: a bounded read, unique JSON keys,
   exact field sets, one record per
   course vendor in fixed order, a pinned canonical-JSON digest, `live_vendor`
   only for accepted, confirmed, closed and fully read-back records, explicit
   `directly_recorded` / `derived_from_recorded_execution` basis,
   accounting bounded by cap and reconciled within 1e-9 USD, and refusal of
   text resembling paths, URLs, e-mail addresses, credentials or vendor
   identifiers. A rejected asset renders one safe warning and nothing else.
4. **Visitor-funded BYOK evaluation is unchanged**: explicit per-run
   authorization, session-isolated credentials, retention and clearing
   controls, bounded requests, no retries and no operator fallback.

## Rationale

- Least authority and fail-closed security: server configuration is not
  visitor authorization (AGENTS.md policy 14).
- The refusal sits where authority is created and consumed, so a forged,
  restored or replayed presentation state cannot bypass it.
- A pinned, allowlisted asset keeps historical evidence reproducible and
  reviewable while preventing promotion of fixtures or mocks and publication
  of operational detail.
- Reusing the existing boundary and ledger avoids a refactor; the trusted
  flag keeps the accepted ledger semantics testable.

## Consequences

- The hosted console can never initiate an operator-funded vendor request.
  The verifier controls remain visible but disabled, with an explanation.
- Historical evidence is viewable with no credentials, no vendor
  connectivity and no additional inference; it is labelled as historical and
  never as a new invocation.
- Changing the evidence asset requires changing the pinned digest in code,
  and therefore review. The pin identifies the approved JSON content
  without providing a digital signature or independent vendor attestation.
- Known limitations: no visitor authentication or cross-session rate
  limiting exists; the trusted flag is a code-level composition decision, so
  a future change that passes `True` from the entrypoint would reintroduce
  the risk (tests fail if the entrypoint's boundary becomes live-available
  under full live configuration).
