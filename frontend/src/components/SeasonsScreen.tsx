import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import {
  SEASONS,
  type LearnedSeason,
  confirmSeason,
  getSeasons,
  saveLeadTime,
  suggestSeasons,
  type ProductSeason,
  type Season,
  type SeasonsList,
} from '@/api/seasons'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string; data: SeasonsList }

// Season tags (S-3.1). The LLM's suggestion is never shown as a fact: until the owner
// confirms it, the product is marked "not confirmed" (dashed border and words). The
// supplier lead time of a single product is set here too.
export function SeasonsScreen() {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [version, setVersion] = useState(0) // changing it loads the list again
  const [onlyOpen, setOnlyOpen] = useState(false)
  const [queued, setQueued] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const data = await getSeasons(store.id)
        if (!cancelled) setLoad({ state: 'ready', storeId: store.id, data })
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [version])

  function errorText(code: string): string {
    return t(`seasons.errors.${code}`, { defaultValue: t('seasons.errors.unknown') })
  }

  if (load.state === 'no-store') return <p>{t('seasons.noStore')}</p>
  if (load.state === 'loading') return <p>{t('seasons.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>

  const { storeId, data } = load
  const open = data.products.filter((p) => p.status !== 'confirmed')
  const shown = onlyOpen ? open : data.products

  function update(productId: string, changes: Partial<ProductSeason>) {
    setLoad((prev) =>
      prev.state === 'ready'
        ? {
            ...prev,
            data: {
              ...prev.data,
              products: prev.data.products.map((p) => (p.product_id === productId ? { ...p, ...changes } : p)),
            },
          }
        : prev,
    )
  }

  async function suggest() {
    setError(null)
    setQueued(false)
    try {
      await suggestSeasons(storeId)
      setQueued(true)
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
    }
  }

  return (
    <section className="flex w-full flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">{t('seasons.title')}</h2>
      <p className="text-sm text-muted-foreground">{t('seasons.intro')}</p>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" onClick={suggest}>
          {t('seasons.suggest')}
        </Button>
        <Button type="button" variant="outline" onClick={() => setVersion((v) => v + 1)}>
          {t('seasons.reload')}
        </Button>
      </div>
      {queued && <p role="status">{t('seasons.queued')}</p>}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(error)}
        </p>
      )}

      {data.products.length === 0 ? (
        <p>{t('seasons.empty')}</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <p>{t('seasons.openCount', { open: open.length, total: data.products.length })}</p>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} />
              {t('seasons.onlyOpen')}
            </label>
          </div>
          <ul className="flex flex-col gap-3">
            {shown.map((product) => (
              <ProductRow
                key={`${product.product_id}-${version}`}
                storeId={storeId}
                product={product}
                defaultDays={data.default_lead_time_days}
                onChange={(changes) => update(product.product_id, changes)}
                errorText={errorText}
              />
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

function ProductRow({
  storeId,
  product,
  defaultDays,
  onChange,
  errorText,
}: {
  storeId: string
  product: ProductSeason
  defaultDays: number
  onChange: (changes: Partial<ProductSeason>) => void
  errorText: (code: string) => string
}) {
  const { t } = useTranslation()
  // What the owner picked; until then the list shows the saved or suggested season.
  const [picked, setPicked] = useState<Season | ''>('')
  const [days, setDays] = useState(product.lead_time_days === null ? '' : String(product.lead_time_days))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const chosen = picked || product.season || ''
  const confirmed = product.status === 'confirmed'
  const name = product.title
  const daysChanged = days.trim() !== (product.lead_time_days === null ? '' : String(product.lead_time_days))

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (e) {
      setError(e instanceof ApiError ? e.code : 'unknown')
    } finally {
      setBusy(false)
    }
  }

  function confirm() {
    if (!chosen) return
    run(async () => {
      onChange(await confirmSeason(storeId, product.product_id, chosen))
      setPicked('')
    })
  }

  function saveDays() {
    const typed = days.trim()
    if (typed && !/^[0-9]{1,6}$/.test(typed)) {
      setError('invalid_lead_time_days')
      return
    }
    run(async () => {
      const value = typed ? Number(typed) : null
      await saveLeadTime(storeId, product.product_id, value)
      onChange({ lead_time_days: value })
    })
  }

  let status = t('seasons.status.none')
  if (confirmed) status = t('seasons.status.confirmed', { season: t(`seasons.names.${product.season}`) })
  else if (product.season) status = t('seasons.status.suggested', { season: t(`seasons.names.${product.season}`) })

  return (
    <li className={`flex flex-col gap-2 rounded-md border p-3 ${confirmed ? '' : 'border-dashed'}`}>
      {/* A store's product titles may be in any language: each decides its own direction. */}
      <h3 className="font-semibold" dir="auto">
        {name}
      </h3>
      <p className={`text-sm ${confirmed ? '' : 'font-medium'}`}>{status}</p>
      {product.learned && (
        <LearnedLine learned={product.learned} confirmed={confirmed} allYear={product.season === 'all_year'} />
      )}
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label={t('seasons.seasonFor', { name })}
          value={chosen}
          disabled={busy}
          onChange={(e) => setPicked(e.target.value as Season)}
          className="rounded-md border bg-background px-2 py-1 text-sm"
        >
          <option value="" disabled>
            {t('seasons.choose')}
          </option>
          {SEASONS.map((season) => (
            <option key={season} value={season}>
              {t(`seasons.names.${season}`)}
            </option>
          ))}
        </select>
        <Button
          type="button"
          size="sm"
          disabled={busy || !chosen || (confirmed && chosen === product.season)}
          aria-label={t('seasons.confirmFor', { name })}
          onClick={confirm}
        >
          {t('seasons.confirm')}
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span>{t('seasons.leadTime')}</span>
        <input
          type="text"
          inputMode="numeric"
          dir="ltr"
          autoComplete="off"
          aria-label={t('seasons.leadTimeFor', { name })}
          placeholder={String(defaultDays)}
          value={days}
          readOnly={busy}
          onChange={(e) => {
            setDays(e.target.value)
            setError(null)
          }}
          className="w-20 rounded-md border px-2 py-1 text-start"
        />
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy || !daysChanged}
          aria-label={t('seasons.saveLeadTimeFor', { name })}
          onClick={saveDays}
        >
          {t('seasons.saveLeadTime')}
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {errorText(error)}
        </p>
      )}
    </li>
  )
}

// The month's name in the website's language (Intl, not a hard-coded list).
function monthName(month: number, language: string): string {
  return new Intl.DateTimeFormat(language, { month: 'long', timeZone: 'UTC' }).format(
    new Date(Date.UTC(2000, month - 1, 1)),
  )
}

// S-5.2: "in this store, sales rise ×1.80 in Nov–Feb". The reorder guard uses these
// months only for a confirmed seasonal code and a season of 2 months or more (the
// backend's usable_for_guard); the line says which. One month = probably noise.
function LearnedLine({
  learned,
  confirmed,
  allYear,
}: {
  learned: LearnedSeason
  confirmed: boolean
  allYear: boolean
}) {
  const { t, i18n } = useTranslation()
  const values = {
    uplift: learned.uplift,
    from: monthName(learned.start_month, i18n.language),
    to: monthName(learned.end_month, i18n.language),
    months: learned.months_of_history,
  }
  const single = learned.start_month === learned.end_month
  let note = 'seasons.learned.notUsed'
  if (single) note = 'seasons.learned.noise'
  else if (confirmed && allYear) note = 'seasons.learned.allYear'
  else if (confirmed) note = 'seasons.learned.used'
  return (
    <p className="rounded-md bg-muted px-2 py-1 text-sm">
      {t(single ? 'seasons.learned.single' : 'seasons.learned.range', values)}{' '}
      <span className="text-muted-foreground">
        {t(note)}
      </span>
    </p>
  )
}
