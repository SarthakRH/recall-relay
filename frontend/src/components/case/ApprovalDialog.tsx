import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { CaseDetail, Proposal } from '../../api/types'
import { useCaseAction } from '../../lib/useCaseAction'
import { ErrorRecoveryPanel } from '../Feedback'

type Props = {
  proposal: Proposal
  caseVersion: number
  currentUser: string
  opener: HTMLElement | null
  onClose: () => void
  onCase: (detail: CaseDetail) => void
}

/** Modal decision on one exact proposal. Approval needs a reason and a deliberate confirmation (§10.4). */
export function ApprovalDialog({ proposal, caseVersion, currentUser, opener, onClose, onCase }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [decision, setDecision] = useState<'approve' | 'reject'>('approve')
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const action = useCaseAction((detail) => {
    onCase(detail)
    close()
  })
  const p = proposal.payload

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  function close() {
    dialog.current?.close()
    onClose()
    opener?.focus() // Restore focus to the control that opened the dialog.
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    await action.submit(`/proposals/${proposal.id}/decision`, {
      decision,
      expected_version: caseVersion,
      proposal_digest: proposal.digest,
      reason,
    })
  }

  const selfReview = proposal.created_by === currentUser
  const ready = reason.trim().length > 0 && (decision === 'reject' || confirmed)

  return (
    <dialog ref={dialog} className="dialog" aria-labelledby="decision-title" onCancel={(e) => { e.preventDefault(); close() }}>
      <form onSubmit={submit}>
        <h2 id="decision-title">Decide the proposed internal hold</h2>
        <div className="scope" role="group" aria-label="Exact scope of this decision">
          <p>
            <strong>
              {p.quantity} × <code>{p.external_id}</code> {p.product_name}
            </strong>{' '}
            at {p.location}
          </p>
          <p className="small">
            CPSC {p.recall_number} (notice revision {p.recall_revision}) · stock revision {p.inventory_revision} · case
            version {caseVersion}
          </p>
          <p className="small">
            Physical action to be performed and acknowledged by <strong>{p.assignee_email}</strong>.
          </p>
          <p className="small">
            Digest <code className="wrap">{proposal.digest}</code>
          </p>
        </div>
        {selfReview ? (
          <p className="proposal-warning" role="note">
            You drafted this proposal. Deciding it yourself is recorded as self-review (allowed in a one-person demo).
          </p>
        ) : null}
        <fieldset>
          <legend>Decision</legend>
          <div className="field checkbox">
            <input id="decision-approve" type="radio" name="decision" checked={decision === 'approve'} onChange={() => setDecision('approve')} />
            <label htmlFor="decision-approve">Approve: record the application hold</label>
          </div>
          <div className="field checkbox">
            <input id="decision-reject" type="radio" name="decision" checked={decision === 'reject'} onChange={() => setDecision('reject')} />
            <label htmlFor="decision-reject">Reject: record no hold; stock records stay unchanged</label>
          </div>
        </fieldset>
        <div className="field">
          <label htmlFor="decision-reason">Reason (required)</label>
          <textarea id="decision-reason" rows={3} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
        {decision === 'approve' ? (
          <div className="field checkbox">
            <input id="decision-confirm" type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
            <label htmlFor="decision-confirm">
              I reviewed the evidence. I understand this records an <strong>application hold only</strong>. It does not
              move or isolate any physical stock; the assigned operator must acknowledge that separately.
            </label>
          </div>
        ) : null}
        {action.error ? <ErrorRecoveryPanel error={action.error} title="The decision was not recorded" /> : null}
        <div className="dialog-actions">
          <button type="button" className="button secondary" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="button primary" disabled={!ready || action.busy}>
            {action.busy ? 'Recording…' : decision === 'approve' ? 'Approve and record hold' : 'Reject proposal'}
          </button>
        </div>
      </form>
    </dialog>
  )
}
