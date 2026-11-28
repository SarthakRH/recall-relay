import { request } from './client'

// T12 worktree docs/t12-case-assistant-api.md and OpenAPI AssistantRun definitions.
export type RunStatus = 'queued' | 'running' | 'waiting_for_human' | 'succeeded' | 'failed' | 'cancelled' | 'stale'
export type RunSummary = {
  id: string; case_id: string; parent_run_id: string | null; status: RunStatus
  outcome: 'assessment' | 'handoff' | 'budget_exhausted' | 'deadline' | 'cancelled' | 'failed' | 'stale' | null
  error_code: string; question: string; case_version: number; stale: boolean; stale_reason: string
  created_at: string; started_at: string | null; finished_at: string | null; deadline_at: string | null
  version: number; can_cancel: boolean
}
export type EvidenceDraft = {
  id: string; kind: 'evidence_request'; status: 'draft' | 'stale'; action_ready: boolean; case_version: number; created_at: string
  payload: { question: string; requested_fields: string[]; assignee_id: string | null }
}
export type HoldDraft = Omit<EvidenceDraft, 'kind' | 'payload'> & {
  kind: 'internal_hold'
  payload: { recall_revision_id: string; inventory_revision_id: string; justification: string; evidence_ids: string[]; comparison: Record<string, unknown> }
}
export type HandoffDraft = Omit<EvidenceDraft, 'kind' | 'payload'> & {
  kind: 'reviewer_handoff'; payload: { reason: string; missing_fields: string[] }
}
export type AssistantDraft = EvidenceDraft | HoldDraft | HandoffDraft
export type AssistantRun = RunSummary & {
  limits: { tool_executions: number; max_tool_executions: number; model_attempts: number; max_model_attempts: number; deadline_seconds: number }
  cost: { status: 'settled' | 'unknown' | 'none'; cost_usd: string | null }
  steps: { number: number; kind: 'model' | 'tool' | 'final' | 'system'; tool_name: string; status: 'ok' | 'rejected' | 'failed'; error_code: string; summary: string; created_at: string }[]
  result: {
    assessment: 'possible_match' | 'identifier_conflict' | 'insufficient_evidence'; summary: string; missing_fields: string[]
    evidence: { evidence_id: string; span_id: string; claim: string; quote: string }[]
    suggested_next_step: 'request_evidence' | 'review_application_hold' | 'human_review'
  } | null
  drafts: AssistantDraft[]
}
export type StartRun = { question: string; expected_version: number; parent_run_id?: string }
export const runActive = (run: RunSummary) => run.status === 'queued' || run.status === 'running'

/** A bounded, same-origin request. No mutation is ever automatically replayed, including CSRF failures. */
async function bounded<T>(method: 'GET' | 'POST', path: string, signal: AbortSignal, body?: unknown, key?: string): Promise<T> {
  const controller = new AbortController()
  const abort = () => controller.abort()
  signal.addEventListener('abort', abort, { once: true })
  if (signal.aborted) controller.abort()
  const timer = window.setTimeout(abort, 15_000)
  try {
    return await request<T>(method, path, {
      signal: controller.signal, body, noAutoRetry: true,
      headers: key ? { 'Idempotency-Key': key } : undefined,
    })
  } finally {
    clearTimeout(timer)
    signal.removeEventListener('abort', abort)
  }
}
export const assistantRunsApi = {
  list: (caseId: string, signal: AbortSignal) => bounded<{ results: RunSummary[] }>('GET', `/cases/${encodeURIComponent(caseId)}/assistant/runs`, signal),
  get: (id: string, signal: AbortSignal) => bounded<{ run: AssistantRun }>('GET', `/assistant/runs/${encodeURIComponent(id)}`, signal),
  start: (caseId: string, body: StartRun, key: string, signal: AbortSignal) => bounded<{ run: AssistantRun }>('POST', `/cases/${encodeURIComponent(caseId)}/assistant/runs`, signal, body, key),
  cancel: (id: string, key: string, signal: AbortSignal) => bounded<{ run: AssistantRun }>('POST', `/assistant/runs/${encodeURIComponent(id)}/cancel`, signal, {}, key),
}
export type AssistantRunsApi = typeof assistantRunsApi
