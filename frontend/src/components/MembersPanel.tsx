import { useEffect, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import {
  cancelInvite,
  createInvite,
  listInvites,
  listMembers,
  type Invite,
  type Member,
  type NewInvite,
} from '@/api/members'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' } // also when the store list could not load: the panel stays hidden
  | { state: 'ready'; storeId: string; members: Member[]; invites: Invite[] }

// The store team (M-1.2): who works on the store, inviting someone, and waiting invites.
// Shows the same store as the decisions list (chooseStore). Everyone has the same
// permissions (intent §3), so every member sees and uses all of it.
export function MembersPanel() {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // The link of the invite just created. The server keeps no copy: it is shown only now.
  const [created, setCreated] = useState<NewInvite | null>(null)
  const [copied, setCopied] = useState<'yes' | 'failed' | null>(null)

  useEffect(() => {
    let cancelled = false
    async function run() {
      let store
      try {
        store = chooseStore(await listStores())
      } catch {
        store = undefined // the decisions list above already shows this error
      }
      if (!store) {
        if (!cancelled) setLoad({ state: 'no-store' })
        return
      }
      try {
        const [members, invites] = await Promise.all([listMembers(store.id), listInvites(store.id)])
        if (!cancelled) setLoad({ state: 'ready', storeId: store.id, members, invites })
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  function errorText(code: string): string {
    return t(`members.errors.${code}`, { defaultValue: t('members.errors.unknown') })
  }

  async function refreshInvites(storeId: string) {
    try {
      const invites = await listInvites(storeId)
      setLoad((prev) => (prev.state === 'ready' ? { ...prev, invites } : prev))
    } catch {
      // Keep the list we have; it is only out of date.
    }
  }

  async function invite(event: FormEvent, storeId: string) {
    event.preventDefault() // stay on the page; we send the form ourselves
    setBusy(true)
    setError(null)
    setCreated(null)
    setCopied(null)
    try {
      setCreated(await createInvite(storeId, email))
      setEmail('')
      await refreshInvites(storeId)
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
    } finally {
      setBusy(false)
    }
  }

  async function cancel(storeId: string, id: string) {
    setError(null)
    try {
      await cancelInvite(storeId, id)
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
    }
    await refreshInvites(storeId) // either way, show what the server really has
  }

  async function copy(link: string) {
    // The clipboard can be missing (plain http on another address) or refused.
    try {
      await navigator.clipboard.writeText(link)
      setCopied('yes')
    } catch {
      setCopied('failed')
    }
  }

  if (load.state === 'no-store') return null
  if (load.state === 'loading') return <p>{t('members.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>

  const { storeId } = load
  return (
    <section className="flex w-full flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">{t('members.title')}</h2>
      <p className="text-sm text-muted-foreground">{t('members.intro')}</p>
      <ul className="flex flex-col gap-1">
        {load.members.map((m) => (
          // An email address is always written left-to-right
          <li key={m.id} dir="ltr" className="text-start">
            {m.email}
          </li>
        ))}
      </ul>

      <h3 className="text-lg font-semibold">{t('members.inviteTitle')}</h3>
      <form onSubmit={(e) => invite(e, storeId)} className="flex flex-col gap-3">
        <label className="flex flex-col gap-1">
          <span className="text-sm font-medium">{t('members.email')}</span>
          <input
            type="email"
            dir="ltr"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="rounded-md border px-3 py-2 text-start"
          />
        </label>
        <Button type="submit" disabled={busy} className="self-start">
          {t('members.invite')}
        </Button>
      </form>

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(error)}
        </p>
      )}

      {created && (
        <div className="flex flex-col gap-2 rounded-md border p-3">
          <p className="text-sm">{t('members.linkReady', { email: created.email })}</p>
          <div className="flex flex-wrap items-center gap-2">
            <input
              readOnly
              dir="ltr"
              aria-label={t('members.link')}
              value={created.link}
              onFocus={(e) => e.target.select()} // easy to copy by hand too
              className="min-w-0 flex-1 rounded-md border px-3 py-2 text-start"
            />
            <Button type="button" variant="outline" onClick={() => copy(created.link)}>
              {t('members.copy')}
            </Button>
          </div>
          {copied === 'yes' && <p role="status" className="text-sm">{t('members.copied')}</p>}
          {copied === 'failed' && (
            <p role="status" className="text-sm text-destructive">
              {t('members.copyFailed')}
            </p>
          )}
          <p className="text-sm text-muted-foreground">{t('members.sendNote')}</p>
        </div>
      )}

      {load.invites.length > 0 && (
        <>
          <h3 className="text-lg font-semibold">{t('members.pendingTitle')}</h3>
          <ul className="flex flex-col gap-2">
            {load.invites.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-2">
                <span dir="ltr">{i.email}</span>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  aria-label={t('members.cancelLabel', { email: i.email })}
                  onClick={() => cancel(storeId, i.id)}
                >
                  {t('members.cancel')}
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
