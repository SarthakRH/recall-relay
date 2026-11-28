# T12 Case Assistant — API handoff for the T13 frontend

Status: backend milestone, built offline with deterministic fake model responses only. AI stays **off by default** (`AI_ENABLED` unset) and, as in T11, runs only in demo workspaces (`APP_MODE=demo`, tenant mode `demo`) with an approved local price snapshot. When it is off, the endpoints return `503 ai_disabled` (or another `ai_*` code). Keep the manual case workflow fully usable in that state.

All paths sit under `/api/v1/`, use the existing session/CSRF/tenant headers, and are tenant-scoped. Unknown or foreign IDs return 404.

## Endpoints

| Method and path | Who | Notes |
|---|---|---|
| `POST cases/{case_id}/assistant/runs` | operator or reviewer | `Idempotency-Key` header required. Body `{"question": str (1-500), "expected_version": int, "parent_run_id": uuid?}`. Returns **202** `{"run": Run}`. Replaying the same key and body returns the same run with `Idempotent-Replayed: true`. Reusing the key with a different body returns 409 `idempotency_conflict`. A stale `expected_version` returns 409 `case_version_conflict`. If the case already has an active run, the response is 409 `ASSISTANT_RUN_ACTIVE`, and its message names the active run ID. |
| `GET cases/{case_id}/assistant/runs` | any member | The newest 20 runs for the case, as `{"results": [RunSummary]}`. |
| `GET assistant/runs/{run_id}` | any member | Full `Run`. Poll it about every 1-2 s while `status` is `queued` or `running`. |
| `POST assistant/runs/{run_id}/cancel` | the run's starter, or a reviewer | `Idempotency-Key` required, body `{}`. Returns 200 `{"run": Run}`. It is idempotent: cancelling a finished run returns it unchanged. |

The old `POST cases/{case_id}/assistant/explain` read-only prototype is unchanged.

## Run object

```json
{
  "id": "uuid",
  "case_id": "uuid",
  "parent_run_id": null,
  "status": "queued | running | waiting_for_human | succeeded | failed | cancelled | stale",
  "outcome": "assessment | handoff | budget_exhausted | deadline | cancelled | failed | stale | null",
  "error_code": "",
  "question": "…",
  "case_version": 4,
  "stale": false,
  "stale_reason": "",
  "created_at": "…", "started_at": "…", "finished_at": "…", "deadline_at": "…",
  "version": 7,
  "limits": {"tool_executions": 2, "max_tool_executions": 6, "model_attempts": 3, "max_model_attempts": 5,
              "deadline_seconds": 180},
  "cost": {"status": "settled | unknown | none", "cost_usd": "0.000963" },
  "steps": [Step],
  "result": Assessment | null,
  "drafts": [Draft],
  "can_cancel": true
}
```

- `version` increases on every persisted change, so a client can skip re-rendering when it has not changed.
- `waiting_for_human` means a valid result or handoff is ready for a person. It is terminal for the run: answering a question starts a **new** run with `parent_run_id`.
- `stale: true` means the case, evidence, stock or notice changed after the run took its snapshot. Show the result as outdated and offer to **recompute**, which starts a new run with `parent_run_id`. A stale run's drafts also have `status: "stale"`.
- `cost.status = "unknown"` means a model attempt's billing is uncertain. Show it as "cost pending reconciliation", never as zero.

**Step** (append-only, ordered by `number`): `{"number", "kind": "model|tool|final|system", "tool_name", "status": "ok|rejected|failed", "error_code", "summary", "created_at"}`. `summary` is server-written plain text: it never contains model prose or evidence text. Render every field as plain text.

**Assessment** (validated, or `null`): `{"assessment": "possible_match|identifier_conflict|insufficient_evidence", "summary": str ≤1000, "missing_fields": [...], "evidence": [{"evidence_id", "span_id", "claim", "quote"}], "suggested_next_step": "request_evidence|review_application_hold|human_review"}`. Every `span_id` resolves to stored evidence that the run actually read. `quote` is the server-side stored span text, not model output. There is never a "safe to sell" value. Render as plain text.

**Draft**: `{"id", "kind": "evidence_request|internal_hold|reviewer_handoff", "status": "draft|stale", "action_ready": bool, "payload": {...}, "case_version", "created_at"}`.
- `evidence_request` payload: `{"question", "requested_fields", "assignee_id"}`. To act on it, prefill the **existing** manual "Request evidence" form. A person submits it through `POST cases/{id}/tasks`.
- `internal_hold` payload: `{"recall_revision_id", "inventory_revision_id", "justification", "evidence_ids", "comparison": {...}}`. `action_ready` is true only when the source feed is fresh and the case was not stale when the draft was made. To act on it, a reviewer prefills the existing "Draft hold" form (quantity and assignee are chosen by the human). Approval, then a separate physical acknowledgement, remain the existing T05 human actions.
- `reviewer_handoff` payload: `{"reason", "missing_fields"}`.

Drafts are **not** proposals, tasks, holds or notifications. The assistant cannot approve, acknowledge, assign membership, email, fetch URLs or run code.

## Errors

The standard error envelope applies (`error.code` is upper-cased there). Codes to handle: `ai_disabled`, `ai_demo_only`, `ai_price_unapproved`, `AI_BUDGET_EXCEEDED` (429, offer the manual workflow), `assistant_run_active`, `case_version_conflict`, `idempotency_key_required`, `idempotency_conflict`, `role_required`.

Run-level `error_code` values: `worker_lost`, `budget_exhausted`, `deadline_exceeded`, `tool_limit`, `attempt_limit`, `invalid_final`, `context_changed`, `membership_revoked`, `provider_error`, `cost_unknown`, `cancelled`.

## Backend controls (for operators and reviewers of this milestone)

- **Enablement:** besides T11's dated price snapshot, exploratory tool turns need the route listed in the same snapshot's `"tool_calling_routes": [...]`. Without it, a run makes only the single final structured call on the server-built case context plus one server `read_evidence` system step (prompt `t12-v3`). That step holds at most 5 of this case's text evidence items, in whole 200-character spans, up to 2,800 bytes; photos and empty rows are counted, never read. Only those spans are citable; with none, the only valid answer is `insufficient_evidence`. In tool mode, if the model finishes exploring without a successful `read_evidence`, the server adds the same bounded `read_evidence` system step once before the final call (no model attempt used), so a final answer can cite stored evidence. Same limits, same route, same data exposure as above. This approval is deliberate and operator-supplied; none is configured by default.
- **Extended T11 policy:** `build_payload(messages, model=..., tools=[...])` builds a tool turn with `tool_choice: "auto"`, `parallel_tool_calls: false`, the same provider privacy, price and no-fallback settings, and no response schema or plugins. The dispatch check accepts only an ordered, duplicate-free subset of the fixed registry definitions. It also requires string-only message content (so no image parts), assistant tool-call turns answered in order by matching tool results, the exact builder output, and a bound of at most 8,192, computed from the full JSON bytes of the messages and tools. The payload hash still binds dispatch to transport. The orchestrator uses only `create_run`, `reserve_request` and `execute_request`.
- **Limits:** at most 5 model attempts, including the final call and at most one repair or one retry. Exploration stops while one attempt, a 50-second final-call window and (by preflight) the money for the final call still remain. At most 6 executed tool calls per run and 2 per response; extra calls are recorded as rejected and never run. The run deadline is 180 s from worker start and is never reset on restart.
- **Recovery:** a restarted worker resumes from persisted steps. Tool calls already persisted are never re-run. A reserved request that was never sent is dispatched normally. A `dispatched` or `sending` request is marked unknown, its reservation kept, and the run stops with `cost_unknown`. A run whose job can never finish it (job `dead`, `cancelled` or `succeeded` while the run is still active, or no job row) is closed automatically by the hourly `maintenance.run` job and by `manage.py maintenance --once`, and also when the next run is requested for that case. It ends `failed` (`cancelled` if a cancellation was already requested) with `error_code: "worker_lost"` and one `system` step; its drafts become `stale` and not `action_ready`. Settled charges stay booked, never-sent reservations are released at zero, and dispatched/sending attempts become unknown (reserved) — they are never replayed. See `docs/t12-lifecycle-repair.md`.
- **Context changes:** each persisted step and draft rechecks the job lease, cancellation, the actor's active operator or reviewer membership, the deadline, and the case snapshot (case version and status, stock and notice revisions, publication, evidence hashes). Any change marks the run and its drafts stale.
- **Draft authority:** drafts are assistant-app rows only. Hold drafts require a prior `compare_identifiers` on the case's current, screened revision, unchanged stock, and no existing hold or pending proposal. `action_ready` additionally requires a feed retrieval within 12 hours (§7.7). The existing `recalls.feed_status.automated_proposals_permitted()` gate is unchanged and still false: no proposal is ever created automatically.
