# ADR-0003: Build a limited read-only case assistant prototype before T06
Date: 2026-09-29
Status: proposed (checkpoint 1: documentation only; no code written)
Owner: Sarthak (user)

Context and explicit requirement: master guide §11 orders the work as T06 (durable jobs) → T11 (OpenRouter client and exact budget ledger) → T12 (bounded Case Assistant). §9.2 sends model requests from the worker. The verified remaining project budget is $30. The user has asked for one small, local assistant prototype first, to learn whether assistant explanations help on the existing M1 case evidence.

Options considered: follow the guide order (T06, T10, T11, T12), which the $30 budget likely cannot fund; build nothing AI-related yet; build the limited prototype below and keep T06, T11 and T12 open.

Decision and scope: a read-only prototype that answers one question about one case.
- Route: `POST /api/cases/{id}/assistant/explain`. It makes one synchronous OpenRouter request per question. There is no job runner, tool registry, agent loop or repair request.
- Context is assembled on the server from stored data only: the notice identifiers with their spans, the deterministic comparison, and the case's text evidence. It is labelled untrusted and bounded to about 8,192 input tokens. Output is capped at 2,048 tokens.
- Output uses a reduced §8.3 schema: assessment, summary, missing fields and citations. Each citation must resolve to a source that was sent, and its quote must be an exact substring of stored text. If validation fails, the answer becomes `insufficient_evidence`; the model can abstain, and it never clears an item as safe.
- **Read-only boundary:** the prototype must not approve proposals, create holds, draft proposals, acknowledge physical actions, change case state or write case timeline events. Its only write is its own run and usage record. Model output is never passed to a workflow service.
- Guards: AI is off by default (`AI_ENABLED=false`). It runs only in demo mode on synthetic demo tenants. Requests use the §9.2 settings: `zdr`, `data_collection: deny`, `max_price`, no provider fallback, a 45 s read timeout and no implicit retries. A single locked ledger reserves the worst-case cost before dispatch, against a $5 cap. Unknown-outcome spend stays reserved.

Deviations from the master guide:
1. The prototype is built before T06, and before its T11 and T10 prerequisites. The model call runs in the HTTP request, not in a worker.
2. It uses a single-row spending cap instead of the §9.4 system → tenant → user → run hierarchy, and has no price-snapshot loader or `reconcile_usage`.
3. It uses exact-quote validation instead of the T10 immutable evidence span IDs.
4. It has no tools, so none of the §8.2 registry and none of the §8.4 orchestration steps apply.

Expected cash cost and maintenance effort. These are advisory allocations of the verified $30 remaining; account controls enforce spending, prompts do not:
- $20 Claude coding.
- $5 OpenRouter testing. Also set a $5 spending limit on the key itself in OpenRouter, with auto-top-up off.
- $5 repair reserve.
Work stops at each small checkpoint so the user can inspect actual account spending. Expected OpenRouter use for the checkpoint 4 smoke test is about 3 calls, roughly $0.02 at the §9.4 ceiling.

Security, privacy and operational consequences:
- Synthetic evidence text leaves the machine for OpenRouter. The prototype is restricted to demo data for that reason.
- A synchronous call holds a request thread for up to about 45 s. That is acceptable only for local single-user use.
- The API key stays in the server environment and is never logged, returned or placed in a prompt.

Assumptions and change triggers:
- Any real tenant data, hosting, a second user or any write capability requires T06, T11 and T12 as the guide specifies.
- T06, T11 and T12 remain **incomplete**. This prototype does not satisfy them.
- It is **not production-ready**.

Verification required:
- Fake-client tests. A before/after row snapshot must be byte-identical for cases, proposals, approvals, holds, acknowledgements and audit.
- Checks that invented quotes are rejected and that missing evidence produces an abstention.
- A prompt-injection fixture.
- Tenant 404, CSRF 403, flag-off 503 and cap-reached 429.
- No key appears in logs or responses.
- The full existing suite and the OpenAPI contract test.
- A live smoke test only with explicit user approval.

See the current [case assistant API](../t12-case-assistant-api.md).

Rollback or reversal path: set `AI_ENABLED=false`, or remove the `assistant` app and its route. No workflow data depends on it.

Supersedes / superseded by: none. It will be superseded when T11 and T12 are implemented.
