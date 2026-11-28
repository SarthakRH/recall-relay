import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { newIdempotencyKey, request } from '../api/client'
import type { CommitAccepted, ImportInspection, ImportPreview } from '../api/types'
import { ErrorRecoveryPanel, LoadingState } from '../components/Feedback'
import { ScreeningPanel } from '../components/ScreeningPanel'
import { usePageHeading } from '../lib/focus'
import {
  clearRecoveredPollError,
  commitPhase,
  commitStatusText,
  isPolling,
  nextPollDelay,
  pollImportOnce,
} from '../lib/importJob'

const FIELD_HELP: Record<string, string> = {
  external_id: 'Your stock ID (required)',
  product_name: 'Product name (required)',
  quantity: 'Whole-number quantity (required)',
  location: 'Where the stock is (required)',
  alternate_model: 'Second model record, e.g. supplier invoice',
}

export function ImportPage({ canOperate }: { canOperate: boolean }) {
  const heading = usePageHeading()
  const [file, setFile] = useState<File | null>(null)
  const [inspection, setInspection] = useState<ImportInspection | null>(null)
  const [mapping, setMapping] = useState<Record<string, string>>({})
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [excludeInvalid, setExcludeInvalid] = useState(false)
  const [commitKey, setCommitKey] = useState<{ key: string; exclude: boolean } | null>(null)
  const [polls, setPolls] = useState(0)
  const pollGeneration = useRef(0)
  const selectedFile = useRef<File | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<
    { error: unknown; title: string; retry?: () => void; source?: 'poll' } | null
  >(null)

  const phase = commitPhase(preview)
  const previewId = preview?.id
  useEffect(() => {
    if (!previewId || !isPolling(phase)) return
    const generation = pollGeneration.current
    let active = true
    const timer = setTimeout(() => {
      void pollImportOnce(
        () => request<ImportPreview>('GET', `/inventory/imports/${previewId}`),
        () => active && pollGeneration.current === generation,
        (next) => {
          setPreview(next)
          setPolls((n) => n + 1)
          setError(clearRecoveredPollError)
        },
        (caught) => {
          // Retry starts another GET; the commit POST is never resent by polling.
          setError({
            error: caught,
            title: 'Commit status could not be read',
            retry: () => setPolls((n) => n + 1),
            source: 'poll',
          })
        },
      )
    }, nextPollDelay(polls))
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [previewId, phase, polls])

  if (!canOperate) {
    return (
      <>
        <h1 ref={heading} tabIndex={-1}>
          Import stock
        </h1>
        <p>Importing stock needs the operator role in this workspace. You can still review cases.</p>
      </>
    )
  }

  function reset() {
    pollGeneration.current += 1
    setInspection(null)
    setPreview(null)
    setPolls(0)
    setCommitKey(null)
    setExcludeInvalid(false)
    setBusy(null)
    setError(null)
  }

  async function inspect(chosen: File) {
    const generation = pollGeneration.current
    const isCurrent = () => pollGeneration.current === generation && selectedFile.current === chosen
    setBusy('Reading the header…')
    setError(null)
    try {
      const form = new FormData()
      form.append('file', chosen)
      const data = await request<ImportInspection>('POST', '/inventory/imports/inspect', { form })
      if (isCurrent()) {
        setInspection(data)
        setMapping(data.suggested_mapping)
      }
    } catch (caught) {
      if (isCurrent()) {
        setError({ error: caught, title: 'Could not read the file', retry: () => inspect(chosen) })
      }
    } finally {
      if (isCurrent()) setBusy(null)
    }
  }

  function chooseFile(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0] ?? null
    reset()
    selectedFile.current = chosen
    setFile(chosen)
    if (chosen) void inspect(chosen)
  }

  async function stage(event?: FormEvent) {
    event?.preventDefault()
    if (!file) return
    pollGeneration.current += 1
    const generation = pollGeneration.current
    const chosen = file
    const isCurrent = () => pollGeneration.current === generation && selectedFile.current === chosen
    setPreview(null)
    setBusy('Validating every row…')
    setError(null)
    try {
      const form = new FormData()
      form.append('file', chosen)
      form.append('mapping', JSON.stringify(mapping))
      const staged = await request<ImportPreview>('POST', '/inventory/imports', { form })
      if (isCurrent()) {
        setPreview(staged)
        setPolls(0)
        setCommitKey(null)
      }
    } catch (caught) {
      if (isCurrent()) setError({ error: caught, title: 'Preview failed', retry: () => stage() })
    } finally {
      if (isCurrent()) setBusy(null)
    }
  }

  async function commit() {
    if (!preview) return
    const generation = pollGeneration.current
    const chosen = file
    const importId = preview.id
    const isCurrent = () => pollGeneration.current === generation && selectedFile.current === chosen
    // Reuse the key for an identical retry, so a timed-out commit is replayed rather than repeated.
    const key = commitKey && commitKey.exclude === excludeInvalid ? commitKey.key : newIdempotencyKey()
    setCommitKey({ key, exclude: excludeInvalid })
    setBusy('Committing…')
    setError(null)
    try {
      const accepted = await request<CommitAccepted>('POST', `/inventory/imports/${importId}/commit`, {
        headers: { 'Idempotency-Key': key },
        body: {
          expected_file_sha256: preview.file_sha256,
          expected_mapping_sha256: preview.mapping_sha256,
          exclude_invalid_rows: excludeInvalid,
        },
      })
      // 202: the job is queued; the effect below polls the import until it finishes.
      if (isCurrent() && accepted.import.id === importId) {
        setPolls(0)
        setPreview(accepted.import)
      }
    } catch (caught) {
      if (isCurrent()) setError({ error: caught, title: 'Commit was not confirmed', retry: commit })
    } finally {
      if (isCurrent()) setBusy(null)
    }
  }

  const missingRequired = inspection?.required_fields.filter((f) => !mapping[f]) ?? []
  const errorRows = preview?.rows.filter((r) => r.errors.length > 0) ?? []

  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        Import stock
      </h1>
      <p className="muted">
        Upload a UTF-8 CSV. Every value stays text; leading zeros are kept. Nothing changes until you commit.
      </p>

      <section className="card" aria-labelledby="step-file">
        <h2 id="step-file">1. Choose a file</h2>
        <div className="field">
          <label htmlFor="csv-file">CSV file (up to 5 MiB, 5,000 rows)</label>
          <input id="csv-file" type="file" accept=".csv,text/csv" onChange={chooseFile} />
          <p className="small muted">Switching files does not cancel a commit already accepted by the server.</p>
        </div>
        {inspection?.file_errors.length ? (
          <div className="error-panel" role="alert">
            <p className="error-title">This file cannot be imported</p>
            <ul>
              {inspection.file_errors.map((message) => (
                <li key={message}>{message}</li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      {inspection && inspection.header.length > 0 ? (
        <section className="card" aria-labelledby="step-map">
          <h2 id="step-map">2. Confirm the column mapping</h2>
          <p className="small muted">Suggestions come from column names. Check each one.</p>
          <form onSubmit={stage}>
            <div className="mapping-grid">
              {inspection.target_fields.map((target) => {
                const required = inspection.required_fields.includes(target)
                return (
                  <div className="field" key={target}>
                    <label htmlFor={`map-${target}`}>
                      {target}
                      {required ? <span className="required"> (required)</span> : null}
                    </label>
                    <select
                      id={`map-${target}`}
                      value={mapping[target] ?? ''}
                      aria-describedby={FIELD_HELP[target] ? `help-${target}` : undefined}
                      onChange={(event) => {
                        const next = { ...mapping }
                        if (event.target.value) next[target] = event.target.value
                        else delete next[target]
                        setMapping(next)
                      }}
                    >
                      <option value="">Not mapped</option>
                      {inspection.header.map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </select>
                    {FIELD_HELP[target] ? (
                      <span id={`help-${target}`} className="small muted">
                        {FIELD_HELP[target]}
                      </span>
                    ) : null}
                  </div>
                )
              })}
            </div>
            {missingRequired.length ? (
              <p className="small" role="status">
                Map the required fields to continue: {missingRequired.join(', ')}.
              </p>
            ) : null}
            <button type="submit" className="button primary" disabled={missingRequired.length > 0 || busy !== null}>
              Preview rows
            </button>
          </form>
        </section>
      ) : null}

      <div aria-live="polite">{busy ? <LoadingState label={busy} /> : null}</div>
      {error ? <ErrorRecoveryPanel error={error.error} title={error.title} onRetry={error.retry} /> : null}

      {preview ? (
        <section className="card" aria-labelledby="step-preview">
          <h2 id="step-preview">3. Review the preview</h2>
          <p>
            <strong>{preview.file_name}</strong>: {preview.row_count} rows, {preview.valid_row_count} valid,{' '}
            <strong>{preview.error_row_count} with errors</strong>. Status: {preview.status}.
          </p>
          {preview.file_errors.length ? (
            <div className="error-panel" role="alert">
              <p className="error-title">The file was rejected</p>
              <ul>
                {preview.file_errors.map((message) => (
                  <li key={message}>{message}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {errorRows.length ? (
            <div className="error-panel" role="alert" aria-labelledby="row-error-summary">
              <p className="error-title" id="row-error-summary">
                {errorRows.length} row{errorRows.length === 1 ? '' : 's'} cannot be imported
              </p>
              <ul>
                {errorRows.map((row) => (
                  <li key={row.row_number}>
                    <a href={`#row-${row.row_number}`}>Row {row.row_number}</a>: {row.errors.join(' ')}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <div className="table-wrap" tabIndex={0} aria-label="Preview rows (scrollable)">
            <table>
              <caption className="visually-hidden">Preview of every row in the file</caption>
              <thead>
                <tr>
                  <th scope="col">Row</th>
                  <th scope="col">Result</th>
                  <th scope="col">Stock ID</th>
                  <th scope="col">Product</th>
                  <th scope="col">Brand</th>
                  <th scope="col">Model</th>
                  <th scope="col">Alt. model</th>
                  <th scope="col">Lot</th>
                  <th scope="col">Qty</th>
                  <th scope="col">Origin</th>
                </tr>
              </thead>
              <tbody>
                {preview.rows.map((row) => (
                  <tr key={row.row_number} id={`row-${row.row_number}`} className={row.errors.length ? 'row-error' : ''}>
                    <td>{row.row_number}</td>
                    <td>
                      {row.errors.length ? (
                        <span className="badge tone-conflict">✕ Error</span>
                      ) : (
                        <span className="badge tone-status">✓ Valid</span>
                      )}
                      {row.warnings.map((w) => (
                        <span key={w} className="small muted block">
                          Note: {w}
                        </span>
                      ))}
                    </td>
                    <td>
                      <code>{row.values.external_id ?? '—'}</code>
                    </td>
                    <td>{row.values.product_name ?? '—'}</td>
                    <td>{row.values.brand ?? <span className="muted">missing</span>}</td>
                    <td>{row.values.model ?? <span className="muted">missing</span>}</td>
                    <td>{row.values.alternate_model ?? <span className="muted">—</span>}</td>
                    <td>{row.values.lot_code ?? <span className="muted">—</span>}</td>
                    <td>{row.values.quantity ?? '—'}</td>
                    <td className="small">{row.data_origin ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {preview.status === 'previewed' ? (
            <div className="commit-box">
              <h3>4. Commit</h3>
              {errorRows.length ? (
                <div className="field checkbox">
                  <input
                    id="exclude-invalid"
                    type="checkbox"
                    checked={excludeInvalid}
                    onChange={(event) => setExcludeInvalid(event.target.checked)}
                  />
                  <label htmlFor="exclude-invalid">
                    Exclude the {errorRows.length} invalid row{errorRows.length === 1 ? '' : 's'} listed above. They will
                    not be imported, and the exclusion is recorded.
                  </label>
                </div>
              ) : null}
              <button
                type="button"
                className="button primary"
                onClick={commit}
                disabled={busy !== null || phase !== 'idle' || (errorRows.length > 0 && !excludeInvalid)}
              >
                Commit {preview.valid_row_count} valid rows
              </button>
            </div>
          ) : null}
        </section>
      ) : null}

      {phase !== 'idle' && preview ? (
        <section className="card" aria-labelledby="commit-result" role="status" aria-live="polite">
          <h2 id="commit-result">{phase === 'committed' ? 'Import committed' : 'Import commit'}</h2>
          <p>{commitStatusText(preview)}</p>
          {isPolling(phase) ? <LoadingState label="Checking the commit job…" /> : null}
          {phase === 'committed' && preview.commit_summary ? (
            <p>
              {preview.commit_summary.items_created} new items, {preview.commit_summary.revisions_created} new
              revisions, {preview.commit_summary.unchanged} unchanged, {preview.commit_summary.excluded_rows.length}{' '}
              excluded.
            </p>
          ) : null}
          {phase === 'committed' && preview.screening_job ? (
            <p className="small muted">Background screening job: {preview.screening_job.status}.</p>
          ) : null}
        </section>
      ) : null}

      {phase === 'committed' ? <ScreeningPanel canOperate={canOperate} /> : null}
    </>
  )
}
