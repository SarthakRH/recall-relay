// Types mirror docs/openapi.yaml.

export type Role = 'operator' | 'reviewer' | 'owner'

export type MembershipSummary = {
  tenant_id: string
  tenant_name: string
  tenant_slug: string
  tenant_mode: 'demo' | 'live'
  roles: Role[]
}

export type Me = {
  user: { id: string; email: string }
  memberships: MembershipSummary[]
  selected_tenant_id: string | null
  mfa_verified: boolean
}

export type InvitationAcceptResult = {
  message: string
  user_id: string
  email: string
  tenant_id: string
}

export type PasswordResetResponse = {
  message: string
}

export type Member = {
  id: string
  email: string
  roles: Role[]
  created_at: string
  revoked_at: string | null
}

export type Invitation = {
  id: string
  email: string
  roles: Role[]
  expires_at: string
}

export type MfaSetupStart = {
  uri: string
  secret: string
}

export type MfaSetupConfirmResult = {
  recovery_codes: string[]
}

export type Page<T> = { results: T[]; next_cursor: string | null; has_more: boolean }

export type NotificationAction = 'task_assigned' | 'task_answered'

export type NotificationItem = {
  id: string
  action: NotificationAction
  action_label: string
  actor_email: string | null
  case_id: string
  case_display: string
  case_status: string
  item_sku: string | null
  item_model: string | null
  task_id: string | null
  task_status: string | null
  is_task_outstanding: boolean
  read_at: string | null
  is_read: boolean
  created_at: string
}

export type NotificationList = Page<NotificationItem> & {
  unread_count: number
}

export type UnreadCountResponse = {
  unread_count: number
}

export type CandidateKind = 'exact' | 'ambiguous' | 'conflicting' | 'missing_identifiers' | 'unlisted_model'

export type ImportInspection = {
  header: string[]
  suggested_mapping: Record<string, string>
  file_errors: string[]
  target_fields: string[]
  required_fields: string[]
}

export type PreviewRow = {
  row_number: number
  values: Record<string, string | null>
  errors: string[]
  warnings: string[]
  data_origin: string | null
}

export type ImportPreview = {
  id: string
  status: 'previewed' | 'rejected' | 'committed'
  file_name: string
  file_size: number
  file_sha256: string
  mapping: Record<string, string>
  mapping_sha256: string
  file_errors: string[]
  row_count: number
  valid_row_count: number
  error_row_count: number
  rows: PreviewRow[]
  commit_summary: CommitSummary | null
  committed_at: string | null
  created_at: string
  commit_job: Job | null
  screening_job: Job | null
}

/** T06 durable job (docs/openapi.yaml Job). */
export type Job = {
  id: string
  kind: string
  status: 'queued' | 'leased' | 'succeeded' | 'dead' | 'cancelled'
  attempts: number
  max_attempts: number
  available_at: string
  last_error_code: string
  created_at: string
  finished_at: string | null
}

export type CommitSummary = {
  items_created: number
  revisions_created: number
  unchanged: number
  excluded_rows: { row_number: number; errors: string[] }[]
}

export type CommitAccepted = { import: ImportPreview; job: Job | null }

export type ReasonEntry = {
  field: string
  inventory_value?: string | null
  notice_value?: string
  source_field?: string
  span?: [number, number]
  quote?: string
  qualifier?: string
  relation?: string
  explanation?: string
}

export type Reasons = {
  rule_version: string
  summary: string
  matched: ReasonEntry[]
  partial: ReasonEntry[]
  disagreeing: ReasonEntry[]
  missing: ReasonEntry[]
  notes: string[]
}

export type Candidate = {
  id: string
  kind: CandidateKind
  kind_label: string
  rule_version: string
  reasons: Reasons
  created_at: string
}

export type ScreeningCandidate = Candidate & { recall_number: string; notice_title: string; case_id: string | null }

export type Screening = {
  screened_at: string
  results: {
    item_id: string
    external_id: string
    no_match_message: string | null
    candidates: ScreeningCandidate[]
  }[]
}

export type CaseSummary = {
  id: string
  status: string
  status_label: string
  version: number
  kind: CandidateKind
  kind_label: string
  external_id: string
  product_name: string
  recall_number: string
  notice_title: string
  stale: boolean
  created_at: string
  updated_at: string
}

export type NoticeIdentifier = {
  id: string
  kind: 'model' | 'upc'
  value: string
  source_field: string
  span: [number, number]
  quote: string
  qualifier: string
  range_wording: boolean
}

export type CaseDetail = CaseSummary & {
  opened_reason: string
  opened_by: string
  tenant_mode: 'demo' | 'live'
  candidate: Candidate
  stock: {
    item_id: string
    external_id: string
    revision: number
    is_current: boolean
    data_origin: string | null
    product_name: string
    quantity: number
    location: string
    identifiers: Record<string, string | null>
    observed_at: string | null
    source: { import_id: string; file_name: string; row_number: number }
  }
  notice: {
    recall_id: string
    source: string
    recall_number: string
    revision: number
    is_current: boolean
    title: string
    description: string
    product_names: string[]
    hazards: string[]
    remedies: string[]
    notice_url: string
    recall_date: string | null
    last_publish_date: string | null
    retrieved_at: string
    retrieval_url: string
    payload_sha256: string
    coverage_note: string
    provenance: NoticeProvenance
    identifiers: NoticeIdentifier[]
  }
  resolution: { resolution: string; label: string; reason: string; resolved_by: string | null; resolved_at: string | null } | null
  evidence: Evidence[]
  tasks: EvidenceTask[]
  proposals: Proposal[]
  hold: Hold | null
  timeline: TimelineEvent[]
  assignable_operators: { id: string; email: string }[]
  my_roles: Role[]
  available_actions: CaseAction[]
}

export type CaseAction =
  | 'add_evidence'
  | 'request_evidence'
  | 'draft_hold'
  | 'decide_proposal'
  | 'acknowledge'
  | 'close'
  | 'reopen'

export type Evidence = {
  id: string
  kind?: 'text' | 'photo'
  photo?: { photo_id: string; media_type: 'image/jpeg' | 'image/png'; original_sha256: string; derivative_sha256: string; pipeline_version: number } | null
  text: string
  content_sha256: string
  origin: string
  origin_label: string
  origin_note: string
  captured_at: string
  task_id: string | null
  source_actor: string
  verification_status: string
  created_at: string
}

export type EvidenceTask = {
  id: string
  question: string
  requested_fields: string[]
  assignee: { id: string; email: string }
  assigned_to_me: boolean
  status: 'open' | 'answered'
  due_at: string | null
  answer_evidence_id: string | null
  created_by: string
  created_at: string
}

export type Proposal = {
  id: string
  type: 'internal_hold'
  status: 'pending_review' | 'approved' | 'rejected' | 'expired' | 'invalidated'
  status_label: string
  status_reason: string
  payload: {
    external_id: string
    product_name: string
    quantity: number
    location: string
    recall_number: string
    recall_revision: number
    inventory_revision: number
    candidate_kind: string
    assignee_email: string
    supporting_evidence_ids: string[]
    reason: string
  }
  digest: string
  case_version: number
  evidence_hashes: { id: string; sha256: string }[]
  expires_at: string
  created_by: string
  created_at: string
  decision: { decision: 'approve' | 'reject'; reviewer: string; reason: string; self_review: boolean; created_at: string } | null
}

export type Hold = {
  id: string
  proposal_id: string
  status: 'recorded' | 'acknowledged'
  status_label: string
  application_record: 'recorded'
  physical_action: 'not_confirmed' | 'acknowledged'
  quantity: number
  location: string
  assigned_to: { id: string; email: string }
  approved_by: string
  approved_at: string
  acknowledged_at: string | null
  acknowledgements: { id: string; actor: string; text: string; occurred_at: string; evidence_ids: string[]; created_at: string }[]
}

export type TimelineEvent = {
  id: string
  action: string
  actor: string
  object_type: string
  object_id: string
  case_version: number | null
  metadata: Record<string, unknown>
  created_at: string
}

export type CaseMutation = { case: CaseDetail }

export type MyTask = {
  id: string
  status: 'open' | 'answered'
  question: string
  requested_fields: string[]
  case_id: string
  external_id: string
  recall_number: string
  due_at: string | null
  created_at: string
}

// Read-only case assistant prototype (ADR-0003, proposed). docs/openapi.yaml AssistantExplanation.
export type AssistantCitation = { source_id: string; quote: string; claim: string }

export type AssistantExplanation = {
  run_id: string
  status: 'answered' | 'abstained'
  answer: {
    assessment: 'possible_match' | 'identifier_conflict' | 'insufficient_evidence'
    summary: string
    missing_fields: string[]
    citations: AssistantCitation[]
  }
  case_version: number
  omitted_evidence: number
  evidence: { sent: string[]; uncited: string[]; omitted: string[] }
  cost_usd: string | null
  read_only: true
  prototype: true
}

// GET /feed-status (T09). Retrieval, coverage and screening are separate questions.
export type FeedRunSummary = {
  id: string
  kind: 'incremental' | 'bootstrap' | 'reconciliation'
  status: 'succeeded' | 'failed'
  first_day: string
  last_day: string
  started_at: string
  finished_at: string
  error_code: string | null
  failed_window: string | null
  windows_fetched: number | null
  windows_planned: number | null
}

export type FeedStatus = {
  source: 'cpsc'
  retrieval: {
    state: 'never' | 'fresh' | 'warning' | 'stale'
    last_success_at: string | null
    age_seconds: number | null
    warning_after_hours: number
    stale_after_hours: number
    watermark: string | null
  }
  /** No automated proposals exist yet; both flags are false. Human drafting is unaffected. */
  automated_proposals: { implemented: false; permitted: false; feed_fresh_enough: boolean; note: string }
  last_attempt: FeedRunSummary | null
  last_success: FeedRunSummary | null
  last_failure: FeedRunSummary | null
  last_reconciliation: FeedRunSummary | null
  active_job: { id: string; kind: string; status: string } | null
  coverage: {
    ranges: { first_day: string; last_day: string }[]
    days_covered: number
    history_complete: false
    note: string
  }
  latest_upstream_publish_date: string | null
  screening: {
    last_screened_at: string | null
    last_inventory_screening_at: string | null
    last_publication_rescreen_at: string | null
    pending_publications: number
    inventory_screening_pending: boolean
    behind_feed: boolean
  }
  checked_at: string
}

/** Case notice provenance. Revision retrieval and publication observation are separate times. */
export type NoticeProvenance = {
  kind: 'saved_fixture' | 'feed_response'
  revision_retrieved_at: string
  feed_response: {
    response_id: string
    run_id: string
    window_start: string
    window_end: string
    request_url: string
    http_status: number
    retrieved_at: string
    payload_sha256: string
  } | null
  /** Only the publication this case was screened under; null when unknown. */
  publication: {
    id: string
    generation: number
    observed_at: string
    is_current: boolean
    latest_observed_at: string | null
  } | null
  note: string
}
