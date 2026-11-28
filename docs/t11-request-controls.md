# T11 budget/request controls — interface for T12

This milestone extends `assistant.SpendLedger`; it does not introduce a parallel spending system. The existing read-only HTTP assistant uses the shared gate and remains demo-only and disabled by default. T12 tool orchestration, worker dispatch, UI, evaluated fallback selection, and live-provider verification are not implemented here.

## Configuration

The existing environment names are honored: `AI_MONTHLY_SYSTEM_LIMIT_USD` (10), `AI_MONTHLY_TENANT_LIMIT_USD` (2), `AI_DAILY_USER_LIMIT_USD` (0.25), `AI_RUN_LIMIT_USD` (0.05), `AI_MAX_CONCURRENT_RUNS` (2), `AI_MAX_CONCURRENT_RUNS_PER_TENANT` (1), and `AI_MAX_MODEL_ATTEMPTS_PER_RUN` (at most 5). These are ceilings, not account balances or credit claims. Periods are UTC; the user daily cap follows the user across workspaces. Existing ledger limits may be lowered by configuration, but are never silently raised. No untrusted request or prompt accepts a cap change.

`AI_PRICE_SNAPSHOT_JSON` defaults to `{}`, so no model route is approved by default. An operator must supply a dated, evaluated text-only price snapshot before enabling AI. Example structure below is synthetic and does not establish approval of any live route:

```json
{
  "version": "synthetic-test-v1",
  "approved_at": "2026-01-01T00:00:00+00:00",
  "valid_until": "2026-01-02T00:00:00+00:00",
  "text_only_no_extra_fees": true,
  "routes": {"google/gemini-2.5-flash-lite": ["0.10", "0.40"]}
}
```

The allowlist and price ceilings remain in `assistant.client.PRICE_CEILINGS`. Both approved timestamps must be timezone-aware. Missing, expired, future, excessive or unknown pricing fails closed. Unknown separately priced overhead disables the route. The snapshot version is recorded per attempt and rechecked before transport. Production transport permits only `https://openrouter.ai/api/v1`; tests inject an HTTP mock transport with a synthetic key.

## Shared interface

1. Create the first reservation with `assistant.controls.create_run(ctx, case, question, context, model)` (the existing `assistant.services.reserve_run` delegates to it). This creates the run and attempt 1 atomically; a rejected reservation also rolls back run creation.
2. Obtain the persisted attempt through `run.requests.get(attempt=1)`. Build the payload with the existing `build_payload(messages, schema, model=...)`.
3. Call `execute_request(ctx, request.id, payload=payload, client=client)` outside any enclosing database transaction. It rechecks membership, demo scope, AI enablement, deadline, route policy, payload bound and intent identity. It commits the dispatch intent, consumes it once, sends outside the transaction, and settles billing before returning the response. It schedules no retries. The public real client's `complete` method requires the persisted request ID and refuses an enclosing transaction. `OpenRouterClient._post` is private transport plumbing; unit tests exercise it only with HTTP mocks.
4. Validate the response against stored evidence, then call `record_result(...)` to persist the read-only answer. A validation exception cannot undo already-known billing. T12 must retain its own source-version, cancellation, permission and job-lease checks before executing future steps.
5. Every continuation uses `reserve_request(ctx, run.id, model=..., input_token_bound=..., purpose=...)` on the **same run**. `purpose` is `continuation`, `retry`, `fallback` or `repair`. All count toward the durable five-attempt maximum and the original 180-second deadline. There is at most one repair and, conservatively, one combined retry/fallback per run. After a failed attempt, an explicit retry/fallback purpose is required; changing model requires `fallback`. T12 must reserve capacity for its final-schema call within this same cap. No tools or orchestration have been added by T11.

The transport accepts only a payload matching the existing text-only, strict-schema builder, with no tools, plugins or implicit provider fallback. Payload hashes bind dispatch to the exact approved bytes. T12 must extend this policy deliberately when implementing its evaluated tool interface; it must not bypass it by calling private transport plumbing.

## Accounting, concurrency and recovery

A permanent global control lock serializes slot acquisition across UTC rollover. Spending locks then follow system monthly → tenant monthly → user daily → run total → request → route. Transactions create/update reservations across all four caps together. No network work holds these locks. All accounting uses Decimal at the existing micro-dollar precision: reserves and charges round upward; configured caps round downward. Actual provider model, provider, token details, generation identity, latency and price version are stored separately from prompt/content. Provider error bodies and credentials are never stored in traces.

`reserved`, `dispatched`, and `sending` attempts occupy slots. `unknown` attempts free the transport slot but retain their full reservation in every original budget bucket. A crashed active intent never automatically expires or replays. After fencing/stopping the previous worker, the trusted recovery path may call `settle_request(request.id, cost=None)` to mark the outcome unknown; this releases no money. A generation ID alone is not an authoritative no-charge receipt.

Use `reconcile_usage(request.id, receipt_id=..., cost=Decimal(...), generation_id=...)` only with authoritative provider usage/account statements. The operator command is offline and never queries a provider:

```text
python manage.py reconcile_usage --request-id INTERNAL_UUID --receipt-id AUTHORITATIVE_STATEMENT_LINE --cost-usd DECIMAL_COST [--generation-id PROVIDER_GENERATION]
```

This is an explicit trusted operator receipt boundary, not an automated provider-usage fetcher. A statement line can resolve usage without a generation ID when it authoritatively identifies the internal intent. Unmatched/missing usage remains reserved. Receipt IDs and nonempty generation IDs are unique across requests; same-request reconciliation is idempotent, and conflicting receipts/costs fail. Direct zero settlement cannot clear an already-unknown charge without a receipt. Reconciliation always touches the original buckets, even after day/month rollover.

Overbilling is booked in full, with the excess recorded in `overrun_usd`. It blocks the affected budgets and the global control gate, including future periods. Resolve the accounting discrepancy and explicitly review the gate before re-enabling; nothing automatically raises a limit or resets a blocked ledger. Auth/funds errors disable the affected route. Five upstream failures in five minutes open a five-minute route circuit; only one persisted probe may proceed afterward. An uncertain probe retains its reservation and reopens the circuit.

Migration 0004 carries historical assistant runs into the hierarchy and creates one request per old run. Unresolved/crashed old runs become unknown without taking a transport slot. The old `prototype` ledger is preserved as a frozen snapshot; it receives no new charges. Unattributed historical ledger differences disable the global gate. Its limit is not treated as available account credit. The data migration is intentionally irreversible; preserve backups for a deployment rollback rather than discarding migrated accounting.
