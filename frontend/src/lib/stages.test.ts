import { describe, expect, it } from 'vitest'
import type { Hold, Proposal } from '../api/types'
import { holdStages, timelineLabel } from './stages'

const proposal = (status: Proposal['status']): Proposal =>
  ({
    status,
    status_label: status,
    decision: status === 'approved' ? { decision: 'approve', reviewer: 'rev@x.test', reason: 'ok', self_review: false, created_at: '' } : null,
  }) as unknown as Proposal

const hold = (physical: Hold['physical_action']): Hold =>
  ({
    physical_action: physical,
    assigned_to: { id: '1', email: 'op@x.test' },
    acknowledgements: physical === 'acknowledged' ? [{ actor: 'op@x.test' }] : [],
  }) as unknown as Hold

const states = (p: Proposal | null, h: Hold | null) => holdStages(p, h).map((s) => s.state)

describe('holdStages', () => {
  it('a pending proposal has no effect yet', () => {
    const stages = holdStages(proposal('pending_review'), null)
    expect(stages.map((s) => s.state)).toEqual(['current', 'not_started', 'not_started'])
    expect(stages[0].detail).toMatch(/Nothing is in effect/)
  })

  it('an approved hold is recorded but physical action stays NOT confirmed', () => {
    const stages = holdStages(proposal('approved'), hold('not_confirmed'))
    expect(stages.map((s) => s.state)).toEqual(['done', 'done', 'current'])
    expect(stages[1].detail).toMatch(/not proof of physical isolation/)
    expect(stages[2].detail).toMatch(/NOT confirmed/)
  })

  it('only an acknowledgement completes the physical stage', () => {
    expect(states(proposal('approved'), hold('acknowledged'))).toEqual(['done', 'done', 'done'])
  })

  it('a rejected or invalidated proposal stops without recording a hold', () => {
    for (const status of ['rejected', 'invalidated', 'expired'] as const) {
      expect(states(proposal(status), null)).toEqual(['stopped', 'not_started', 'not_started'])
    }
  })
})

describe('timelineLabel', () => {
  it('labels the recorded hold as not physically confirmed', () => {
    expect(timelineLabel('hold.recorded')).toMatch(/NOT confirmed/)
    expect(timelineLabel('proposal.created')).toMatch(/not in effect/)
    expect(timelineLabel('unknown.event')).toBe('unknown.event')
  })

  it('never uses reassuring wording', () => {
    for (const action of ['case.closed', 'proposal.rejected', 'hold.acknowledged']) {
      expect(timelineLabel(action).toLowerCase()).not.toMatch(/\bsafe\b|cleared/)
    }
  })
})
