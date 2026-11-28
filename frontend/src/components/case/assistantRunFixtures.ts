import type { CaseDetail } from '../../api/types'
import type { AssistantDraft, AssistantRun } from '../../api/assistantRuns'

export function caseFixture(overrides: Partial<CaseDetail> = {}): CaseDetail {
  return {
    id: 'case-1', version: 3, status: 'open', status_label: 'Open', kind: 'exact', kind_label: 'Exact',
    external_id: 'SYN-1', product_name: 'Synthetic stock', recall_number: 'SYN-NOTICE', notice_title: 'Synthetic notice', stale: false,
    created_at: '2026-10-27T00:00:00Z', updated_at: '2026-10-27T00:00:00Z', opened_reason: 'Synthetic test', opened_by: 'operator@test.invalid', tenant_mode: 'demo',
    candidate: { id: 'candidate-1', kind: 'exact', kind_label: 'Exact', rule_version: 'test-1', reasons: { rule_version: 'test-1', summary: 'Synthetic comparison', matched: [], partial: [], disagreeing: [], missing: [], notes: [] }, created_at: '2026-10-27T00:00:00Z' },
    stock: { item_id: 'item-1', external_id: 'SYN-1', revision: 1, is_current: true, data_origin: 'synthetic', product_name: 'Synthetic stock', quantity: 4, location: 'Test shelf', identifiers: {}, observed_at: null, source: { import_id: 'import-1', file_name: 'synthetic.csv', row_number: 1 } },
    notice: { recall_id: 'notice-1', source: 'cpsc', recall_number: 'SYN-NOTICE', revision: 1, is_current: true, title: 'Synthetic notice', description: 'Test description', product_names: [], hazards: [], remedies: [], notice_url: 'https://example.invalid/notice', recall_date: null, last_publish_date: null, retrieved_at: '2026-10-27T00:00:00Z', retrieval_url: 'https://example.invalid/notice', payload_sha256: 'test-hash', coverage_note: 'Synthetic', provenance: { kind: 'saved_fixture', revision_retrieved_at: '2026-10-27T00:00:00Z', feed_response: null, publication: null, note: 'Synthetic fixture only' }, identifiers: [] },
    resolution: null, evidence: [{ id: 'evidence-1', text: 'SYNTHETIC label H7131', content_sha256: 'evidence-hash', origin: 'stock_check', origin_label: 'Stock check', origin_note: '', captured_at: '2026-10-27T00:00:00Z', task_id: null, source_actor: 'operator@test.invalid', verification_status: 'reported', created_at: '2026-10-27T00:00:00Z' }],
    tasks: [], proposals: [], hold: null, timeline: [], assignable_operators: [{ id: 'operator-1', email: 'operator@test.invalid' }],
    my_roles: ['operator', 'reviewer'], available_actions: ['request_evidence', 'draft_hold'], ...overrides,
  }
}
export function runFixture(overrides: Partial<AssistantRun> = {}): AssistantRun {
  return {
    id: 'run-11111111', case_id: 'case-1', parent_run_id: null, status: 'queued', outcome: null, error_code: '', question: 'Which identifiers are missing?', case_version: 3, stale: false, stale_reason: '', created_at: '2026-10-27T00:00:00Z', started_at: null, finished_at: null, deadline_at: null, version: 1, can_cancel: true,
    limits: { tool_executions: 0, max_tool_executions: 6, model_attempts: 0, max_model_attempts: 5, deadline_seconds: 180 }, cost: { status: 'none', cost_usd: null }, steps: [], result: null, drafts: [], ...overrides,
  }
}
export const evidenceSuggestion: AssistantDraft = { id: 'draft-evidence', kind: 'evidence_request', status: 'draft', action_ready: false, case_version: 3, created_at: '2026-10-27T00:00:00Z', payload: { question: 'Please read the serial label.', requested_fields: ['serial'], assignee_id: 'operator-1' } }
export const holdSuggestion: AssistantDraft = { id: 'draft-hold', kind: 'internal_hold', status: 'draft', action_ready: true, case_version: 3, created_at: '2026-10-27T00:00:00Z', payload: { recall_revision_id: 'recall-revision-1', inventory_revision_id: 'stock-revision-1', justification: 'Compare the label with the saved notice.', evidence_ids: ['evidence-1'], comparison: {} } }
export const handoffSuggestion: AssistantDraft = { id: 'draft-handoff', kind: 'reviewer_handoff', status: 'draft', action_ready: false, case_version: 3, created_at: '2026-10-27T00:00:00Z', payload: { reason: 'Ask a reviewer to inspect conflicting identifiers.', missing_fields: ['serial'] } }
