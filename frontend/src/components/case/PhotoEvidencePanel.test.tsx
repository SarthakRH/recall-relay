// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, cleanup } from '@testing-library/react'
import type { CaseDetail } from '../../api/types'
import type { PhotoApi, PhotoStatus } from '../../api/photos'
import { ApiError } from '../../api/client'
import { PhotoEvidencePanel } from './PhotoEvidencePanel'

const detail = (id = 'case-1', version = 3) => ({ id, version, available_actions: ['add_evidence'], my_roles: ['operator'] }) as CaseDetail
const pending = <T,>() => {
  let resolve!: (value: T) => void
  let reject!: (reason: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const ready = (id = 'photo-1'): PhotoStatus => ({
  photo_id: id, status: 'ready', state: 'ready', attention_code: '', failure_code: '', media_type: 'image/jpeg',
  original_sha256: 'a'.repeat(64), derivative_sha256: 'b'.repeat(64), derivative_size: 10,
  created_by: 'operator@example.test', created_at: '2026-10-15T00:00:00Z', ready_at: '2026-10-15T00:01:00Z',
  evidence_id: null, can_attach: true,
})
const processing = (id = 'photo-1'): PhotoStatus => ({ ...ready(id), status: 'pending', state: 'processing', derivative_sha256: null, derivative_size: null, ready_at: null, can_attach: false })
const fixture = () => ({
  upload: vi.fn<PhotoApi['upload']>(),
  list: vi.fn<PhotoApi['list']>().mockResolvedValue({ results: [], next_cursor: null, has_more: false }),
  status: vi.fn<PhotoApi['status']>(),
  attach: vi.fn<PhotoApi['attach']>(),
  caseDetail: vi.fn<PhotoApi['caseDetail']>(),
  retry: vi.fn<PhotoApi['retry']>(),
  content: vi.fn<PhotoApi['content']>(),
})
const select = (name = 'label.jpg', type = 'image/jpeg', size = 10) => {
  const file = new File([new Uint8Array(size)], name, { type })
  fireEvent.change(screen.getByLabelText('Choose photo'), { target: { files: [file] } })
  return file
}
const submitUpload = () => fireEvent.click(screen.getByRole('button', { name: 'Upload photo' }))

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { cleanup(); vi.useRealTimers() })

describe('photo evidence component', () => {
  it('checks JPEG/PNG and 5 MiB before any upload and displays upload as pending', async () => {
    const api = fixture()
    api.upload.mockResolvedValue({ photo_id: 'photo-1', status: 'pending' })
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    select('bad.gif', 'image/gif')
    expect(screen.getByRole('button', { name: 'Upload photo' }).hasAttribute('disabled')).toBe(true)
    select('huge.png', 'image/png', 5 * 1024 * 1024 + 1)
    expect(screen.getByText('The photo must be 5 MiB or smaller.')).toBeTruthy()
    select()
    await act(async () => { submitUpload() })
    expect(api.upload).toHaveBeenCalledTimes(1)
    expect(screen.getByText(/Pending processing/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Attach to case evidence' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Download sanitized photo' })).toBeNull()
  })

  it('shows upload failure and never retries the mutation', async () => {
    const api = fixture()
    api.upload.mockRejectedValue(new Error('storage unavailable'))
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    select()
    await act(async () => { submitUpload() })
    expect(screen.getByText(/storage unavailable/)).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.upload).toHaveBeenCalledTimes(1)
  })

  it('ignores delayed upload success, error and cleanup after file, case or tenant changes', async () => {
    const api = fixture()
    const first = pending<{ photo_id: string; status: 'pending' }>()
    api.upload.mockReturnValueOnce(first.promise)
    const view = render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    select()
    submitUpload()
    select('other.png', 'image/png')
    await act(async () => { first.resolve({ photo_id: 'old', status: 'pending' }); await first.promise })
    expect(screen.queryByText(/Pending processing/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Upload photo' }).hasAttribute('disabled')).toBe(false)

    const second = pending<{ photo_id: string; status: 'pending' }>()
    api.upload.mockReturnValueOnce(second.promise)
    submitUpload()
    view.rerender(<PhotoEvidencePanel detail={detail('case-2')} tenantId="tenant-2" onCase={vi.fn()} api={api} />)
    await act(async () => { second.reject(new Error('old error')); try { await second.promise } catch { /* expected */ } })
    expect(screen.queryByText('old error')).toBeNull()
    view.unmount()
  })

  it('polls GET status at a bounded interval and stops at ready; download is available only then', async () => {
    const api = fixture()
    api.upload.mockResolvedValue({ photo_id: 'photo-1', status: 'pending' })
    api.status.mockResolvedValueOnce(processing()).mockResolvedValueOnce(ready())
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    select()
    await act(async () => { submitUpload() })
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(api.status).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(screen.getByText(/Ready to review/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Download sanitized photo' })).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.status).toHaveBeenCalledTimes(2)
  })

  it('polls a listed processing photo through the individual status endpoint', async () => {
    const api = fixture()
    api.list.mockResolvedValue({ results: [processing('listed-photo')], next_cursor: null, has_more: false })
    api.status.mockResolvedValue(ready('listed-photo'))
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    await act(async () => { await Promise.resolve() })
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(api.status).toHaveBeenCalledWith('case-1', 'listed-photo')
    expect(screen.getByText(/Ready to review/)).toBeTruthy()
  })

  it('ignores a delayed status response after a new file is selected', async () => {
    const api = fixture()
    const oldStatus = pending<PhotoStatus>()
    api.upload.mockResolvedValue({ photo_id: 'photo-1', status: 'pending' })
    api.status.mockReturnValue(oldStatus.promise)
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    select()
    await act(async () => { submitUpload() })
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    select('new.png', 'image/png')
    await act(async () => { oldStatus.resolve(ready()); await oldStatus.promise })
    expect(screen.queryByText(/Ready to review/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Download sanitized photo' })).toBeNull()
  })

  it('loads subsequent pages and shows stopped attention and failed states without a processing retry', async () => {
    const api = fixture()
    api.list.mockResolvedValueOnce({ results: [{ ...processing('attention'), state: 'needs_attention', attention_code: 'processing_job_missing' }], next_cursor: 'opaque-next', has_more: true })
      .mockResolvedValueOnce({ results: [{ ...processing('failed'), status: 'failed', state: 'failed', failure_code: 'invalid_image' }], next_cursor: null, has_more: false })
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    await act(async () => { await Promise.resolve() })
    expect(screen.getByText(/Needs attention; processing stopped/)).toBeTruthy()
    expect(screen.getByText(/processing job missing/)).toBeTruthy()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Load more photos' })) })
    expect(api.list).toHaveBeenNthCalledWith(2, 'case-1', 'opaque-next')
    expect(screen.getByText(/Processing failed; upload a new photo/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Retry processing' })).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.status).not.toHaveBeenCalled()
  })

  it('ignores a delayed list error after the selected file changes', async () => {
    const api = fixture()
    const oldList = pending<{ results: PhotoStatus[]; next_cursor: null; has_more: false }>()
    api.list.mockReturnValueOnce(oldList.promise)
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    select()
    await act(async () => { await Promise.resolve() })
    await act(async () => { oldList.reject(new Error('old list error')); try { await oldList.promise } catch { /* expected */ } })
    expect(screen.queryByText(/old list error/)).toBeNull()
    expect(api.list).toHaveBeenCalledTimes(2)
  })

  it('ignores delayed attachment success and cleanup after file change', async () => {
    const api = fixture()
    const onCase = vi.fn()
    const oldAttach = pending<{ evidence_id: string; case: CaseDetail }>()
    api.list.mockResolvedValue({ results: [ready()], next_cursor: null, has_more: false })
    api.attach.mockReturnValue(oldAttach.promise)
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={onCase} api={api} />)
    await act(async () => { await Promise.resolve() })
    fireEvent.click(screen.getByRole('button', { name: 'Attach to case evidence' }))
    fireEvent.change(screen.getByLabelText('Evidence caption'), { target: { value: 'Label' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm attachment' }))
    select('another.png', 'image/png')
    await act(async () => { oldAttach.resolve({ evidence_id: 'old-evidence', case: detail('case-1', 4) }); await oldAttach.promise })
    expect(onCase).not.toHaveBeenCalled()
    expect(screen.queryByText(/Attached as case evidence/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Upload photo' }).hasAttribute('disabled')).toBe(false)
  })

  it('does not create a preview URL for content returned after unmount', async () => {
    const api = fixture()
    const oldContent = pending<Blob>()
    api.list.mockResolvedValue({ results: [ready()], next_cursor: null, has_more: false })
    api.content.mockReturnValue(oldContent.promise)
    const create = vi.fn(() => 'blob:stale')
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() }))
    const view = render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    await act(async () => { await Promise.resolve() })
    fireEvent.click(screen.getByRole('button', { name: 'Preview sanitized photo' }))
    view.unmount()
    await act(async () => { oldContent.resolve(new Blob(['sanitized'], { type: 'image/jpeg' })); await oldContent.promise })
    expect(create).not.toHaveBeenCalled()
  })

  it('keeps the same key for an explicit uncertain retry, then uses a new key for changed intent', async () => {
    const api = fixture()
    api.list.mockResolvedValue({ results: [ready()], next_cursor: null, has_more: false })
    api.attach.mockRejectedValueOnce(new ApiError(503, 'STORAGE_UNAVAILABLE', 'Try again.'))
      .mockRejectedValueOnce(new ApiError(503, 'STORAGE_UNAVAILABLE', 'Try again.'))
      .mockResolvedValueOnce({ evidence_id: 'evidence-1', case: detail('case-1', 4) })
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    await act(async () => { await Promise.resolve() })
    fireEvent.click(screen.getByRole('button', { name: 'Attach to case evidence' }))
    fireEvent.change(screen.getByLabelText('Evidence caption'), { target: { value: 'Label' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm attachment' })) })
    const firstKey = api.attach.mock.calls[0][3]
    expect(screen.getByRole('button', { name: 'Retry attachment' })).toBeTruthy()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retry attachment' })) })
    expect(api.attach.mock.calls[1][3]).toBe(firstKey)
    fireEvent.change(screen.getByLabelText('Evidence caption'), { target: { value: 'Changed label' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm attachment' })) })
    expect(api.attach.mock.calls[2][3]).not.toBe(firstKey)
  })

  it('releases a sanitized preview URL on close and unmount', async () => {
    const api = fixture()
    api.list.mockResolvedValue({ results: [ready()], next_cursor: null, has_more: false })
    api.content.mockResolvedValue(new Blob(['sanitized'], { type: 'image/jpeg' }))
    const create = vi.fn(() => 'blob:photo-preview')
    const revoke = vi.fn()
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }))
    const view = render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
    await act(async () => { await Promise.resolve() })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Preview sanitized photo' })) })
    expect(screen.getByAltText('Sanitized case photo preview')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Close preview' }))
    expect(revoke).toHaveBeenCalledWith('blob:photo-preview')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Preview sanitized photo' })) })
    view.unmount()
    expect(revoke).toHaveBeenCalledTimes(2)
  })

  it('attaches only a ready photo and sends the current case version; conflicts leave case unchanged', async () => {
    const api = fixture()
    const onCase = vi.fn()
    api.upload.mockResolvedValue({ photo_id: 'photo-1', status: 'pending' })
    api.status.mockResolvedValue(ready())
    api.attach.mockResolvedValue({ evidence_id: 'evidence-1', case: detail('case-1', 4) })
    render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={onCase} api={api} />)
    select()
    await act(async () => { submitUpload() })
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    fireEvent.click(screen.getByRole('button', { name: 'Attach to case evidence' }))
    fireEvent.change(screen.getByLabelText('Evidence caption'), { target: { value: 'Label on unit 4' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm attachment' })) })
    expect(api.attach).toHaveBeenCalledWith('case-1', 'photo-1', expect.objectContaining({ expected_version: 3, caption: 'Label on unit 4' }), expect.any(String))
    expect(onCase).toHaveBeenCalledWith(expect.objectContaining({ version: 4 }))
    expect(screen.getByText(/Attached as case evidence/)).toBeTruthy()
  })

  it('keeps the version conflict visible and does not update the case', async () => {
    const api = fixture()
    const onCase = vi.fn()
    api.upload.mockResolvedValue({ photo_id: 'photo-1', status: 'pending' })
    api.status.mockResolvedValue(ready())
    api.attach.mockRejectedValueOnce(new ApiError(409, 'CASE_VERSION_CONFLICT', 'The case changed.'))
      .mockResolvedValueOnce({ evidence_id: 'evidence-1', case: detail('case-1', 5) })
    api.caseDetail.mockResolvedValue(detail('case-1', 4))
    const view = render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={onCase} api={api} />)
    select()
    await act(async () => { submitUpload() })
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    fireEvent.click(screen.getByRole('button', { name: 'Attach to case evidence' }))
    fireEvent.change(screen.getByLabelText('Evidence caption'), { target: { value: 'Label on unit 4' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm attachment' })) })
    expect(api.caseDetail).toHaveBeenCalledWith('case-1')
    expect(onCase).toHaveBeenCalledWith(expect.objectContaining({ version: 4 }))
    expect(screen.getByRole('button', { name: 'Review refreshed case and photo' })).toBeTruthy()
    expect(api.attach).toHaveBeenCalledTimes(1)
    view.rerender(<PhotoEvidencePanel detail={detail('case-1', 4)} tenantId="tenant-1" onCase={onCase} api={api} />)
    fireEvent.click(screen.getByRole('button', { name: 'Review refreshed case and photo' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm attachment' })) })
    expect(api.attach.mock.calls[1][2].expected_version).toBe(4)
    expect(api.attach.mock.calls[1][3]).not.toBe(api.attach.mock.calls[0][3])
  })
})

it('requires a reason, reuses an uncertain retry key, and refreshes PROCESSING_ACTIVE without resending', async () => {
  const api = fixture()
  const attention: PhotoStatus = { ...processing(), state: 'needs_attention', attention_code: 'processing_job_missing' }
  api.list.mockResolvedValue({ results: [attention], next_cursor: null, has_more: false })
  api.retry.mockRejectedValueOnce(new ApiError(503, 'UNAVAILABLE', 'Unavailable'))
    .mockRejectedValueOnce(new ApiError(409, 'PROCESSING_ACTIVE', 'Already queued'))
  api.status.mockResolvedValue(processing())
  render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
  await act(async () => { await Promise.resolve() })
  fireEvent.click(screen.getByRole('button', { name: 'Retry processing' }))
  expect(screen.getByRole('button', { name: 'Confirm processing retry' }).hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByLabelText('Reason for retry'), { target: { value: 'Worker restored' } })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm processing retry' })) })
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Resend same processing retry' })) })
  expect(api.retry.mock.calls[1][3]).toBe(api.retry.mock.calls[0][3])
  expect(api.status).toHaveBeenCalledWith('case-1', 'photo-1')
  expect(screen.getByText(/Pending processing/)).toBeTruthy()
  expect(api.retry).toHaveBeenCalledTimes(2)
})

it.each(['ready', 'attached', 'failed'] as const)('never offers processing retry for %s', async (state) => {
  const api = fixture()
  api.list.mockResolvedValue({ results: [{ ...ready(), state }], next_cursor: null, has_more: false })
  render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
  await act(async () => { await Promise.resolve() })
  expect(screen.queryByRole('button', { name: 'Retry processing' })).toBeNull()
})

it.each([
  ['PHOTO_QUOTA_EXCEEDED', 413, /photo storage quota is full/],
  ['PHOTO_PENDING_LIMIT', 429, /too many pending photos/],
  ['THROTTLED', 429, /Wait 60 seconds/],
] as const)('shows the workspace upload message for %s without resending', async (code, status, message) => {
  const api = fixture()
  api.upload.mockRejectedValue(new ApiError(status, code, 'Limit reached'))
  render(<PhotoEvidencePanel detail={detail()} tenantId="tenant-1" onCase={vi.fn()} api={api} />)
  select()
  await act(async () => { submitUpload() })
  expect(screen.getByText(message)).toBeTruthy()
  expect(api.upload).toHaveBeenCalledTimes(1)
})
