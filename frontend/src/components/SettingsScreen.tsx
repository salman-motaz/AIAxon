import { useEffect, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import { getSettings, putSettings, type StoreSettings } from '@/api/settings'
import { AlertsSent } from '@/components/AlertsSent'
import { Button } from '@/components/ui/button'

// The numbers in the order the owner thinks about them: ordering, then discounts.
const FIELDS = [
  'default_lead_time_days',
  'cover_target_days',
  'dead_stock_days',
  'min_margin_percent',
  'max_discount_percent',
] as const
type Field = (typeof FIELDS)[number]
type Drafts = Record<Field, string> // what is typed; percents stay text all the way

const DAY_FIELDS: readonly Field[] = ['default_lead_time_days', 'cover_target_days', 'dead_stock_days']

function draftsOf(s: StoreSettings): Drafts {
  return Object.fromEntries(FIELDS.map((f) => [f, String(s[f])])) as Drafts
}

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string }

// The store's settings (S-3.1): what the recommendations are computed with.
export function SettingsScreen() {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [drafts, setDrafts] = useState<Drafts | null>(null)
  const [alerts, setAlerts] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)

  function show(settings: StoreSettings) {
    setDrafts(draftsOf(settings))
    setAlerts(settings.alerts_enabled)
  }

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const settings = await getSettings(store.id)
        if (cancelled) return
        show(settings)
        setLoad({ state: 'ready', storeId: store.id })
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
    return t(`settings.errors.${code}`, { defaultValue: t('settings.errors.unknown') })
  }

  if (load.state === 'no-store') return <p>{t('settings.noStore')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>
  if (load.state === 'loading' || !drafts) return <p>{t('settings.loading')}</p>

  async function save(event: FormEvent, storeId: string, typed: Drafts) {
    event.preventDefault()
    setSaved(false)
    setError(null)
    // Days are whole numbers; the API checks the ranges of everything.
    const bad = DAY_FIELDS.find((f) => !/^[0-9]{1,6}$/.test(typed[f].trim()))
    if (bad) {
      setError(`invalid_${bad}`)
      return
    }
    setBusy(true)
    try {
      show(
        await putSettings(storeId, {
          default_lead_time_days: Number(typed.default_lead_time_days),
          cover_target_days: Number(typed.cover_target_days),
          dead_stock_days: Number(typed.dead_stock_days),
          min_margin_percent: typed.min_margin_percent.trim(),
          max_discount_percent: typed.max_discount_percent.trim(),
          alerts_enabled: alerts,
        }),
      )
      setSaved(true)
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
    } finally {
      setBusy(false)
    }
  }

  const { storeId } = load
  return (
    <section className="flex w-full flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">{t('settings.title')}</h2>
      <p className="text-sm text-muted-foreground">{t('settings.intro')}</p>
      <form noValidate onSubmit={(e) => save(e, storeId, drafts)} className="flex flex-col gap-4">
        {FIELDS.map((field) => (
          <div key={field} className="flex flex-col gap-1">
            <label htmlFor={field} className="text-sm font-medium">
              {t(`settings.fields.${field}`)}
            </label>
            <input
              id={field}
              type="text"
              inputMode={DAY_FIELDS.includes(field) ? 'numeric' : 'decimal'}
              dir="ltr"
              autoComplete="off"
              aria-describedby={`${field}-help`}
              aria-invalid={error === `invalid_${field}` ? true : undefined}
              value={drafts[field]}
              readOnly={busy}
              onChange={(e) => {
                setDrafts({ ...drafts, [field]: e.target.value })
                setSaved(false)
                setError(null)
              }}
              className="w-28 rounded-md border px-3 py-2 text-start aria-invalid:border-destructive"
            />
            <p id={`${field}-help`} className="text-sm text-muted-foreground">
              {t(`settings.help.${field}`)}
            </p>
          </div>
        ))}
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            type="checkbox"
            checked={alerts}
            disabled={busy}
            onChange={(e) => {
              setAlerts(e.target.checked)
              setSaved(false)
            }}
          />
          {t('settings.alerts')}
        </label>
        <Button type="submit" disabled={busy} className="self-start">
          {t('settings.save')}
        </Button>
      </form>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(error)}
        </p>
      )}
      {saved && <p role="status">{t('settings.saved')}</p>}
      <AlertsSent storeId={storeId} />
    </section>
  )
}
