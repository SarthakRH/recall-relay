// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { ApiError, request } from '../../api/client'
import type { AssistantRun, AssistantRunsApi } from '../../api/assistantRuns'
import type { CaseDetail } from '../../api/types'
import { AssistantPanel } from './AssistantPanel'
import { CaseDetailPage } from '../../pages/CaseDetailPage'
import { caseFixture, evidenceSuggestion, handoffSuggestion, holdSuggestion, runFixture } from './assistantRunFixtures'

vi.mock('../../api/client', async (original) => ({ ...await original<typeof import('../../api/client')>(), request: vi.fn() }))
const fixture = () => ({
  list: vi.fn<AssistantRunsApi['list']>().mockResolvedValue({ results: [] }),
  get: vi.fn<AssistantRunsApi['get']>(), start: vi.fn<AssistantRunsApi['start']>(), cancel: vi.fn<AssistantRunsApi['cancel']>(),
})
const deferred = <T,>() => {
  let resolve!: (value: T) => void
  let reject!: (error: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const settle = async () => { await act(async () => { await Promise.resolve() }) }
const ask = async (question = 'Which identifiers are missing?') => {
  fireEvent.change(screen.getByLabelText('Question about this case'), { target: { value: question } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Start run' })) })
}
const showRun = async (run: AssistantRun, api = fixture()) => {
  api.list.mockResolvedValue({ results: [run] }); api.get.mockResolvedValue({ run })
  const view = render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
  await settle()
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Open run/ })) })
  return { api, view }
}
beforeEach(() => { vi.useFakeTimers(); vi.mocked(request).mockReset() })
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks() })

describe('mounted Case Assistant', () => {
  it('lists history, opens runs, polls without overlap and stops at terminal human handoff', async () => {
    const api = fixture()
    const next = deferred<{ run: AssistantRun }>()
    const running = runFixture({ status: 'running' })
    api.list.mockResolvedValue({ results: [running] })
    api.get.mockResolvedValueOnce({ run: running }).mockReturnValueOnce(next.promise).mockResolvedValue({ run: runFixture({ status: 'waiting_for_human', can_cancel: false, version: 3 }) })
    render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
    await settle()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Open run/ })) })
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    await act(async () => { await vi.advanceTimersByTimeAsync(9000) })
    expect(api.get).toHaveBeenCalledTimes(2)
    await act(async () => { next.resolve({ run: running }); await next.promise })
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(screen.getByText(/Run run-1111: waiting for human/)).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.get).toHaveBeenCalledTimes(3)
  })

  it('starts with current version and a unique key, then only polls GET', async () => {
    const api = fixture(); api.start.mockResolvedValue({ run: runFixture() }); api.get.mockResolvedValue({ run: runFixture({ status: 'succeeded' }) })
    render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
    await ask()
    expect(api.start).toHaveBeenCalledWith('case-1', { question: 'Which identifiers are missing?', expected_version: 3 }, expect.stringMatching(/^web-/), expect.any(AbortSignal))
    await act(async () => { await vi.advanceTimersByTimeAsync(12000) })
    expect(api.start).toHaveBeenCalledTimes(1); expect(api.get).toHaveBeenCalledTimes(1)
  })

  it('never automatically retries uncertain starts; explicit replay preserves body and key', async () => {
    const api = fixture(); api.start.mockRejectedValueOnce(new ApiError(0, 'NETWORK_ERROR', 'offline')).mockResolvedValueOnce({ run: runFixture({ status: 'succeeded' }) })
    render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
    await ask()
    await act(async () => { await vi.advanceTimersByTimeAsync(30000) })
    expect(api.start).toHaveBeenCalledTimes(1)
    expect((screen.getByLabelText('Question about this case') as HTMLTextAreaElement).disabled).toBe(true)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retry same start request' })) })
    expect(api.start.mock.calls[1].slice(0, 3)).toEqual(api.start.mock.calls[0].slice(0, 3))
  })

  it('uses cancellation permission and preserves an uncertain cancellation key', async () => {
    const api = fixture()
    await showRun(runFixture({ status: 'running' }), api)
    api.cancel.mockRejectedValueOnce(new ApiError(502, 'UPSTREAM', 'uncertain')).mockResolvedValueOnce({ run: runFixture({ status: 'cancelled', can_cancel: false, version: 3 }) })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Cancel run' })) })
    await act(async () => { await vi.advanceTimersByTimeAsync(20000) })
    expect(api.cancel).toHaveBeenCalledTimes(1)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retry same cancel request' })) })
    expect(api.cancel.mock.calls[0].slice(0, 2)).toEqual(api.cancel.mock.calls[1].slice(0, 2))
    expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull()
    expect(screen.getByText(/does not reverse incurred charges/)).toBeTruthy()
  })

  it('does not show cancellation without can_cancel', async () => {
    await showRun(runFixture({ status: 'running', can_cancel: false }))
    expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull()
  })

  it('renders assessment, limits, server spans and model markup as plain text, with unknown cost pending', async () => {
    const result = runFixture({ status: 'succeeded', cost: { status: 'unknown', cost_usd: null },
      steps: [{ number: 1, kind: 'system', tool_name: '', status: 'ok', error_code: '', summary: 'Checked stored context', created_at: '' }],
      result: { assessment: 'possible_match', summary: '<img src=x onerror=alert(1)>', missing_fields: ['serial'], suggested_next_step: 'human_review', evidence: [{ evidence_id: 'evidence-1', span_id: 'evidence:evidence-1:0:22', claim: 'Stored label', quote: 'SYNTHETIC label H7131' }] },
    })
    await showRun(result)
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeTruthy()
    expect(document.querySelector('img')).toBeNull()
    expect(screen.getByText('Cost pending reconciliation.')).toBeTruthy()
    expect(screen.queryByText(/Cost: \$0/)).toBeNull()
    expect(screen.getByRole('link', { name: 'View stored evidence' }).getAttribute('href')).toBe('#evidence-evidence-1')
    expect(screen.getByText('evidence:evidence-1:0:22')).toBeTruthy()
    expect(screen.getByText(/Model attempts 0\/5/)).toBeTruthy()
  })

  it('marks stale results, disallows prefill and starts a linked recompute with current version', async () => {
    const api = fixture(); const onDraft = vi.fn()
    const stale = runFixture({ status: 'stale', stale: true, case_version: 2, drafts: [evidenceSuggestion, holdSuggestion] })
    api.list.mockResolvedValue({ results: [stale] }); api.get.mockResolvedValue({ run: stale }); api.start.mockResolvedValue({ run: runFixture({ id: 'linked-new', parent_run_id: stale.id }) })
    render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} onDraft={onDraft} />)
    await settle(); await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Open run/ })) })
    expect(screen.getByText(/Outdated result/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Prefill/ })).toBeNull()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Recompute as linked run' })) })
    expect(api.start.mock.calls[0][1]).toEqual({ question: stale.question, expected_version: 3, parent_run_id: stale.id })
    expect(onDraft).not.toHaveBeenCalled()
  })

  it.each([
    [503, 'AI_DISABLED', 'AI is turned off.'], [503, 'AI_PRICE_UNAPPROVED', 'No approved assistant route'],
    [429, 'AI_BUDGET_EXCEEDED', 'budget or request limit'], [409, 'ASSISTANT_RUN_ACTIVE', 'run is already active'],
    [409, 'CASE_VERSION_CONFLICT', 'case changed'], [409, 'IDEMPOTENCY_CONFLICT', 'key belongs to a different request'],
  ])('shows guidance for %s %s without automatic mutation retries', async (status, code, text) => {
    const api = fixture(); api.start.mockRejectedValue(new ApiError(Number(status), String(code), 'synthetic'))
    render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
    await ask(); expect(screen.getByText(new RegExp(String(text)))).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(20000) })
    expect(api.start).toHaveBeenCalledTimes(1)
  })

  it.each(['workspace', 'case', 'version', 'evidence', 'file', 'unmount'])('fences late start success and rejection after %s change', async (change) => {
    const api = fixture(); const pending = deferred<{ run: AssistantRun }>(); api.start.mockReturnValue(pending.promise)
    const original = caseFixture()
    const view = render(<AssistantPanel detail={original} tenantId="tenant-1" api={api} />)
    await ask()
    if (change === 'unmount') view.unmount()
    else {
      const next = change === 'case' ? caseFixture({ id: 'case-2' }) : change === 'version' ? caseFixture({ version: 4 }) : change === 'evidence' ? caseFixture({ evidence: [{ ...original.evidence[0], content_sha256: 'different' }] }) : change === 'file' ? caseFixture({ stock: { ...original.stock, source: { ...original.stock.source, file_name: 'other.csv' } } }) : original
      view.rerender(<AssistantPanel detail={next} tenantId={change === 'workspace' ? 'tenant-2' : 'tenant-1'} api={api} />)
    }
    expect(api.start.mock.calls[0][3].aborted).toBe(true)
    await act(async () => { pending.resolve({ run: runFixture({ status: 'succeeded' }) }); await pending.promise })
    expect(screen.queryByText(/Run run-1111:/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Retry same start request' })).toBeNull()
  })

  it('fences a rejected mutation after context replacement', async () => {
    const api = fixture(); const pending = deferred<{ run: AssistantRun }>(); api.start.mockReturnValue(pending.promise)
    const view = render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
    await ask(); view.rerender(<AssistantPanel detail={caseFixture({ version: 4 })} tenantId="tenant-1" api={api} />)
    await act(async () => { pending.reject(new Error('old rejection')); try { await pending.promise } catch { /* expected */ } })
    expect(screen.queryByRole('alert')).toBeNull()
    expect((screen.getByRole('button', { name: 'Start run' }) as HTMLButtonElement).disabled).toBe(true) // empty question
  })

  it('ignores old history/open responses when another run or workspace is selected', async () => {
    const api = fixture(); const first = runFixture(); const second = runFixture({ id: 'run-22222222', question: 'Second question', status: 'succeeded' })
    const delayed = deferred<{ run: AssistantRun }>()
    api.list.mockResolvedValue({ results: [first, second] }); api.get.mockReturnValueOnce(delayed.promise).mockResolvedValueOnce({ run: second })
    const view = render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
    await settle(); fireEvent.click(screen.getByRole('button', { name: /Open run run-1111/ }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Open run run-2222/ })) })
    await act(async () => { delayed.resolve({ run: first }); await delayed.promise })
    expect(screen.getByText(/Run run-2222:/)).toBeTruthy(); expect(screen.queryByText(/Run run-1111:/)).toBeNull()
    const history = deferred<{ results: AssistantRun[] }>(); api.list.mockReturnValueOnce(history.promise).mockResolvedValueOnce({ results: [] })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh previous runs' }))
    view.rerender(<AssistantPanel detail={caseFixture()} tenantId="tenant-2" api={api} />)
    await act(async () => { history.resolve({ results: [first] }); await history.promise })
    expect(screen.queryByRole('button', { name: /Open run run-1111/ })).toBeNull()
  })

  it('stops polling on permission loss and unmount, with no mutation', async () => {
    const api = fixture(); const running = runFixture({ status: 'running' })
    api.list.mockResolvedValue({ results: [running] }); api.get.mockResolvedValueOnce({ run: running }).mockRejectedValueOnce(new ApiError(403, 'ROLE_REQUIRED', 'revoked'))
    const { view } = await showRun(running, api)
    // showRun supplies default get responses; install the revoked response for the poll.
    api.get.mockRejectedValueOnce(new ApiError(403, 'ROLE_REQUIRED', 'revoked'))
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    const count = api.get.mock.calls.length
    await act(async () => { await vi.advanceTimersByTimeAsync(10000) })
    expect(api.get).toHaveBeenCalledTimes(count); expect(screen.getByText(/session or permission/)).toBeTruthy()
    view.unmount(); expect(api.start).not.toHaveBeenCalled(); expect(api.cancel).not.toHaveBeenCalled()
  })

  it('pauses after 120 GET polls and resumes only on explicit refresh', async () => {
    const { api } = await showRun(runFixture({ status: 'running' }))
    for (let i = 0; i < 120; i++) await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(api.get).toHaveBeenCalledTimes(121)
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.get).toHaveBeenCalledTimes(121)
    expect(screen.getByText(/Automatic updates paused/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Refresh run' }))
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(api.get).toHaveBeenCalledTimes(122)
  })
})

async function mountCase(drafts = [evidenceSuggestion, holdSuggestion, handoffSuggestion]) {
  const detail = caseFixture()
  const done = runFixture({ status: 'waiting_for_human', can_cancel: false, drafts })
  vi.mocked(request).mockImplementation(async <T,>(method: string, path: string): Promise<T> => {
    if (method === 'POST') return { case: { ...detail, version: 4 } } as T
    if (path === '/cases/case-1') return detail as T
    if (path === '/cases/case-1/assistant/runs') return { results: [done] } as T
    if (path === `/assistant/runs/${done.id}`) return { run: done } as T
    if (path.includes('photos')) return { results: [], next_cursor: null, has_more: false } as T
    throw new Error(`Unexpected request ${method} ${path}`)
  })
  const view = render(<CaseDetailPage caseId="case-1" tenantId="tenant-1" me="reviewer@test.invalid" />)
  await settle(); await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Open run/ })) })
  return view
}

describe('mounted case page suggestion/manual boundaries', () => {
  it('prefills evidence only on click and submits only after explicit human action', async () => {
    await mountCase()
    expect((screen.getByLabelText('Exact question') as HTMLTextAreaElement).value).toBe('')
    fireEvent.click(screen.getByRole('button', { name: 'Prefill evidence request' }))
    expect((screen.getByLabelText('Exact question') as HTMLTextAreaElement).value).toBe('Please read the serial label.')
    expect(document.activeElement).toBe(screen.getByLabelText('Exact question'))
    expect(vi.mocked(request).mock.calls.filter(([method]) => method === 'POST')).toHaveLength(0)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Request evidence' })) })
    const posts = vi.mocked(request).mock.calls.filter(([method]) => method === 'POST')
    expect(posts).toHaveLength(1); expect(posts[0][1]).toBe('/cases/case-1/tasks')
    expect(posts[0][2]).toMatchObject({ noAutoRetry: true, body: { expected_version: 3, question: 'Please read the serial label.', requested_fields: ['serial'], assignee_id: 'operator-1' } })
  })

  it('prefills hold evidence/reason, requires human quantity/assignee and never approves or acknowledges', async () => {
    await mountCase()
    fireEvent.click(screen.getByRole('button', { name: 'Prefill hold proposal' }))
    expect((screen.getByLabelText('Reason') as HTMLTextAreaElement).value).toBe('Compare the label with the saved notice.')
    expect((screen.getByLabelText('Quantity (1 to 4)') as HTMLInputElement).value).toBe('0')
    expect((screen.getByRole('button', { name: 'Create proposal for review' }) as HTMLButtonElement).disabled).toBe(true)
    expect(vi.mocked(request).mock.calls.filter(([method]) => method === 'POST')).toHaveLength(0)
    fireEvent.change(screen.getByLabelText('Quantity (1 to 4)'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Operator who will perform and acknowledge the physical action'), { target: { value: 'operator-1' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Create proposal for review' })) })
    const posts = vi.mocked(request).mock.calls.filter(([method]) => method === 'POST')
    expect(posts).toHaveLength(1); expect(posts[0][1]).toBe('/cases/case-1/proposals')
    expect(posts[0][2]).toMatchObject({ body: { quantity: 2, assignee_id: 'operator-1', evidence_ids: ['evidence-1'] }, noAutoRetry: true })
  })

  it('keeps reviewer handoff and non-action-ready holds as suggestions without submission endpoints', async () => {
    await mountCase([{ ...holdSuggestion, action_ready: false }, handoffSuggestion])
    expect(screen.queryByRole('button', { name: 'Prefill hold proposal' })).toBeNull()
    expect(screen.getByText(/No handoff has been submitted/)).toBeTruthy()
    expect(vi.mocked(request).mock.calls.filter(([method]) => method === 'POST')).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Request evidence' })).toBeTruthy()
  })

  it('fences a late case load when workspace/case changes', async () => {
    const old = deferred<CaseDetail>()
    vi.mocked(request).mockImplementation(async <T,>(_method: string, path: string): Promise<T> => {
      if (path === '/cases/case-1') return old.promise as Promise<T>
      if (path === '/cases/case-2') return caseFixture({ id: 'case-2', stock: { ...caseFixture().stock, product_name: 'New workspace stock' } }) as T
      return { results: [], next_cursor: null, has_more: false } as T
    })
    const view = render(<CaseDetailPage caseId="case-1" tenantId="tenant-1" me="member" />)
    view.rerender(<CaseDetailPage caseId="case-2" tenantId="tenant-2" me="member" />)
    // The old case response cannot replace the new workspace.
    await act(async () => { old.resolve(caseFixture()); await old.promise })
    expect(screen.queryByRole('heading', { name: /SYN-1 Synthetic stock/ })).toBeNull()
  })
})

it('pauses on a disconnected GET and resumes through explicit refresh without a duplicate start', async () => {
  const { api } = await showRun(runFixture({ status: 'running' }))
  api.get.mockRejectedValueOnce(new ApiError(0, 'NETWORK_ERROR', 'offline'))
  await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
  const count = api.get.mock.calls.length
  await act(async () => { await vi.advanceTimersByTimeAsync(10000) })
  expect(api.get).toHaveBeenCalledTimes(count)
  api.get.mockResolvedValue({ run: runFixture({ status: 'succeeded', can_cancel: false, version: 3 }) })
  fireEvent.click(screen.getByRole('button', { name: 'Refresh run' }))
  await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
  expect(screen.getByText(/Run run-1111: succeeded/)).toBeTruthy()
  expect(api.start).not.toHaveBeenCalled()
})

it.each(['poll', 'cancel'])('ignores delayed %s response and cleanup after evidence/context changes', async (kind) => {
  const { api, view } = await showRun(runFixture({ status: 'running' }))
  const late = deferred<{ run: AssistantRun }>()
  if (kind === 'poll') {
    api.get.mockReturnValueOnce(late.promise)
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
  } else {
    api.cancel.mockReturnValueOnce(late.promise)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel run' }))
  }
  api.list.mockResolvedValue({ results: [] })
  view.rerender(<AssistantPanel detail={caseFixture({ version: 4 })} tenantId="tenant-1" api={api} />)
  const signal = kind === 'poll' ? api.get.mock.calls.at(-1)![1] : api.cancel.mock.calls[0][2]
  expect(signal.aborted).toBe(true)
  await act(async () => { late.resolve({ run: runFixture({ status: 'cancelled', version: 8 }) }); await late.promise })
  expect(screen.queryByText(/Run run-1111:/)).toBeNull()
  expect(screen.queryByRole('alert')).toBeNull()
  const count = api.get.mock.calls.length
  await act(async () => { await vi.advanceTimersByTimeAsync(10000) })
  expect(api.get).toHaveBeenCalledTimes(count)
})

it('does not dispatch twice on a double submit', async () => {
  const api = fixture(); const pending = deferred<{ run: AssistantRun }>(); api.start.mockReturnValue(pending.promise)
  render(<AssistantPanel detail={caseFixture()} tenantId="tenant-1" api={api} />)
  fireEvent.change(screen.getByLabelText('Question about this case'), { target: { value: 'Synthetic question' } })
  const button = screen.getByRole('button', { name: 'Start run' })
  fireEvent.click(button); fireEvent.click(button)
  expect(api.start).toHaveBeenCalledTimes(1)
})
