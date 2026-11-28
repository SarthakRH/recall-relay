import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import type { AssistantExplanation, CaseDetail } from '../api/types'
import { assistantProblem, citationTarget, costText, evidenceAccount, PROTOTYPE_LABEL } from './assistant'

const detail = {
  evidence: [{ id: 'e1' }, { id: 'e2' }],
  notice: { identifiers: [{ id: 'i1', value: 'H7131' }] },
} as unknown as CaseDetail

function result(overrides: Partial<AssistantExplanation> = {}): AssistantExplanation {
  return {
    run_id: 'r1',
    status: 'abstained',
    answer: { assessment: 'insufficient_evidence', summary: 's', missing_fields: [], citations: [] },
    case_version: 3,
    omitted_evidence: 0,
    evidence: { sent: ['e1', 'e2'], uncited: ['e2'], omitted: [] },
    cost_usd: '0.000422',
    read_only: true,
    prototype: true,
    ...overrides,
  }
}

describe('assistant panel helpers', () => {
  it('keeps the exact prototype label', () => {
    expect(PROTOTYPE_LABEL).toBe('Prototype — read-only; cannot take actions.')
  })

  it('links citations only to sources that exist on the page', () => {
    expect(citationTarget('evidence:e2', detail)).toEqual({ anchor: 'evidence-e2', label: 'Evidence 2' })
    expect(citationTarget('identifier:i1', detail)?.anchor).toBe('identifier-i1')
    expect(citationTarget('notice:n1:title', detail)?.label).toBe('Notice title')
    expect(citationTarget('comparison:c1:f5', detail)?.anchor).toBe('comparison-heading')
    expect(citationTarget('stock:s1', detail)?.anchor).toBe('stock-heading')
    expect(citationTarget('evidence:unknown', detail)).toBeNull()
    expect(citationTarget('javascript:alert(1)', detail)).toBeNull()
  })

  it('counts sent, cited, uncited and omitted evidence', () => {
    const account = evidenceAccount(result({ omitted_evidence: 1 }))
    expect(account).toMatchObject({ sent: 2, cited: 1, uncited: 1, omitted: 1 })
    expect(account.text).toBe('2 evidence items sent to the model · 1 cited · 1 uncited · 1 omitted (not sent)')
  })

  it('states unknown cost explicitly', () => {
    expect(costText(result())).toBe('Provider-reported cost: $0.000422.')
    expect(costText(result({ cost_usd: null }))).toMatch(/not reported/)
  })

  it('explains disabled, cap, timeout, tenant, CSRF and network failures without retrying', () => {
    const problem = (status: number, code: string, message = 'm') => assistantProblem(new ApiError(status, code, message))
    expect(problem(503, 'AI_DISABLED')).toMatchObject({ title: 'The assistant is turned off', mayHaveBeenCharged: false })
    expect(problem(429, 'AI_BUDGET_EXCEEDED').mayHaveBeenCharged).toBe(false)
    expect(problem(503, 'AI_TIMEOUT_AFTER_DISPATCH').mayHaveBeenCharged).toBe(true)
    expect(problem(404, 'NOT_FOUND').title).toBe('Case not available')
    expect(problem(403, 'PERMISSION_DENIED', 'CSRF Failed: CSRF token missing.').detail).toMatch(/Nothing was sent/)
    expect(problem(403, 'NO_ACTIVE_MEMBERSHIP', 'You no longer have access.').detail).toBe('You no longer have access.')
    const network = assistantProblem(new ApiError(0, 'NETWORK_ERROR', 'x'))
    expect(network.mayHaveBeenCharged).toBe(true)
    expect(network.detail).toMatch(/not retried/)
  })
})
