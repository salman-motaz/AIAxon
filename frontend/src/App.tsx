import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { logout, me, type Account } from '@/api/auth'
import { ApiError, finishConnect } from '@/api/decisions'
import { acceptInvite, previewInvite } from '@/api/members'
import { LanguageSwitcher } from '@/components/LanguageSwitcher'
import { DecisionsList } from '@/components/DecisionsList'
import { DemoStoreBanner } from '@/components/DemoStoreBanner'
import { LoginScreen } from '@/components/LoginScreen'
import { MembersPanel } from '@/components/MembersPanel'
import { ActionsScreen } from '@/components/ActionsScreen'
import { CostsScreen } from '@/components/CostsScreen'
import { EvidenceScreen } from '@/components/EvidenceScreen'
import { InvoicesScreen } from '@/components/InvoicesScreen'
import { ProfitScreen } from '@/components/ProfitScreen'
import { PromoteScreen } from '@/components/PromoteScreen'
import { SeasonsScreen } from '@/components/SeasonsScreen'
import { SettingsScreen } from '@/components/SettingsScreen'
import { StatsScreen } from '@/components/StatsScreen'
import { Button } from '@/components/ui/button'

// Who is using the website: still asking the API, nobody, or this account.
type Session =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'loggedOut' }
  | { state: 'loggedIn'; account: Account }

// Opening an invite link never joins silently: first "Join store X?", then Join or Not now.
type InviteStep =
  | { step: 'asking' | 'joining' | 'joined'; name: string }
  | { step: 'error'; code: string }
  | { step: 'dismissed' }

// The screens of a logged-in user, in tab order. Statistics comes first: it is what the
// owner looks at most (intent §8), then the decisions. Profit comes before Costs, which it
// needs. The order is the one in docs/prototype/plans/00-architecture.md.
const TABS = ['stats', 'decisions', 'profit', 'costs', 'seasons', 'promote', 'invoices', 'actions', 'evidence', 'settings', 'team'] as const
type Tab = (typeof TABS)[number]

// The alert emails link to ?tab=decisions (S-3.5). Anything else opens the first tab.
function tabFromAddress(): Tab {
  const wanted = new URLSearchParams(window.location.search).get('tab')
  return TABS.find((name) => name === wanted) ?? 'stats'
}

// An invite link (?invite=<value>, M-1.2) may be opened by someone not logged in yet.
// The value is kept in sessionStorage (this tab only, gone when it closes) so it survives
// "Sign in with Google", which leaves the page and comes back.
const INVITE_KEY = 'aiaxon.invite'

function removeFromAddress(...names: string[]) {
  const params = new URLSearchParams(window.location.search)
  names.forEach((name) => params.delete(name))
  const rest = params.toString()
  window.history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : ''))
}

// The invite to accept after login: from the address (removed there at once, so a reload
// never sends it again), or one kept from before a sign-in.
function takeInvite(): string | null {
  const fromAddress = new URLSearchParams(window.location.search).get('invite')
  // Some browsers block storage and throw: the invite then lives only in memory (state).
  if (fromAddress) {
    removeFromAddress('invite')
    try {
      sessionStorage.setItem(INVITE_KEY, fromAddress)
    } catch {
      // ignore
    }
    return fromAddress
  }
  try {
    return sessionStorage.getItem(INVITE_KEY)
  } catch {
    return null
  }
}

function forgetInvite() {
  try {
    sessionStorage.removeItem(INVITE_KEY)
  } catch {
    // ignore
  }
}

function App() {
  const { t } = useTranslation()
  const [session, setSession] = useState<Session>({ state: 'loading' })
  const [logoutError, setLogoutError] = useState<string | null>(null)
  // Result of connecting a store (see the effect below): null, 'connected' or an error code.
  const [connectResult, setConnectResult] = useState<string | null>(null)
  const [invite] = useState(takeInvite)
  const inviteChecked = useRef(false) // ask once, even if React runs the effect twice
  const [inviteStep, setInviteStep] = useState<InviteStep | null>(null)
  // Changing it reloads the store screens (a store was connected or joined).
  const [storesVersion, setStoresVersion] = useState(0)
  const [tab, setTab] = useState<Tab>(tabFromAddress)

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
    removeFromAddress('connect', 'connect_error')
    const result = pendingId ? finishConnect(pendingId) : Promise.reject(new ApiError(error!))
    result
      .then(() => {
        setConnectResult('connected')
        setStoresVersion((v) => v + 1)
      })
      .catch((e) => setConnectResult(e instanceof ApiError ? e.code : 'unknown'))
  }, [loggedIn])

  // Opened an invite link: once someone is logged in, find out which store it is for
  // (this changes nothing) and ask before joining.
  useEffect(() => {
    if (!loggedIn || !invite || inviteChecked.current) return
    inviteChecked.current = true
    previewInvite(invite)
      .then(({ name }) => setInviteStep({ step: 'asking', name }))
      .catch((e) => {
        forgetInvite() // this account cannot use it; the link can be opened again
        setInviteStep({ step: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      })
  }, [loggedIn, invite])

  async function joinStore(name: string) {
    if (!invite) return
    setInviteStep({ step: 'joining', name })
    forgetInvite() // used once, whatever the answer
    try {
      const joined = await acceptInvite(invite)
      setInviteStep({ step: 'joined', name: joined.name })
      // Show the joined store (the screens pick ?store=<id> when it is the account's).
      const params = new URLSearchParams(window.location.search)
      params.set('store', joined.store_id)
      window.history.replaceState(null, '', `${window.location.pathname}?${params}`)
      setStoresVersion((v) => v + 1)
    } catch (e) {
      setInviteStep({ step: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
    }
  }

  function notNow() {
    forgetInvite()
    setInviteStep({ step: 'dismissed' })
  }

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

      {(inviteStep?.step === 'asking' || inviteStep?.step === 'joining') && (
        <div className="flex flex-wrap items-center gap-2">
          <p>{t('invite.confirm', { name: inviteStep.name })}</p>
          <Button
            type="button"
            size="sm"
            disabled={inviteStep.step === 'joining'}
            onClick={() => joinStore(inviteStep.name)}
          >
            {t('invite.join')}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={inviteStep.step === 'joining'}
            onClick={notNow}
          >
            {t('invite.notNow')}
          </Button>
        </div>
      )}
      {inviteStep?.step === 'joined' && (
        <p role="status">{t('invite.joined', { name: inviteStep.name })}</p>
      )}
      {inviteStep?.step === 'error' && (
        <p role="alert" className="text-sm text-destructive">
          {t(`invite.errors.${inviteStep.code}`, { defaultValue: t('invite.errors.unknown') })}
        </p>
      )}
      {session.state === 'loggedOut' && invite && !inviteStep && (
        <p role="status">{t('invite.signInToJoin')}</p>
      )}

      {session.state === 'loading' && <p>{t('login.loading')}</p>}
      {session.state === 'error' && <p role="alert">{errorText(session.code)}</p>}
      {session.state === 'loggedOut' && (
        <LoginScreen onLoggedIn={(account) => setSession({ state: 'loggedIn', account })} />
      )}
      {session.state === 'loggedIn' && (
        <section className="flex w-full max-w-2xl flex-col gap-4 text-start">
          {/* A new key after connecting or joining a store checks the chosen store again. */}
          <DemoStoreBanner key={`demo-${storesVersion}`} />
          {/* Plain buttons with aria-pressed (like the language switcher): simple, and a
              screen reader says which screen is open. */}
          <nav aria-label={t('nav.label')} className="flex flex-wrap gap-2 border-b pb-2">
            {TABS.map((name) => (
              <Button
                key={name}
                type="button"
                size="sm"
                variant={tab === name ? 'default' : 'ghost'}
                aria-pressed={tab === name}
                onClick={() => setTab(name)}
              >
                {t(`nav.${name}`)}
              </Button>
            ))}
          </nav>
          {/* Only the open screen is shown, and it loads fresh when opened. A new key after
              connecting or joining a store reloads it, so the store shows up. */}
          {tab === 'stats' && <StatsScreen key={`stats-${storesVersion}`} />}
          {/* A missing cost is entered on the Costs screen: the profit screen sends the owner there. */}
          {tab === 'profit' && <ProfitScreen key={`profit-${storesVersion}`} onEnterCosts={() => setTab('costs')} />}
          {tab === 'costs' && <CostsScreen key={`costs-${storesVersion}`} />}
          {tab === 'seasons' && <SeasonsScreen key={`seasons-${storesVersion}`} />}
          {tab === 'promote' && <PromoteScreen key={`promote-${storesVersion}`} />}
          {tab === 'invoices' && <InvoicesScreen key={`invoices-${storesVersion}`} />}
          {tab === 'actions' && <ActionsScreen key={`actions-${storesVersion}`} />}
          {tab === 'evidence' && (
            <EvidenceScreen key={`evidence-${storesVersion}`} onOpenDecisions={() => setTab('decisions')} />
          )}
          {tab === 'settings' && <SettingsScreen key={`settings-${storesVersion}`} />}
          {tab === 'decisions' && (
            <>
              <h2 className="text-2xl font-semibold">{t('decisions.title')}</h2>
              <DecisionsList key={`decisions-${storesVersion}`} onOpenSeasons={() => setTab('seasons')} />
            </>
          )}
          {tab === 'team' && <MembersPanel key={`members-${storesVersion}`} />}
        </section>
      )}
    </main>
  )
}

export default App
