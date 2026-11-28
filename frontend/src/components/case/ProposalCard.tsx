import type { Hold, Proposal } from '../../api/types'
import { holdStages, STAGE_STATE_TEXT } from '../../lib/stages'

export function ActionStages({ proposal, hold }: { proposal: Proposal | null; hold: Hold | null }) {
  return (
    <ol className="stages" aria-label="Hold progress">
      {holdStages(proposal, hold).map((stage, index) => (
        <li key={stage.key} className={`stage stage-${stage.state}`}>
          <span className="stage-number" aria-hidden="true">
            {index + 1}
          </span>
          <div>
            <p className="stage-title">
              {stage.title}: <strong>{STAGE_STATE_TEXT[stage.state]}</strong>
            </p>
            <p className="small">{stage.detail}</p>
          </div>
        </li>
      ))}
    </ol>
  )
}

type Props = {
  proposal: Proposal
  canDecide: boolean
  onReview: (proposal: Proposal, opener: HTMLButtonElement) => void
}

export function ProposalCard({ proposal, canDecide, onReview }: Props) {
  const p = proposal.payload
  const pending = proposal.status === 'pending_review'
  return (
    <article className={`proposal proposal-${proposal.status}`} aria-labelledby={`proposal-${proposal.id}`}>
      <header className="proposal-header">
        <h3 id={`proposal-${proposal.id}`}>Proposed internal hold</h3>
        <span className={`badge ${pending ? 'tone-ambiguous' : proposal.status === 'approved' ? 'tone-exact' : 'tone-status'}`}>
          {proposal.status_label}
        </span>
      </header>
      {pending ? <p className="proposal-warning">Proposal only. Nothing is in effect until a reviewer approves it.</p> : null}
      {proposal.status_reason && proposal.status !== 'approved' ? (
        <p className="small">
          <strong>{proposal.status === 'rejected' ? 'Rejection reason' : 'Why'}:</strong> {proposal.status_reason}
        </p>
      ) : null}
      <dl className="facts">
        <dt>Stock</dt>
        <dd>
          <code>{p.external_id}</code> {p.product_name} (stock revision {p.inventory_revision})
        </dd>
        <dt>Quantity</dt>
        <dd>{p.quantity}</dd>
        <dt>Location</dt>
        <dd>{p.location}</dd>
        <dt>Notice</dt>
        <dd>
          CPSC {p.recall_number}, notice revision {p.recall_revision}
        </dd>
        <dt>Physical action by</dt>
        <dd>{p.assignee_email}</dd>
        <dt>Supporting evidence</dt>
        <dd>{p.supporting_evidence_ids.length} item(s)</dd>
        <dt>Reason</dt>
        <dd>{p.reason}</dd>
        <dt>Case version</dt>
        <dd>{proposal.case_version}</dd>
        <dt>Digest</dt>
        <dd>
          <code className="wrap">{proposal.digest}</code>
        </dd>
        <dt>Drafted</dt>
        <dd>
          {proposal.created_by}, {new Date(proposal.created_at).toLocaleString()}
          {pending ? ` · expires ${new Date(proposal.expires_at).toLocaleString()}` : ''}
        </dd>
      </dl>
      {proposal.decision ? (
        <p className="small">
          {proposal.decision.decision === 'approve' ? 'Approved' : 'Rejected'} by {proposal.decision.reviewer} on{' '}
          {new Date(proposal.decision.created_at).toLocaleString()}: “{proposal.decision.reason}”
          {proposal.decision.self_review ? ' (the same person drafted and decided; one-person demo)' : ''}
        </p>
      ) : null}
      {pending && canDecide ? (
        <button type="button" className="button primary" onClick={(event) => onReview(proposal, event.currentTarget)}>
          Review and decide…
        </button>
      ) : null}
      {pending && !canDecide ? <p className="small muted">A reviewer must decide this proposal.</p> : null}
    </article>
  )
}
