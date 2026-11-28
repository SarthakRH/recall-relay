import { useState, type FormEvent } from 'react'
import type { EvidenceDraft } from '../../api/assistantRuns'
import type { CaseDetail } from '../../api/types'
import { useCaseAction } from '../../lib/useCaseAction'
import { ErrorRecoveryPanel } from '../Feedback'

const ORIGINS = [
  ['stock_check', 'Checked the physical stock'],
  ['supplier_transcript', 'Transcribed from supplier correspondence'],
  ['document', 'Copied from a document'],
  ['other', 'Other (explain in the note)'],
] as const

const FIELDS = [
  ['model', 'Model number'],
  ['serial', 'Serial number'],
  ['brand', 'Brand'],
  ['date_code', 'Date code'],
  ['upc', 'UPC'],
  ['label_text', 'Full label text'],
] as const

type Props = { detail: CaseDetail; onCase: (detail: CaseDetail) => void }

export function EvidencePanel({ detail, onCase, suggestion }: Props & { suggestion?: EvidenceDraft }) {
  const can = new Set(detail.available_actions)
  return (
    <section className="card" aria-labelledby="evidence-heading">
      <h2 id="evidence-heading">Evidence</h2>
      {detail.evidence.length === 0 ? (
        <p>No evidence recorded yet. A hold cannot be proposed without supporting evidence.</p>
      ) : (
        <ul className="evidence-list">
          {detail.evidence.map((e) => (
            <li key={e.id} id={`evidence-${e.id}`}>
              <p className="notice-text">{e.text}</p>
              <p className="small muted">
                {e.origin_label}
                {e.origin_note ? ` (${e.origin_note})` : ''} · {e.source_actor} · captured{' '}
                {new Date(e.captured_at).toLocaleString()} · {e.verification_status} · SHA-256{' '}
                <code>{e.content_sha256.slice(0, 12)}…</code>
              </p>
            </li>
          ))}
        </ul>
      )}
      <TaskList detail={detail} onCase={onCase} />
      {can.has('add_evidence') ? <AddEvidenceForm detail={detail} onCase={onCase} /> : null}
      {can.has('request_evidence') ? <RequestEvidenceForm key={suggestion?.id ?? "manual"} detail={detail} onCase={onCase} suggestion={suggestion} /> : null}
    </section>
  )
}

function AddEvidenceForm({ detail, onCase }: Props) {
  const [text, setText] = useState('')
  const [origin, setOrigin] = useState('stock_check')
  const [note, setNote] = useState('')
  const action = useCaseAction(onCase)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const ok = await action.submit(`/cases/${detail.id}/evidence`, {
      expected_version: detail.version,
      text,
      origin,
      origin_note: note,
    })
    if (ok) {
      setText('')
      setNote('')
    }
  }

  return (
    <form className="subform" onSubmit={submit} aria-labelledby="add-evidence-heading">
      <h3 id="add-evidence-heading">Add text evidence</h3>
      <p className="small muted">Evidence cannot be edited later. A correction is a new entry. Adding evidence invalidates any pending proposal.</p>
      <div className="field">
        <label htmlFor="evidence-text">What did you observe? (quote labels exactly)</label>
        <textarea id="evidence-text" rows={3} maxLength={5000} value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="evidence-origin">Where it came from</label>
        <select id="evidence-origin" value={origin} onChange={(e) => setOrigin(e.target.value)}>
          {ORIGINS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor="evidence-note">Origin note {origin === 'other' ? '(required)' : '(optional)'}</label>
        <input id="evidence-note" maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      {action.error ? <ErrorRecoveryPanel error={action.error} title="Evidence was not saved" /> : null}
      <button type="submit" className="button primary" disabled={action.busy || !text.trim() || (origin === 'other' && !note.trim())}>
        {action.busy ? 'Saving…' : 'Add evidence'}
      </button>
    </form>
  )
}

function RequestEvidenceForm({ detail, onCase, suggestion }: Props & { suggestion?: EvidenceDraft }) {
  const [question, setQuestion] = useState(suggestion?.payload.question.slice(0, 1000) ?? '')
  const [fields, setFields] = useState<string[]>(suggestion ? suggestion.payload.requested_fields.filter((field) => FIELDS.some(([allowed]) => allowed === field)) : ['model'])
  const [assignee, setAssignee] = useState(suggestion ? (detail.assignable_operators.some((item) => item.id === suggestion.payload.assignee_id) ? suggestion.payload.assignee_id! : '') : detail.assignable_operators[0]?.id ?? '')
  const action = useCaseAction(onCase)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const ok = await action.submit(`/cases/${detail.id}/tasks`, {
      expected_version: detail.version,
      question,
      requested_fields: fields,
      assignee_id: assignee,
    })
    if (ok) setQuestion('')
  }

  if (detail.assignable_operators.length === 0) {
    return <p className="small muted">No active operator is available to assign an evidence request.</p>
  }
  return (
    <form className="subform" onSubmit={submit} aria-labelledby="request-heading">
      <h3 id="request-heading">Request evidence from a workspace operator</h3>
      {suggestion ? <p role="status">Assistant suggestion prefilled. Review the question, fields and assignee, then submit explicitly.</p> : null}
      <div className="field">
        <label htmlFor="task-question">Exact question</label>
        <textarea id="task-question" rows={2} maxLength={1000} value={question} onChange={(e) => setQuestion(e.target.value)} />
      </div>
      <fieldset>
        <legend>Requested fields</legend>
        <div className="checkbox-row">
          {FIELDS.map(([value, label]) => (
            <label key={value} className="inline-check">
              <input
                type="checkbox"
                checked={fields.includes(value)}
                onChange={(e) => setFields(e.target.checked ? [...fields, value] : fields.filter((f) => f !== value))}
              />{' '}
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="field">
        <label htmlFor="task-assignee">Assign to</label>
        <select id="task-assignee" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
          <option value="">Choose an operator</option>
          {detail.assignable_operators.map((m) => (
            <option key={m.id} value={m.id}>
              {m.email}
            </option>
          ))}
        </select>
      </div>
      {action.error ? <ErrorRecoveryPanel error={action.error} title="The request was not created" /> : null}
      <button type="submit" className="button secondary" disabled={action.busy || !question.trim() || fields.length === 0 || !assignee}>
        {action.busy ? 'Requesting…' : 'Request evidence'}
      </button>
    </form>
  )
}

function TaskList({ detail, onCase }: Props) {
  if (detail.tasks.length === 0) return null
  return (
    <>
      <h3>Evidence requests</h3>
      <ul className="task-list">
        {detail.tasks.map((task) => (
          <li key={task.id} className="task">
            <p>
              <span className={`badge ${task.status === 'open' ? 'tone-ambiguous' : 'tone-status'}`}>
                {task.status === 'open' ? 'Open' : 'Answered'}
              </span>{' '}
              {task.question}
            </p>
            <p className="small muted">
              Fields: {task.requested_fields.join(', ')} · assigned to {task.assignee.email}
              {task.assigned_to_me ? ' (you)' : ''} · requested by {task.created_by}
            </p>
            {task.status === 'open' && task.assigned_to_me ? <ReplyForm taskId={task.id} detail={detail} onCase={onCase} /> : null}
          </li>
        ))}
      </ul>
    </>
  )
}

function ReplyForm({ taskId, detail, onCase }: Props & { taskId: string }) {
  const [text, setText] = useState('')
  const action = useCaseAction(onCase)
  return (
    <form
      className="subform"
      onSubmit={async (event) => {
        event.preventDefault()
        await action.submit(`/tasks/${taskId}/reply`, { expected_version: detail.version, text })
      }}
    >
      <div className="field">
        <label htmlFor={`reply-${taskId}`}>Your answer (quote what you saw)</label>
        <textarea id={`reply-${taskId}`} rows={2} maxLength={5000} value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      {action.error ? <ErrorRecoveryPanel error={action.error} title="The answer was not saved" /> : null}
      <button type="submit" className="button primary" disabled={action.busy || !text.trim()}>
        {action.busy ? 'Sending…' : 'Submit answer'}
      </button>
    </form>
  )
}
