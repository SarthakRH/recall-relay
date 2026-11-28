import { useState, type FormEvent } from 'react'
import type { HoldDraft } from '../../api/assistantRuns'
import type { CaseDetail, Proposal } from '../../api/types'
import { useCaseAction } from '../../lib/useCaseAction'
import { ErrorRecoveryPanel } from '../Feedback'
import { ApprovalDialog } from './ApprovalDialog'
import { ActionStages, ProposalCard } from './ProposalCard'

type Props = { detail: CaseDetail; me: string; onCase: (detail: CaseDetail) => void }

export function HoldWorkflow({ detail, me, onCase, suggestion }: Props & { suggestion?: HoldDraft }) {
  const [reviewing, setReviewing] = useState<{ proposal: Proposal; opener: HTMLElement } | null>(null)
  const can = new Set(detail.available_actions)
  const current = detail.proposals.find((p) => p.status === 'pending_review') ?? detail.proposals.find((p) => p.status === 'approved') ?? null
  const history = detail.proposals.filter((p) => p !== current)

  return (
    <section className="card" aria-labelledby="hold-heading">
      <h2 id="hold-heading">Internal hold</h2>
      <ActionStages proposal={current} hold={detail.hold} />
      {detail.hold ? <HoldRecord detail={detail} onCase={onCase} /> : null}
      {current ? (
        <ProposalCard proposal={current} canDecide={can.has('decide_proposal')} onReview={(proposal, opener) => setReviewing({ proposal, opener })} />
      ) : null}
      {can.has('draft_hold') ? <DraftHoldForm key={`${detail.version}:${suggestion?.id ?? "manual"}`} detail={detail} onCase={onCase} suggestion={suggestion} /> : null}
      {history.length ? (
        <details>
          <summary>{history.length} earlier proposal(s)</summary>
          {history.map((p) => (
            <ProposalCard key={p.id} proposal={p} canDecide={false} onReview={() => undefined} />
          ))}
        </details>
      ) : null}
      {reviewing ? (
        <ApprovalDialog
          proposal={reviewing.proposal}
          caseVersion={detail.version}
          currentUser={me}
          opener={reviewing.opener}
          onClose={() => setReviewing(null)}
          onCase={onCase}
        />
      ) : null}
    </section>
  )
}

function HoldRecord({ detail, onCase }: Omit<Props, 'me'>) {
  const hold = detail.hold!
  const acknowledged = hold.physical_action === 'acknowledged'
  return (
    <div className="hold-record" role="group" aria-labelledby="hold-record-title">
      <p id="hold-record-title" className="hold-title">
        Application hold record: {hold.quantity} unit(s) at {hold.location}
      </p>
      <p className="small">
        Recorded by approval of {hold.approved_by} on {new Date(hold.approved_at).toLocaleString()}. It is an application
        record only.
      </p>
      <p className={`physical ${acknowledged ? 'physical-done' : 'physical-pending'}`}>
        <strong>Physical action:</strong>{' '}
        {acknowledged
          ? `acknowledged by ${hold.acknowledgements[0]?.actor}`
          : `NOT CONFIRMED. ${hold.assigned_to.email} must report what physically happened.`}
      </p>
      {hold.acknowledgements.map((a) => (
        <blockquote key={a.id} className="notice-text">
          “{a.text}”
          <footer className="small muted">
            {a.actor} · happened {new Date(a.occurred_at).toLocaleString()} · recorded {new Date(a.created_at).toLocaleString()}
          </footer>
        </blockquote>
      ))}
      {detail.available_actions.includes('acknowledge') ? <AcknowledgeForm detail={detail} onCase={onCase} /> : null}
    </div>
  )
}

function localNow(): string {
  const now = new Date()
  now.setSeconds(0, 0)
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

function AcknowledgeForm({ detail, onCase }: Omit<Props, 'me'>) {
  const hold = detail.hold!
  const [text, setText] = useState('')
  const [when, setWhen] = useState(localNow())
  const [confirmed, setConfirmed] = useState(false)
  const action = useCaseAction(onCase)

  async function submit(event: FormEvent) {
    event.preventDefault()
    await action.submit(`/actions/${hold.id}/acknowledgements`, { text, occurred_at: new Date(when).toISOString() })
  }

  return (
    <form className="subform" onSubmit={submit} aria-labelledby="ack-heading">
      <h3 id="ack-heading">Acknowledge the physical action</h3>
      <p className="small">Only report what you personally did or saw. The application cannot verify physical isolation.</p>
      <div className="field">
        <label htmlFor="ack-text">What physically happened?</label>
        <textarea id="ack-text" rows={2} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="ack-when">When did it happen? (your local time)</label>
        <input id="ack-when" type="datetime-local" value={when} max={localNow()} onChange={(e) => setWhen(e.target.value)} />
      </div>
      <div className="field checkbox">
        <input id="ack-confirm" type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
        <label htmlFor="ack-confirm">I confirm this describes a physical action that has already happened.</label>
      </div>
      {action.error ? <ErrorRecoveryPanel error={action.error} title="The acknowledgement was not recorded" /> : null}
      <button type="submit" className="button primary" disabled={action.busy || !text.trim() || !when || !confirmed}>
        {action.busy ? 'Recording…' : 'Record acknowledgement'}
      </button>
    </form>
  )
}

function DraftHoldForm({ detail, onCase, suggestion }: Omit<Props, 'me'> & { suggestion?: HoldDraft }) {
  const [reason, setReason] = useState(suggestion?.payload.justification.slice(0, 1000) ?? '')
  const [quantity, setQuantity] = useState(suggestion ? 0 : detail.stock.quantity)
  const [assignee, setAssignee] = useState(suggestion ? '' : detail.assignable_operators[0]?.id ?? '')
  const [evidenceIds, setEvidenceIds] = useState<string[]>(suggestion?.payload.evidence_ids.filter((id) => detail.evidence.some((item) => item.id === id)) ?? [])
  const action = useCaseAction(onCase)

  async function submit(event: FormEvent) {
    event.preventDefault()
    await action.submit(`/cases/${detail.id}/proposals`, {
      expected_version: detail.version,
      type: 'internal_hold',
      reason,
      quantity,
      assignee_id: assignee,
      evidence_ids: evidenceIds,
    })
  }

  if (detail.evidence.length === 0) {
    return <p className="small muted">Add or request evidence before proposing a hold.</p>
  }
  return (
    <form className="subform" onSubmit={submit} aria-labelledby="draft-heading">
      <h3 id="draft-heading">Propose an internal hold</h3>
      {suggestion ? <p role="status">Assistant suggestion prefilled. Review the evidence and reason; choose quantity and assignee before explicitly creating a proposal.</p> : null}
      <p className="small muted">
        This creates a proposal only. A reviewer must approve the exact proposal before any application hold is recorded.
      </p>
      <div className="field">
        <label htmlFor="draft-quantity">Quantity (1 to {detail.stock.quantity})</label>
        <input id="draft-quantity" type="number" min={1} max={detail.stock.quantity} value={quantity}
          onChange={(e) => setQuantity(Number(e.target.value))} />
      </div>
      <div className="field">
        <label htmlFor="draft-assignee">Operator who will perform and acknowledge the physical action</label>
        <select id="draft-assignee" value={assignee} onChange={(e) => setAssignee(e.target.value)}>
          <option value="">Choose an operator</option>
          {detail.assignable_operators.map((m) => (
            <option key={m.id} value={m.id}>
              {m.email}
            </option>
          ))}
        </select>
      </div>
      <fieldset>
        <legend>Supporting evidence (at least one)</legend>
        {detail.evidence.map((e) => (
          <div key={e.id} className="field checkbox">
            <input id={`draft-ev-${e.id}`} type="checkbox" checked={evidenceIds.includes(e.id)}
              onChange={(ev) => setEvidenceIds(ev.target.checked ? [...evidenceIds, e.id] : evidenceIds.filter((i) => i !== e.id))} />
            <label htmlFor={`draft-ev-${e.id}`}>
              {e.text.length > 90 ? `${e.text.slice(0, 90)}…` : e.text} <span className="muted">({e.source_actor})</span>
            </label>
          </div>
        ))}
      </fieldset>
      <div className="field">
        <label htmlFor="draft-reason">Reason</label>
        <textarea id="draft-reason" rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
      </div>
      {action.error ? <ErrorRecoveryPanel error={action.error} title="The proposal was not created" /> : null}
      <button type="submit" className="button primary"
        disabled={action.busy || !reason.trim() || evidenceIds.length === 0 || !assignee || quantity < 1 || quantity > detail.stock.quantity}>
        {action.busy ? 'Creating…' : 'Create proposal for review'}
      </button>
    </form>
  )
}

const RESOLUTIONS = [
  ['action_completed', 'Action completed (hold recorded and physical action acknowledged)'],
  ['insufficient_evidence', 'Insufficient evidence to act (not a clearance)'],
  ['duplicate', 'Duplicate of another case'],
  ['not_applicable', 'Reviewer documented that the notice does not apply'],
] as const

export function ClosePanel({ detail, onCase }: Omit<Props, 'me'>) {
  const can = new Set(detail.available_actions)
  const [resolution, setResolution] = useState<string>(detail.hold ? 'action_completed' : 'insufficient_evidence')
  const [reason, setReason] = useState('')
  const action = useCaseAction((next) => {
    setReason('')
    onCase(next)
  })
  if (!can.has('close') && !can.has('reopen') && !detail.resolution) return null

  return (
    <section className="card" aria-labelledby="close-heading">
      <h2 id="close-heading">{detail.resolution ? 'Resolution' : 'Close the investigation'}</h2>
      {detail.resolution ? (
        <p>
          <strong>{detail.resolution.label}</strong>: “{detail.resolution.reason}”, by {detail.resolution.resolved_by} on{' '}
          {detail.resolution.resolved_at ? new Date(detail.resolution.resolved_at).toLocaleString() : ''}
        </p>
      ) : null}
      {can.has('close') ? (
        <form className="subform" onSubmit={async (e) => {
          e.preventDefault()
          await action.submit(`/cases/${detail.id}/close`, { expected_version: detail.version, resolution, reason })
        }}>
          <div className="field">
            <label htmlFor="close-resolution">Resolution</label>
            <select id="close-resolution" value={resolution} onChange={(e) => setResolution(e.target.value)}>
              {RESOLUTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="close-reason">Reason</label>
            <textarea id="close-reason" rows={2} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          {action.error ? <ErrorRecoveryPanel error={action.error} title="The case was not closed" /> : null}
          <button type="submit" className="button secondary" disabled={action.busy || !reason.trim()}>
            Close case
          </button>
        </form>
      ) : null}
      {can.has('reopen') ? (
        <form className="subform" onSubmit={async (e) => {
          e.preventDefault()
          await action.submit(`/cases/${detail.id}/reopen`, { expected_version: detail.version, reason })
        }}>
          <div className="field">
            <label htmlFor="reopen-reason">Reason for reopening</label>
            <textarea id="reopen-reason" rows={2} maxLength={2000} value={reason} onChange={(e) => setReason(e.target.value)} />
          </div>
          {action.error ? <ErrorRecoveryPanel error={action.error} title="The case was not reopened" /> : null}
          <button type="submit" className="button secondary" disabled={action.busy || !reason.trim()}>
            Reopen case
          </button>
        </form>
      ) : null}
    </section>
  )
}
