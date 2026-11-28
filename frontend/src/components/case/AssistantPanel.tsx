import { useState, type FormEvent } from 'react'
import { assistantRunsApi, runActive, type AssistantDraft, type AssistantRun, type AssistantRunsApi } from '../../api/assistantRuns'
import type { CaseDetail } from '../../api/types'
import { ASSESSMENT_LABELS, MISSING_FIELD_LABELS } from '../../lib/assistant'
import { runProblem } from '../../lib/assistantRuns'
import { useAssistantRuns } from '../../lib/useAssistantRuns'

type Props = { detail: CaseDetail; tenantId: string; onDraft?: (draft: AssistantDraft) => void; api?: AssistantRunsApi }

// Remount the entire async scope whenever context (including evidence/file hashes or permissions) changes.
export function AssistantPanel(props: Props) {
  return <RunPanel key={`${props.tenantId}:${JSON.stringify(props.detail)}`} {...props} />
}

function RunPanel({ detail, onDraft, api = assistantRunsApi }: Props) {
  const [question, setQuestion] = useState('')
  const state = useAssistantRuns(detail.id, detail.version, api)
  const { run } = state
  const canStart = detail.my_roles.some((role) => role === 'operator' || role === 'reviewer')
  const stale = !!run && (run.stale || run.status === 'stale' || run.case_version !== detail.version)
  const disabled = state.busy || !!state.uncertain || state.denied
  function submit(event: FormEvent) { event.preventDefault(); if (canStart) state.start(question) }
  return (
    <section className="card assistant-panel" aria-labelledby="assistant-heading">
      <h2 id="assistant-heading">Ask the case assistant</h2>
      <p>Get help comparing the records and spotting what’s missing. People make the decisions.</p>
      <p className="small muted">Starting a run may send stored case text to an approved external model and incur a charge. Review every answer against the evidence.</p>
      {canStart ? <form className="subform" onSubmit={submit}>
        <label htmlFor="assistant-question">Question about this case</label>
        <textarea id="assistant-question" rows={2} maxLength={500} placeholder="What agrees with the recall, and what should I verify?" value={question} disabled={disabled} onChange={(event) => setQuestion(event.target.value)} />
        <p className="small muted">{question.length}/500 characters</p>
        <button className="button secondary" type="submit" disabled={disabled || !question.trim() || (!!run && runActive(run))}>Start run</button>
      </form> : <p>Only an operator or reviewer can start a run. You can inspect previous runs.</p>}
      {state.busy ? <p role="status">Sending request…</p> : null}
      {state.opening ? <p role="status">Opening run…</p> : null}
      {state.error ? <div role="alert" className="error-panel"><p>{runProblem(state.error)}</p><p className="small">Manual evidence, proposal review and physical acknowledgement remain separate actions below.</p></div> : null}
      {state.uncertain ? <div className="subform">
        <p>The {state.uncertain.kind} response is uncertain. Check previous runs before retrying. An explicit retry uses the same body and idempotency key.</p>
        <button type="button" className="button secondary" disabled={state.busy || state.denied} onClick={state.retrySame}>Retry same {state.uncertain.kind} request</button>{' '}
        <button type="button" className="button secondary" disabled={state.busy} onClick={state.discardUncertain}>Discard retry after checking history</button>
      </div> : null}
      {run ? <>
        <p role="status" aria-live="polite">Run {run.id.slice(0, 8)}: {run.status.replaceAll('_', ' ')}{run.outcome ? ` · ${run.outcome.replaceAll('_', ' ')}` : ''}</p>
        {run.error_code ? <p className="small">Run stopped: {run.error_code.replaceAll('_', ' ')}. Review the evidence and continue manually, or explicitly start a linked follow-up.</p> : null}
        {stale ? <div className="error-panel" role="alert"><strong>Outdated result — do not apply these drafts.</strong><p>{run.stale_reason || 'The case context changed after this run.'}</p></div> : null}
        <RunResult run={run} detail={detail} stale={stale} onDraft={state.denied ? undefined : onDraft} />
        {state.paused ? <p role="status">Automatic updates paused. Refresh the run to check its status.</p> : null}
        <div className="button-row">
          <button type="button" className="button secondary" disabled={disabled} onClick={state.refreshRun}>Refresh run</button>
          {run.can_cancel && runActive(run) ? <button type="button" className="button secondary" disabled={disabled} onClick={state.cancel}>Cancel run</button> : null}
          {canStart && !runActive(run) ? <button type="button" className="button secondary" disabled={disabled} onClick={() => state.start(run.question, run.id)}>{stale ? 'Recompute as linked run' : 'Start linked follow-up'}</button> : null}
        </div>
        <p className="small muted">Cancellation stops future assistant work. It does not reverse incurred charges or any separate human action.</p>
      </> : null}
      <div className="assistant-history">
        <h3>Previous runs</h3>
        <button type="button" className="button secondary" onClick={state.refreshHistory} disabled={state.loading || state.denied}>Refresh previous runs</button>
        {state.loading ? <p role="status">Loading previous runs…</p> : state.runs.length === 0 ? <p className="small muted">No previous runs found.</p> : (
          <ul>{state.runs.map((item) => <li key={item.id}>
            <button type="button" className="button secondary" disabled={state.busy || state.denied} aria-pressed={run?.id === item.id} onClick={() => void state.open(item.id)}>
              Open run {item.id.slice(0, 8)}: {item.question}
            </button>{' '}<span>{item.status.replaceAll('_', ' ')} · case version {item.case_version}</span>
          </li>)}</ul>
        )}
      </div>
    </section>
  )
}

function RunResult({ run, detail, stale, onDraft }: { run: AssistantRun; detail: CaseDetail; stale: boolean; onDraft?: Props['onDraft'] }) {
  return <div className="assistant-result">
    <p className="small">Model attempts {run.limits.model_attempts}/{run.limits.max_model_attempts} · Tools {run.limits.tool_executions}/{run.limits.max_tool_executions} · Run limit {run.limits.deadline_seconds} seconds.</p>
    <p className="small">{run.cost.status === 'unknown' ? 'Cost pending reconciliation' : run.cost.status === 'settled' && run.cost.cost_usd !== null ? `Cost: $${run.cost.cost_usd} USD` : 'No settled cost reported'}.</p>
    <h3>Progress</h3>
    {run.steps.length ? <ol>{run.steps.map((step) => <li key={step.number}>{step.summary} <span className="small muted">({step.status}{step.error_code ? `: ${step.error_code}` : ''})</span></li>)}</ol> : <p>Waiting for worker progress.</p>}
    {run.result ? <>
      <h3>{ASSESSMENT_LABELS[run.result.assessment] ?? run.result.assessment}</h3>
      <p className="notice-text">{run.result.summary}</p>
      <h4>Missing information</h4>
      <p>{run.result.missing_fields.map((field) => MISSING_FIELD_LABELS[field] ?? field).join(', ') || 'None listed; this is not a clearance.'}</p>
      <p>Suggested next step: {run.result.suggested_next_step.replaceAll('_', ' ')}.</p>
      <h4>Evidence references</h4>
      {run.result.evidence.length ? <ol>{run.result.evidence.map((reference, index) => <li key={`${reference.span_id}:${index}`}>
        <p>{reference.claim} — <q>{reference.quote}</q></p>
        <p className="small">Stored span: <code className="wrap">{reference.span_id}</code>.{' '}
          {detail.evidence.some((item) => item.id === reference.evidence_id) ? <a href={`#evidence-${reference.evidence_id}`} onClick={(event) => {
            event.preventDefault()
            const target = document.getElementById(`evidence-${reference.evidence_id}`)
            target?.setAttribute('tabindex', '-1'); target?.focus(); target?.scrollIntoView?.({ block: 'center' })
          }}>View stored evidence</a> : <span>Evidence {reference.evidence_id} is not in this case view. Refresh the case; no source link is inferred.</span>}
        </p>
      </li>)}</ol> : <p>No evidence references returned.</p>}
    </> : <p>No validated assessment returned yet.</p>}
    <h3>Suggestions for human review</h3>
    {run.drafts.length ? run.drafts.map((draft) => {
      const outdated = stale || draft.status === 'stale' || draft.case_version !== detail.version
      return <article className="subform" key={draft.id}>
        <h4>{draft.kind.replaceAll('_', ' ')} suggestion{outdated ? ' (outdated)' : ''}</h4>
        {draft.kind === 'reviewer_handoff' ? <><p>{draft.payload.reason}</p><p>Missing: {draft.payload.missing_fields.join(', ') || 'None listed'}.</p><p className="small muted">Ask a reviewer to inspect this case through the existing manual workflow. No handoff has been submitted.</p></> : draft.kind === 'evidence_request' ? <>
          <p>{draft.payload.question}</p><p>Requested fields: {draft.payload.requested_fields.join(', ')}.</p>
          {onDraft && !outdated && detail.available_actions.includes('request_evidence') ? <button type="button" className="button secondary" onClick={() => onDraft(draft)}>Prefill evidence request</button> : null}
        </> : <>
          <p>{draft.payload.justification}</p>
          {!draft.action_ready ? <p>Not action-ready. Check current source freshness and evidence manually.</p> : null}
          {onDraft && !outdated && draft.action_ready && detail.available_actions.includes('draft_hold') ? <button type="button" className="button secondary" onClick={() => onDraft(draft)}>Prefill hold proposal</button> : null}
        </>}
        <p className="small muted">Suggestion only. Review the manual form and explicitly submit it; nothing has been created or approved.</p>
      </article>
    }) : <p>No drafts returned.</p>}
  </div>
}
