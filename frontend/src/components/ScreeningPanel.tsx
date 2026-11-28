import { useState } from 'react'
import { request } from '../api/client'
import type { CaseSummary, Screening } from '../api/types'
import { presentKind } from '../lib/kinds'
import { navigate } from '../lib/router'
import { Link } from './Link'
import { KindBadge } from './Badges'
import { ErrorRecoveryPanel, LoadingState } from './Feedback'

export function ScreeningPanel({ canOperate }: { canOperate: boolean }) {
  const [screening, setScreening] = useState<Screening | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [openingId, setOpeningId] = useState<string | null>(null)
  const [reason, setReason] = useState('Candidate found by screening; investigate.')

  if (!canOperate) {
    return <p className="muted">Screening and opening cases need the operator role in this workspace.</p>
  }

  async function screen() {
    setBusy(true)
    setError(null)
    try {
      setScreening(await request<Screening>('POST', '/screenings'))
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(false)
    }
  }

  async function openCase(candidateId: string) {
    setOpeningId(candidateId)
    setError(null)
    try {
      const result = await request<{ case: CaseSummary; created: boolean }>('POST', '/cases', {
        body: { candidate_id: candidateId, reason },
      })
      navigate(`/cases/${result.case.id}`)
    } catch (caught) {
      setError(caught)
      setOpeningId(null)
    }
  }

  const found = screening?.results.filter((r) => r.candidates.length > 0) ?? []
  const unmatched = screening?.results.filter((r) => r.candidates.length === 0) ?? []

  return (
    <section className="card" aria-labelledby="screening-heading">
      <h2 id="screening-heading" tabIndex={-1}>Check stock against recalls</h2>
      <p className="muted">
        Compare your current stock with the public notices Recall Relay has retrieved. Review any possible matches.
      </p>
      <button type="button" className="button primary" onClick={screen} disabled={busy}>
        {screening ? 'Check stock again' : 'Run stock check'}
      </button>
      <div aria-live="polite">
        {busy ? <LoadingState label="Screening stock…" /> : null}
        {screening && !busy ? (
          <p className="small muted">
            Screened {screening.results.length} items at {new Date(screening.screened_at).toLocaleString()}:{' '}
            {found.length} with candidates.
          </p>
        ) : null}
      </div>
      {error ? <ErrorRecoveryPanel error={error} title="Screening or case opening failed" onRetry={screen} /> : null}

      {screening && screening.results.length === 0 ? (
        <p className="state-title">No current stock to screen. Import stock first.</p>
      ) : null}

      {found.length > 0 ? (
        <>
          <div className="field">
            <label htmlFor="open-reason">Reason recorded when opening a case</label>
            <input id="open-reason" value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
          </div>
          <ul className="result-list">
            {found.flatMap((row) =>
              row.candidates.map((candidate) => (
                <li key={candidate.id} className="result">
                  <div>
                    <p className="result-title">
                      Stock <code>{row.external_id}</code> · CPSC {candidate.recall_number}
                    </p>
                    <KindBadge kind={candidate.kind} />
                    <p className="small">{candidate.reasons.summary}</p>
                    <p className="small muted">{presentKind(candidate.kind).explanation}</p>
                  </div>
                  {candidate.case_id ? (
                    <Link className="button secondary" to={`/cases/${candidate.case_id}`}>
                      View case
                    </Link>
                  ) : (
                    <button
                      type="button"
                      className="button primary"
                      disabled={openingId !== null || !reason.trim()}
                      onClick={() => openCase(candidate.id)}
                      aria-label={`Open case for stock ${row.external_id}`}
                    >
                      {openingId === candidate.id ? 'Opening…' : 'Open case'}
                    </button>
                  )}
                </li>
              )),
            )}
          </ul>
        </>
      ) : null}

      {unmatched.length > 0 ? (
        <details>
          <summary>{unmatched.length} items with no candidate</summary>
          <ul>
            {unmatched.map((row) => (
              <li key={row.item_id} className="small">
                <code>{row.external_id}</code>: {row.no_match_message}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  )
}
