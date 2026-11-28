import { ApiError, parseError, request } from './client'
import type { CaseDetail } from './types'

export type PhotoState = 'processing' | 'needs_attention' | 'failed' | 'ready' | 'attached'
export type PhotoStatus = {
  photo_id: string
  status: 'pending' | 'failed' | 'ready'
  state: PhotoState
  attention_code: string
  failure_code: string
  media_type: 'image/jpeg' | 'image/png'
  original_sha256: string
  derivative_sha256: string | null
  derivative_size: number | null
  created_by: string
  created_at: string
  ready_at: string | null
  evidence_id: string | null
  can_attach: boolean
}
export type PhotoPage = { results: PhotoStatus[]; next_cursor: string | null; has_more: boolean }
export type PhotoUpload = { photo_id: string; status: 'pending' }
export type AttachPhotoBody = {
  expected_version: number
  caption: string
  origin: 'stock_check' | 'supplier_transcript' | 'document' | 'other'
  origin_note: string
  captured_at: null
}
export type PhotoApi = {
  upload(caseId: string, file: File): Promise<PhotoUpload>
  list(caseId: string, cursor?: string): Promise<PhotoPage>
  status(caseId: string, photoId: string): Promise<PhotoStatus>
  attach(caseId: string, photoId: string, body: AttachPhotoBody, key: string): Promise<{ evidence_id: string; case: CaseDetail }>
  caseDetail(caseId: string): Promise<CaseDetail>
  retry(caseId: string, photoId: string, reason: string, key: string): Promise<PhotoStatus>
  content(caseId: string, photoId: string): Promise<Blob>
}

const path = (caseId: string, photoId?: string) => `/cases/${encodeURIComponent(caseId)}/photos${photoId ? `/${encodeURIComponent(photoId)}` : ''}`

export const photoApi: PhotoApi = {
  upload(caseId, file) {
    const form = new FormData()
    form.append('photo', file)
    return request<PhotoUpload>('POST', path(caseId), { form, noAutoRetry: true })
  },
  list(caseId, cursor) {
    const query = new URLSearchParams({ limit: '20' })
    if (cursor) query.set('cursor', cursor)
    return request<PhotoPage>('GET', `${path(caseId)}?${query}`)
  },
  status(caseId, photoId) {
    return request<PhotoStatus>('GET', path(caseId, photoId))
  },
  attach(caseId, photoId, body, key) {
    return request<{ evidence_id: string; case: CaseDetail }>('POST', `${path(caseId, photoId)}/evidence`, {
      body, headers: { 'Idempotency-Key': key }, noAutoRetry: true,
    })
  },
  caseDetail(caseId) {
    return request<CaseDetail>('GET', `/cases/${encodeURIComponent(caseId)}`)
  },
  retry(caseId, photoId, reason, key) {
    return request<PhotoStatus>('POST', `${path(caseId, photoId)}/retry`, {
      body: { reason }, headers: { 'Idempotency-Key': key }, noAutoRetry: true,
    })
  },
  async content(caseId, photoId) {
    const response = await fetch(`/api/v1${path(caseId, photoId)}/content`, {
      method: 'GET', credentials: 'same-origin', headers: { Accept: 'image/jpeg, image/png, application/json' }, cache: 'no-store',
    })
    if (!response.ok) throw await parseError(response)
    const type = response.headers.get('Content-Type')?.split(';')[0]
    if (type !== 'image/jpeg' && type !== 'image/png') throw new ApiError(0, 'INVALID_CONTENT', 'The photo response was not a JPEG or PNG.')
    return response.blob()
  },
}
