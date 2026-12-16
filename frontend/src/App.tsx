import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { logout, me, type Account } from '@/api/auth'
import { ApiError, finishConnect } from '@/api/decisions'
import { LanguageSwitcher } from '@/components/LanguageSwitcher'
import { DecisionsList } from '@/components/DecisionsList'
import { LoginScreen } from '@/components/LoginScreen'
import { Button } from '@/components/ui/button'

// Who is using the website: still asking the API, nobody, or this account.
type Session =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'loggedOut' }
  | { state: 'loggedIn'; account: Account }

function App() {
  const { t } = useTranslation()
  const [session, setSession] = useState<Session>({ state: 'loading' })
  const [logoutError, setLogoutError] = useState<string | null>(null)
  // Result of connecting a store (see the effect below): null, 'connected' or an error code.
  const [connectResult, setConnectResult] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    me()
      .then((account) => {
        if (cancelled) return
        setSession(account ? { state: 'loggedIn', account } : { state: 'loggedOut' })
      })
      .catch((e) => {
        if (!cancelled) setSession({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Coming back from Shopify: the API sent us here with ?connect=<id> (or ?connect_error=<code>).
  // Finish it once we know who is logged in, so the store joins this account.
  const loggedIn = session.state === 'loggedIn'
  useEffect(() => {
    if (!loggedIn) return
    const params = new URLSearchParams(window.location.search)
    const pendingId = params.get('connect')
    const error = params.get('connect_error')
    if (!pendingId && !error) return
    // Remove them from the address first, so a reload (or React running this twice in
    // development) never sends the same id again.
    params.delete('connect')
    params.delete('connect_error')
    const rest = params.toString()
    window.history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : ''))
    const result = pendingId ? finishConnect(pendingId) : Promise.reject(new ApiError(error!))
    result
      .then(() => setConnectResult('connected'))
      .catch((e) => setConnectResult(e instanceof ApiError ? e.code : 'unknown'))
  }, [loggedIn])

  async function onLogout() {
    setLogoutError(null)
    try {
      await logout()
      setSession({ state: 'loggedOut' })
    } catch (e) {
      setLogoutError(e instanceof ApiError ? e.code : 'unknown')
    }
  }

  function errorText(code: string): string {
    return t(`login.errors.${code}`, { defaultValue: t('login.errors.unknown') })
  }

  return (
    <main className="flex min-h-screen flex-col items-center gap-8 p-6">
      {/* Logical classes (ms-, text-start...) so the layout mirrors in RTL */}
      <header className="flex w-full max-w-2xl flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">{t('app.name')}</h1>
        <div className="flex flex-wrap items-center gap-2">
          {session.state === 'loggedIn' && (
            <>
              {/* An email address is always written left-to-right */}
              <span dir="ltr" className="text-sm text-muted-foreground">
                {session.account.email}
              </span>
              <Button type="button" size="sm" variant="outline" onClick={onLogout}>
                {t('login.logout')}
              </Button>
            </>
          )}
          <LanguageSwitcher />
        </div>
      </header>
      {logoutError && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(logoutError)}
        </p>
      )}

      {connectResult === 'connected' && <p role="status">{t('connect.connected')}</p>}
      {connectResult && connectResult !== 'connected' && (
        <p role="alert" className="text-sm text-destructive">
          {t(`connect.errors.${connectResult}`, { defaultValue: t('connect.errors.unknown') })}
        </p>
      )}

      {session.state === 'loading' && <p>{t('login.loading')}</p>}
      {session.state === 'error' && <p role="alert">{errorText(session.code)}</p>}
      {session.state === 'loggedOut' && (
        <LoginScreen onLoggedIn={(account) => setSession({ state: 'loggedIn', account })} />
      )}
      {session.state === 'loggedIn' && (
        <section className="flex w-full max-w-2xl flex-col gap-4 text-start">
          <h2 className="text-2xl font-semibold">{t('decisions.title')}</h2>
          {/* A new key after connecting reloads the list, so the new store shows up. */}
          <DecisionsList key={connectResult === 'connected' ? 'after-connect' : 'start'} />
        </section>
      )}
    </main>
  )
}

export default App
