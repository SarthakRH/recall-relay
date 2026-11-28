import { useEffect, useState } from 'react'
import { ApiError, request, resetCsrf } from './api/client'
import type { Me } from './api/types'
import { AppShell } from './components/AppShell'
import { ErrorRecoveryPanel, LoadingState } from './components/Feedback'
import { CaseDetailPage } from './pages/CaseDetailPage'
import { CasesPage } from './pages/CasesPage'
import { ImportPage } from './pages/ImportPage'
import { InvitationAcceptPage } from './pages/InvitationAcceptPage'
import { MembersPage } from './pages/MembersPage'
import { MyTasksPage } from './pages/MyTasksPage'
import { PasswordResetConfirmPage } from './pages/PasswordResetConfirmPage'
import { PasswordResetRequestPage } from './pages/PasswordResetRequestPage'
import { SecurityPage } from './pages/SecurityPage'
import { SignInPage, WorkspacePicker } from './pages/SignIn'
import { matchCase, navigate, usePath } from './lib/router'

type Session = { state: 'loading' } | { state: 'anonymous' } | { state: 'error'; error: unknown } | { state: 'ready'; me: Me }

export default function App() {
  const [session, setSession] = useState<Session>({ state: 'loading' })
  const path = usePath()

  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    request<Me>('GET', '/auth/me').then(
      (me) => active && setSession({ state: 'ready', me }),
      (caught: unknown) => {
        if (!active) return
        if (caught instanceof ApiError && caught.status === 401) setSession({ state: 'anonymous' })
        else setSession({ state: 'error', error: caught })
      },
    )
    return () => {
      active = false
    }
  }, [attempt])

  function retrySession() {
    setSession({ state: 'loading' })
    setAttempt((n) => n + 1)
  }

  async function signOut() {
    try {
      await request('POST', '/auth/logout')
    } finally {
      resetCsrf()
      setSession({ state: 'anonymous' })
      navigate('/', { replace: true })
    }
  }

  if (session.state === 'loading') {
    return (
      <main id="main" className="narrow">
        <LoadingState label="Checking your session…" />
      </main>
    )
  }
  if (session.state === 'error') {
    return (
      <main id="main" className="narrow">
        <h1>Recall Relay</h1>
        <ErrorRecoveryPanel error={session.error} title="The application could not start" onRetry={retrySession} />
      </main>
    )
  }

  if (path === '/invitations/accept') {
    return (
      <InvitationAcceptPage
        me={session.state === 'ready' ? session.me.user : null}
        onSessionRefresh={retrySession}
        onSignOut={signOut}
      />
    )
  }
  if (path === '/forgot-password') {
    return <PasswordResetRequestPage />
  }
  if (path === '/reset-password') {
    return <PasswordResetConfirmPage />
  }

  if (session.state === 'anonymous') {
    return <SignInPage onSignedIn={(me) => setSession({ state: 'ready', me })} />
  }

  const { me } = session
  const setMe = (next: Me) => setSession({ state: 'ready', me: next })
  const workspace = me.memberships.find((m) => m.tenant_id === me.selected_tenant_id)
  if (!workspace) {
    return <WorkspacePicker me={me} onMeChange={setMe} onSignOut={signOut} />
  }

  const canOperate = workspace.roles.includes('operator')
  const caseId = matchCase(path)
  let page
  if (caseId) page = <CaseDetailPage key={`${workspace.tenant_id}:${caseId}`} caseId={caseId} tenantId={workspace.tenant_id} me={me.user.email} />
  else if (path === '/tasks') page = <MyTasksPage key={workspace.tenant_id} />
  else if (path === '/import') page = <ImportPage key={workspace.tenant_id} canOperate={canOperate} />
  else if (path === '/members')
    page = <MembersPage key={workspace.tenant_id} me={me} workspace={workspace} onMeChange={setMe} />
  else if (path === '/security') page = <SecurityPage key={workspace.tenant_id} me={me} onMeChange={setMe} />
  else if (path === '/' || path === '/cases') page = <CasesPage key={workspace.tenant_id} canOperate={canOperate} />
  else
    page = (
      <>
        <h1 tabIndex={-1}>Page not found</h1>
        <p>
          <a href="/cases">Go to cases</a>
        </p>
      </>
    )

  return (
    <AppShell me={me} workspace={workspace} onMeChange={setMe} onSignOut={signOut}>
      {page}
    </AppShell>
  )
}
