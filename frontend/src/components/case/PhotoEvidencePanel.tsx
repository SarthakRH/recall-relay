import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { ApiError, newIdempotencyKey } from '../../api/client'
import { photoApi, type AttachPhotoBody, type PhotoApi, type PhotoStatus } from '../../api/photos'
import type { CaseDetail } from '../../api/types'
import { ErrorRecoveryPanel } from '../Feedback'

const MAX_BYTES = 5 * 1024 * 1024
const POLL_MS = 5000
type Photo = PhotoStatus | { photo_id: string; status: 'pending'; state: 'processing'; evidence_id: null; can_attach: false }
const ORIGINS = [
  ['stock_check', 'Checked the physical stock'],
  ['supplier_transcript', 'Transcribed from supplier correspondence'],
  ['document', 'Copied from a document'],
  ['other', 'Other (explain in the note)'],
] as const

export function PhotoEvidencePanel(props: {
  detail: CaseDetail; tenantId: string; onCase: (detail: CaseDetail) => void; api?: PhotoApi
}) {
  return <PhotoEvidenceWorkspace key={`${props.tenantId}:${props.detail.id}`} {...props} api={props.api ?? photoApi} />
}

function PhotoEvidenceWorkspace({ detail, onCase, api }: {
  detail: CaseDetail; tenantId: string; onCase: (detail: CaseDetail) => void; api: PhotoApi
}) {
  const [file, setFile] = useState<File | null>(null)
  const [photo, setPhoto] = useState<Photo | null>(null)
  const [photos, setPhotos] = useState<PhotoStatus[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [listError, setListError] = useState<unknown>(null)
  const [listTick, setListTick] = useState(0)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [caption, setCaption] = useState('')
  const [origin, setOrigin] = useState<AttachPhotoBody['origin']>('stock_check')
  const [originNote, setOriginNote] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [attaching, setAttaching] = useState(false)
  const [downloading, setDownloading] = useState(false)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const [previewId, setPreviewId] = useState<string | null>(null)
  const [uncertain, setUncertain] = useState(false)
  const [reviewRequired, setReviewRequired] = useState(false)
  const [conflictReloaded, setConflictReloaded] = useState(false)
  const [pollStopped, setPollStopped] = useState(false)
  const [pollCount, setPollCount] = useState(0)
  const [attachBusyVersion, setAttachBusyVersion] = useState<number | null>(null)
  const [retryId, setRetryId] = useState<string | null>(null)
  const [retryReason, setRetryReason] = useState('')
  const [retryBusy, setRetryBusy] = useState(false)
  const [retryUncertain, setRetryUncertain] = useState(false)
  const [uploadUntil, setUploadUntil] = useState<number | null>(null)
  const generation = useRef(0)
  const currentFile = useRef<File | null>(null)
  const caseVersion = useRef(detail.version)
  const mounted = useRef(false)
  const previewObjectUrl = useRef<string | null>(null)
  const attachmentIntent = useRef<{ signature: string; key: string } | null>(null)
  const retryIntent = useRef<{ signature: string; key: string } | null>(null)

  useEffect(() => {
    caseVersion.current = detail.version
  }, [detail.version])

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      generation.current += 1
      if (previewObjectUrl.current) URL.revokeObjectURL(previewObjectUrl.current)
      previewObjectUrl.current = null
    }
  }, [])
  const isCurrent = (token: number, selected: File | null) =>
    mounted.current && generation.current === token && currentFile.current === selected

  useEffect(() => {
    if (uploadUntil === null) return
    const token = generation.current
    const selected = currentFile.current
    const timer = window.setTimeout(() => {
      if (isCurrent(token, selected)) setUploadUntil(null)
    }, Math.max(0, uploadUntil - Date.now()))
    return () => window.clearTimeout(timer)
  }, [uploadUntil, file])

  function clearPreview() {
    if (previewObjectUrl.current) URL.revokeObjectURL(previewObjectUrl.current)
    previewObjectUrl.current = null
    setPreviewUrl(null)
    setPreviewId(null)
  }

  useEffect(() => {
    let active = true
    const token = generation.current
    const selected = currentFile.current
    api.list(detail.id).then(
      (page) => {
        if (!active || !isCurrent(token, selected)) return
        setPhotos(page.results)
        setCursor(page.next_cursor)
        setHasMore(page.has_more)
        setListError(null)
        setLoading(false)
      },
      (caught: unknown) => {
        if (!active || !isCurrent(token, selected)) return
        setListError(caught)
        setLoading(false)
      },
    )
    return () => { active = false }
  }, [api, detail.id, listTick])

  async function loadMore() {
    if (!cursor || !hasMore || loadingMore) return
    const token = generation.current
    const selected = currentFile.current
    setLoadingMore(true)
    setListError(null)
    try {
      const page = await api.list(detail.id, cursor)
      if (!isCurrent(token, selected)) return
      setPhotos((previous) => {
        const ids = new Set(previous.map((item) => item.photo_id))
        return [...previous, ...page.results.filter((item) => !ids.has(item.photo_id))]
      })
      setCursor(page.next_cursor)
      setHasMore(page.has_more)
    } catch (caught) {
      if (isCurrent(token, selected)) setListError(caught)
    } finally {
      if (isCurrent(token, selected)) setLoadingMore(false)
    }
  }

  function select(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] ?? null
    generation.current += 1
    currentFile.current = selected
    attachmentIntent.current = null
    retryIntent.current = null
    setRetryId(null)
    setRetryBusy(false)
    setRetryUncertain(false)
    clearPreview()
    setFile(selected)
    setPhoto(null)
    setSelectedId(null)
    setError(null)
    setListError(null)
    setLoading(true)
    setBusy(false)
    setAttaching(false)
    setDownloading(false)
    setUncertain(false)
    setReviewRequired(false)
    setConflictReloaded(false)
    setPollStopped(false)
    setPollCount(0)
    setListTick((count) => count + 1)
    if (selected && !['image/jpeg', 'image/png'].includes(selected.type)) {
      setError(new ApiError(0, 'INVALID_FILE', 'Select a JPEG or PNG photo.'))
    } else if (selected && selected.size > MAX_BYTES) {
      setError(new ApiError(0, 'FILE_TOO_LARGE', 'The photo must be 5 MiB or smaller.'))
    }
  }

  async function upload(event: FormEvent) {
    event.preventDefault()
    if (!file || busy || uploadUntil !== null || !['image/jpeg', 'image/png'].includes(file.type) || file.size > MAX_BYTES) return
    const token = generation.current
    setBusy(true)
    setError(null)
    try {
      const result = await api.upload(detail.id, file)
      if (isCurrent(token, file)) {
        // Upload confirms quarantine only. Never infer readiness or case evidence.
        setPhoto({ photo_id: result.photo_id, status: 'pending', state: 'processing', evidence_id: null, can_attach: false })
        setLoading(true)
        setListTick((count) => count + 1)
      }
    } catch (caught) {
      if (isCurrent(token, file)) {
        setError(caught)
        if (caught instanceof ApiError && caught.code === 'THROTTLED') {
          setUploadUntil(Date.now() + (caught.retryAfterSeconds ?? 60) * 1000)
        }
      }
    } finally {
      if (isCurrent(token, file)) setBusy(false)
    }
  }

  const visible: Photo[] = photo && !photos.some((item) => item.photo_id === photo.photo_id) ? [photo, ...photos] : photos
  const processingIds = visible.filter((item) => item.state === 'processing').slice(0, 20).map((item) => item.photo_id).join('|')
  useEffect(() => {
    if (!processingIds || pollStopped) return
    let active = true
    const token = generation.current
    const selected = currentFile.current
    const timer = window.setTimeout(async () => {
      const outcomes = await Promise.allSettled(processingIds.split('|').map((id) => api.status(detail.id, id)))
      if (!active || !isCurrent(token, selected)) return
      const updates = outcomes.flatMap((outcome) => outcome.status === 'fulfilled' ? [outcome.value] : [])
      if (updates.length) {
        setPhotos((previous) => previous.map((item) => updates.find((update) => update.photo_id === item.photo_id) ?? item))
        setPhoto((previous) => updates.find((update) => update.photo_id === previous?.photo_id) ?? previous)
      }
      const failure = outcomes.find((outcome) => outcome.status === 'rejected')
      if (failure?.status === 'rejected') { setListError(failure.reason); setPollStopped(true) }
      else setPollCount((count) => count + 1)
    }, POLL_MS)
    return () => { active = false; window.clearTimeout(timer) }
  }, [api, detail.id, processingIds, pollStopped, pollCount, listTick])

  async function content(item: Photo, preview: boolean) {
    if (downloading || item.state !== 'ready' && item.state !== 'attached') return
    const token = generation.current
    const selected = currentFile.current
    setDownloading(true)
    setError(null)
    try {
      const blob = await api.content(detail.id, item.photo_id)
      if (!isCurrent(token, selected)) return
      const url = URL.createObjectURL(blob)
      if (preview) {
        clearPreview()
        previewObjectUrl.current = url
        setPreviewUrl(url)
        setPreviewId(item.photo_id)
      } else {
        try {
          const link = document.createElement('a')
          link.href = url
          link.download = `evidence-photo.${blob.type === 'image/png' ? 'png' : 'jpg'}`
          document.body.append(link)
          link.click()
          link.remove()
        } finally { URL.revokeObjectURL(url) }
      }
    }
    catch (caught) { if (isCurrent(token, selected)) setError(caught) }
    finally { if (isCurrent(token, selected)) setDownloading(false) }
  }

  const selectedPhoto = visible.find((item) => item.photo_id === selectedId)
  function updatePhoto(result: PhotoStatus) {
    setPhotos((previous) => previous.map((item) => item.photo_id === result.photo_id ? result : item))
    setPhoto((previous) => previous?.photo_id === result.photo_id ? result : previous)
    setPollStopped(false)
  }

  async function retryProcessing(event: FormEvent) {
    event.preventDefault()
    const item = visible.find((entry) => entry.photo_id === retryId)
    if (!item || item.state !== 'needs_attention' || !detail.my_roles?.includes('operator') ||
      !retryReason.trim() || retryReason.trim().length > 500 || retryBusy) return
    const token = generation.current
    const selected = currentFile.current
    const reason = retryReason.trim()
    const signature = `${detail.id}:${item.photo_id}:${reason}`
    const key = retryIntent.current?.signature === signature ? retryIntent.current.key : newIdempotencyKey()
    retryIntent.current = { signature, key }
    setRetryBusy(true)
    setRetryUncertain(false)
    setError(null)
    try {
      const result = await api.retry(detail.id, item.photo_id, reason, key)
      if (!isCurrent(token, selected)) return
      retryIntent.current = null
      setRetryId(null)
      updatePhoto(result)
    } catch (caught) {
      if (!isCurrent(token, selected)) return
      if (caught instanceof ApiError && caught.code === 'PROCESSING_ACTIVE') {
        retryIntent.current = null
        try {
          const result = await api.status(detail.id, item.photo_id)
          if (!isCurrent(token, selected)) return
          updatePhoto(result)
          setRetryId(null)
        } catch (statusError) { if (isCurrent(token, selected)) setError(statusError) }
      } else {
        setError(caught)
        if (caught instanceof ApiError && (caught.isNetwork || caught.status >= 500)) setRetryUncertain(true)
        else retryIntent.current = null
      }
    } finally { if (isCurrent(token, selected)) setRetryBusy(false) }
  }
  function chooseAttachment(id: string) {
    attachmentIntent.current = null
    setSelectedId(id)
    setCaption('')
    setOrigin('stock_check')
    setOriginNote('')
    setUncertain(false)
    setReviewRequired(false)
    setConflictReloaded(false)
    setError(null)
  }

  async function reloadConflict(photoId: string, token: number, selected: File | null) {
    try {
      const freshCase = await api.caseDetail(detail.id)
      if (!isCurrent(token, selected)) return
      onCase(freshCase)
      const freshPhoto = await api.status(detail.id, photoId)
      if (!isCurrent(token, selected)) return
      setPhotos((previous) => previous.map((item) => item.photo_id === freshPhoto.photo_id ? freshPhoto : item))
      setPhoto((previous) => previous?.photo_id === freshPhoto.photo_id ? freshPhoto : previous)
      setConflictReloaded(true)
      setListError(null)
      setListTick((count) => count + 1)
    } catch (caught) {
      if (isCurrent(token, selected)) setListError(caught)
    }
  }

  async function attach(event: FormEvent) {
    event.preventDefault()
    const isAttaching = attaching && attachBusyVersion === detail.version
    if (!selectedPhoto || selectedPhoto.state !== 'ready' || !selectedPhoto.can_attach ||
      !caption.trim() || caption.trim().length > 1000 || origin === 'other' && !originNote.trim() || isAttaching || reviewRequired) return
    const token = generation.current
    const selected = currentFile.current
    const version = detail.version
    const body: AttachPhotoBody = {
      expected_version: version, caption: caption.trim(), origin, origin_note: originNote.trim(), captured_at: null,
    }
    const signature = `${detail.id}:${selectedPhoto.photo_id}:${JSON.stringify(body)}`
    const key = attachmentIntent.current?.signature === signature ? attachmentIntent.current.key : newIdempotencyKey()
    attachmentIntent.current = { signature, key }
    setAttaching(true)
    setAttachBusyVersion(version)
    setError(null)
    setUncertain(false)
    try {
      const result = await api.attach(detail.id, selectedPhoto.photo_id, body, key)
      if (!isCurrent(token, selected) || caseVersion.current !== version) return
      attachmentIntent.current = null
      setPhotos((previous) => previous.map((item) => item.photo_id === selectedPhoto.photo_id
        ? { ...item, state: 'attached', evidence_id: result.evidence_id, can_attach: false } : item))
      setPhoto((previous) => previous?.photo_id === selectedPhoto.photo_id
        ? { ...selectedPhoto, state: 'attached', evidence_id: result.evidence_id, can_attach: false } : previous)
      setSelectedId(null)
      onCase(result.case)
      setListTick((count) => count + 1)
    } catch (caught) {
      if (!isCurrent(token, selected) || caseVersion.current !== version) return
      setError(caught)
      if (caught instanceof ApiError && caught.status === 409) {
        attachmentIntent.current = null
        setReviewRequired(true)
        setConflictReloaded(false)
        await reloadConflict(selectedPhoto.photo_id, token, selected)
      } else if (caught instanceof ApiError && (caught.isNetwork || caught.status >= 500)) setUncertain(true)
      else attachmentIntent.current = null
    } finally {
      if (isCurrent(token, selected) && caseVersion.current === version) setAttaching(false)
    }
  }

  const canUpload = detail.available_actions.includes('add_evidence')
  const uploadMessage = error instanceof ApiError ? {
    PHOTO_QUOTA_EXCEEDED: 'The workspace photo storage quota is full. An operator must release eligible stored objects before more photos can be uploaded.',
    PHOTO_PENDING_LIMIT: 'The workspace has too many pending photos. Wait for processing to finish, then upload again.',
    THROTTLED: `The workspace upload rate limit was reached. Wait ${error.retryAfterSeconds ?? 60} seconds before explicitly uploading again.`,
  }[error.code] : undefined
  return <section className="card" aria-labelledby="photo-evidence-heading">
    <h3 id="photo-evidence-heading">Photo evidence</h3>
    <p className="small muted">JPEG or PNG, up to 5 MiB. Uploads stay pending until processing finishes. Photos do not establish whether a product is safe or recalled.</p>
    {canUpload ? <form className="subform" onSubmit={upload}>
      <div className="field"><label htmlFor="photo-file">Choose photo</label>
        <input id="photo-file" type="file" accept="image/jpeg,image/png,.jpg,.jpeg,.png" onChange={select} /></div>
      <button className="button secondary" type="submit" disabled={!file || !['image/jpeg', 'image/png'].includes(file.type) || file.size > MAX_BYTES || busy || uploadUntil !== null}>{busy ? 'Uploading…' : uploadUntil !== null ? 'Wait before uploading' : 'Upload photo'}</button>
    </form> : <p className="small muted">Photo upload requires case evidence permission.</p>}
    <h4>Case photos</h4>
    <button className="button secondary" type="button" onClick={() => { setLoading(true); setListTick((count) => count + 1) }}>Refresh photos</button>
    {loading ? <p role="status">Loading photos…</p> : null}
    {!loading && !listError && visible.length === 0 ? <p className="small muted">No photos for this case yet.</p> : null}
    {visible.length ? <ul className="evidence-list" aria-live="polite">{visible.map((item) => <li key={item.photo_id}>
      <p><strong>{item.state === 'processing' ? 'Pending processing' : item.state === 'needs_attention' ? 'Needs attention; processing stopped' : item.state === 'failed' ? 'Processing failed; upload a new photo' : item.state === 'attached' ? 'Attached as case evidence' : 'Ready to review'}</strong> <code>{item.photo_id.slice(0, 8)}</code></p>
      {'created_at' in item ? <p className="small muted">Uploaded {new Date(item.created_at).toLocaleString()} by {item.created_by}.</p> : null}
      {item.state === 'needs_attention' ? <p className="small">Processing has stopped. An operator must investigate. {'attention_code' in item ? item.attention_code.replaceAll('_', ' ') : ''}</p> : null}
      {item.state === 'needs_attention' && detail.my_roles?.includes('operator') ? <>
        <button className="button secondary" type="button" disabled={retryBusy} onClick={() => {
          setRetryId(item.photo_id); setRetryReason(''); retryIntent.current = null; setRetryUncertain(false); setError(null)
        }}>Retry processing</button>
        {retryId === item.photo_id ? <form className="subform" onSubmit={retryProcessing}>
          <div className="field"><label htmlFor="photo-retry-reason">Reason for retry</label>
            <input id="photo-retry-reason" maxLength={500} value={retryReason} onChange={(event) => { setRetryReason(event.target.value); setRetryUncertain(false) }} /></div>
          <p className="small muted">This grants one additional processing attempt and preserves the attempt history.</p>
          <button className="button primary" type="submit" disabled={retryBusy || !retryReason.trim()}>{retryBusy ? 'Requesting retry…' : retryUncertain ? 'Resend same processing retry' : 'Confirm processing retry'}</button>
        </form> : null}
      </> : null}
      {item.state === 'failed' ? <p className="small">The image was rejected. {'failure_code' in item ? item.failure_code.replaceAll('_', ' ') : ''}</p> : null}
      {(item.state === 'ready' || item.state === 'attached') ? <div>
        <button className="button secondary" type="button" disabled={downloading} onClick={() => content(item, true)}>Preview sanitized photo</button>{' '}
        <button className="button secondary" type="button" disabled={downloading} onClick={() => content(item, false)}>Download sanitized photo</button>
      </div> : null}
      {previewUrl && previewId === item.photo_id ? <div><img src={previewUrl} alt="Sanitized case photo preview" style={{ maxWidth: '100%', maxHeight: 320 }} />
        <button className="button secondary" type="button" onClick={clearPreview}>Close preview</button></div> : null}
      {item.state === 'ready' && item.can_attach && canUpload ? <button className="button secondary" type="button" disabled={attaching && attachBusyVersion === detail.version} onClick={() => chooseAttachment(item.photo_id)}>Attach to case evidence</button> : null}
      {selectedId === item.photo_id && item.state === 'ready' && item.can_attach ? <form className="subform" onSubmit={attach}>
        <div className="field"><label htmlFor="photo-caption">Evidence caption</label><input id="photo-caption" maxLength={1000} value={caption} onChange={(event) => { setCaption(event.target.value); setUncertain(false) }} /></div>
        <div className="field"><label htmlFor="photo-origin">Where it came from</label><select id="photo-origin" value={origin} onChange={(event) => { setOrigin(event.target.value as AttachPhotoBody['origin']); setUncertain(false) }}>
          {ORIGINS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></div>
        <div className="field"><label htmlFor="photo-origin-note">Origin note {origin === 'other' ? '(required)' : '(optional)'}</label><input id="photo-origin-note" maxLength={500} value={originNote} onChange={(event) => { setOriginNote(event.target.value); setUncertain(false) }} /></div>
        <p className="small muted">Attachment adds immutable case evidence, changes the case version and invalidates pending proposals. It does not establish product safety.</p>
        {reviewRequired ? <button className="button secondary" type="button" onClick={() => {
          if (conflictReloaded) { setReviewRequired(false); setError(null) }
          else reloadConflict(item.photo_id, generation.current, currentFile.current)
        }}>{conflictReloaded ? 'Review refreshed case and photo' : 'Reload case and photo'}</button> :
          <button className="button primary" type="submit" disabled={!caption.trim() || attaching && attachBusyVersion === detail.version || origin === 'other' && !originNote.trim()}>{attaching && attachBusyVersion === detail.version ? 'Attaching…' : uncertain ? 'Retry attachment' : 'Confirm attachment'}</button>}
      </form> : null}
    </li>)}</ul> : null}
    {hasMore ? <button className="button secondary" type="button" disabled={loadingMore} onClick={loadMore}>{loadingMore ? 'Loading…' : 'Load more photos'}</button> : null}
    {listError ? <ErrorRecoveryPanel error={listError} title="Photo list or status could not be loaded" onRetry={() => { setPollStopped(false); setLoading(true); setListTick((count) => count + 1) }} /> : null}
    {uploadMessage ? <div className="error-panel" role="alert"><p>{uploadMessage}</p></div> : error ? <ErrorRecoveryPanel error={error} title="Photo action was not completed" /> : null}
  </section>
}
