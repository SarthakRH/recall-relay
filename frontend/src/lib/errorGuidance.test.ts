import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import { errorGuidance } from './errorGuidance'

const conflict = (code: string) => new ApiError(409, code, 'message')

describe('errorGuidance', () => {
  it('tells the user to reload only when their view is stale', () => {
    expect(errorGuidance(conflict('STALE_PROPOSAL'))).toMatch(/Reload/)
    expect(errorGuidance(conflict('CASE_VERSION_CONFLICT'))).toMatch(/Reload/)
  })

  it('does not blame staleness for a missing required step', () => {
    for (const code of ['ACKNOWLEDGEMENT_REQUIRED', 'HOLD_EXISTS', 'PROPOSAL_PENDING']) {
      expect(errorGuidance(conflict(code))).toMatch(/required step/)
    }
  })

  it('says a network retry is safe', () => {
    expect(errorGuidance(new ApiError(0, 'NETWORK_ERROR', 'x', null, {}, true))).toMatch(/will not repeat/)
  })
})
