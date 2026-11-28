import type { Hold, Proposal } from '../api/types'

// Three separate facts that must never be merged in the interface:
// 1. a hold was PROPOSED (no effect), 2. an APPLICATION HOLD RECORD exists, 3. someone ACKNOWLEDGED physical action.

export type StageState = 'done' | 'current' | 'not_started' | 'stopped'
export type Stage = { key: 'proposed' | 'recorded' | 'acknowledged'; title: string; state: StageState; detail: string }

export function holdStages(proposal: Proposal | null, hold: Hold | null): Stage[] {
  const proposedState: StageState = !proposal
    ? 'not_started'
    : proposal.status === 'pending_review'
      ? 'current'
      : proposal.status === 'approved'
        ? 'done'
        : 'stopped'
  const proposedDetail = !proposal
    ? 'No active hold proposal.'
    : proposal.status === 'pending_review'
      ? 'Waiting for a reviewer decision. Nothing is in effect.'
      : proposal.status === 'approved'
        ? `Approved by ${proposal.decision?.reviewer ?? 'a reviewer'}.`
        : `${proposal.status_label}. No hold was recorded from this proposal.`

  const recorded: Stage = hold
    ? { key: 'recorded', title: 'Application hold recorded', state: 'done', detail: 'The application record exists. This is not proof of physical isolation.' }
    : { key: 'recorded', title: 'Application hold recorded', state: 'not_started', detail: 'No application hold record exists.' }

  const acknowledged: Stage =
    hold?.physical_action === 'acknowledged'
      ? { key: 'acknowledged', title: 'Physical action acknowledged', state: 'done', detail: `Acknowledged by ${hold.acknowledgements[0]?.actor ?? hold.assigned_to.email}.` }
      : hold
        ? { key: 'acknowledged', title: 'Physical action acknowledged', state: 'current', detail: `NOT confirmed. Waiting for ${hold.assigned_to.email} to report what physically happened.` }
        : { key: 'acknowledged', title: 'Physical action acknowledged', state: 'not_started', detail: 'Not applicable until a hold is recorded.' }

  return [{ key: 'proposed', title: 'Hold proposed', state: proposedState, detail: proposedDetail }, recorded, acknowledged]
}

export const STAGE_STATE_TEXT: Record<StageState, string> = {
  done: 'Done',
  current: 'In progress',
  not_started: 'Not started',
  stopped: 'Stopped',
}

const TIMELINE_LABELS: Record<string, string> = {
  'case.opened': 'Case opened',
  'evidence.added': 'Evidence added',
  'evidence_task.created': 'Evidence requested',
  'evidence_task.answered': 'Evidence request answered',
  'proposal.created': 'Hold proposed (not in effect)',
  'proposal.invalidated': 'Proposal invalidated',
  'proposal.expired': 'Proposal expired',
  'proposal.rejected': 'Proposal rejected (no hold recorded)',
  'proposal.approved': 'Proposal approved',
  'hold.recorded': 'Application hold recorded (physical action NOT confirmed)',
  'hold.acknowledged': 'Physical action acknowledged',
  'case.closed': 'Case closed',
  'case.reopened': 'Case reopened',
}

export function timelineLabel(action: string): string {
  return TIMELINE_LABELS[action] ?? action
}
