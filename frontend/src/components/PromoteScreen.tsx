import { useEffect, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listDecisions, listStores, type Decision } from '@/api/decisions'
import {
  NOTE_CODES,
  compareAdPeriod,
  deleteAdPeriod,
  getBreakEven,
  listAdPeriods,
  listPromoteProducts,
  markAdPeriod,
  writeAdText,
  type AdPeriod,
  type AdSpend,
  type AdText,
  type BreakEven,
  type Comparison,
  type ComparisonSide,
  type NoteCode,
  type PromoteProduct,
} from '@/api/promote'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string }

const codeOf = (e: unknown) => (e instanceof ApiError ? e.code : 'unknown')

// Type 4 (M-4.1..M-4.3): which product is worth promoting, how many extra sales pay for
// a budget the owner types, an ad text to start from, and sales before / during an ad the
// owner marks. Stage 0 (intent §11): the system never runs an ad and never promises sales.
export function PromoteScreen() {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [candidates, setCandidates] = useState<Decision[]>([])
  const [products, setProducts] = useState<PromoteProduct[]>([])
  const [periods, setPeriods] = useState<AdPeriod[]>([])

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const [decisions, all, marked] = await Promise.all([
          listDecisions(store.id),
          listPromoteProducts(store.id),
          listAdPeriods(store.id),
        ])
        if (cancelled) return
        setCandidates(decisions.filter((d) => d.type === 'promote' && d.status === 'pending'))
        setProducts(all)
        setPeriods(marked)
        setLoad({ state: 'ready', storeId: store.id })
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: codeOf(e) })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  if (load.state === 'no-store') return <p>{t('promote.noStore')}</p>
  if (load.state === 'error')
    return <p role="alert">{t(`promote.errors.${load.code}`, { defaultValue: t('promote.errors.unknown') })}</p>
  if (load.state === 'loading') return <p>{t('promote.loading')}</p>

  const { storeId } = load
  return (
    <section className="flex w-full flex-col gap-8 text-start">
      <div className="flex flex-col gap-1">
        <h2 className="text-2xl font-semibold">{t('promote.title')}</h2>
        <p className="text-sm text-muted-foreground">{t('promote.intro')}</p>
      </div>
      <Candidates storeId={storeId} candidates={candidates} />
      <BreakEvenCalculator storeId={storeId} products={products} candidates={candidates} />
      <AdPeriods storeId={storeId} products={products} periods={periods} setPeriods={setPeriods} />
    </section>
  )
}

function ErrorLine({ code }: { code: string }) {
  const { t } = useTranslation()
  return (
    <p role="alert" className="text-sm text-destructive">
      {t(`promote.errors.${code}`, { defaultValue: t('promote.errors.unknown') })}
    </p>
  )
}

// The pending promote decisions; approving them stays on the Decisions screen.
function Candidates({ storeId, candidates }: { storeId: string; candidates: Decision[] }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-3">
      <h3 className="text-lg font-semibold">{t('promote.candidates.title')}</h3>
      {candidates.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('promote.candidates.empty')}</p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">{t('promote.candidates.intro')}</p>
          <ul className="flex flex-col gap-3">
            {candidates.map((d) => (
              <Candidate key={d.id} storeId={storeId} decision={d} />
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

function Candidate({ storeId, decision }: { storeId: string; decision: Decision }) {
  const { t } = useTranslation()
  const [ad, setAd] = useState<AdText | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function write() {
    if (!decision.product_id) return
    setBusy(true)
    setError(null)
    try {
      setAd(await writeAdText(storeId, decision.product_id))
    } catch (e) {
      setError(codeOf(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className="flex flex-col gap-2 rounded-lg border p-4">
      <p className="font-medium">{decision.product_title}</p>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-3">
        {decision.numbers.map((n) => (
          <div key={n.name} className="flex flex-col">
            <dt className="text-muted-foreground">{t(`decisions.numbers.${n.name}`, { defaultValue: n.name })}</dt>
            <dd dir="ltr" className="text-start font-medium tabular-nums">
              {n.unit === 'ILS' ? `₪${n.value}` : n.unit === 'percent' ? `${n.value}%` : n.value}
            </dd>
          </div>
        ))}
      </dl>
      {decision.explanation && <p className="text-sm">{decision.explanation}</p>}
      <p className="text-xs text-muted-foreground">
        {t('decisions.confidenceLine', { level: t(`decisions.confidence.${decision.confidence}`) })}
      </p>
      <Button type="button" size="sm" variant="outline" className="self-start" disabled={busy} onClick={write}>
        {t('promote.adText.write')}
      </Button>
      {error && <ErrorLine code={error} />}
      {ad && (
        <div className="flex flex-col gap-1 border-s-4 ps-3">
          <p className="text-xs text-muted-foreground">{t('promote.adText.label')}</p>
          <blockquote className="text-base">{ad.text}</blockquote>
          <p className="text-xs text-muted-foreground">{t('promote.adText.check')}</p>
          {ad.missing.includes('photos') && (
            <p className="text-xs text-muted-foreground">{t('promote.adText.noPhotos')}</p>
          )}
        </div>
      )}
    </li>
  )
}

function ProductSelect({
  id,
  products,
  value,
  onChange,
}: {
  id: string
  products: PromoteProduct[]
  value: string
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  return (
    <select
      id={id}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="w-full max-w-sm rounded-md border bg-background px-3 py-2"
    >
      <option value="">{t('promote.chooseProduct')}</option>
      {products.map((p) => (
        <option key={p.product_id} value={p.product_id}>
          {p.title}
        </option>
      ))}
    </select>
  )
}

// The break-even for a budget the owner types (intent §6: 100 / 40 = 2.5 -> 3 sales).
// The "we can't promise" sentence is always on screen, before and after a result.
function BreakEvenCalculator({
  storeId,
  products,
  candidates,
}: {
  storeId: string
  products: PromoteProduct[]
  candidates: Decision[]
}) {
  const { t } = useTranslation()
  const [productId, setProductId] = useState(candidates[0]?.product_id ?? '')
  const [variantId, setVariantId] = useState('')
  const [budget, setBudget] = useState('')
  const [result, setResult] = useState<BreakEven | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const product = products.find((p) => p.product_id === productId)
  const variants = product?.variants ?? []

  // A result belongs to the product, variant and budget it was computed for: any change
  // clears it, so it never reads as the newly chosen product's.
  function changed() {
    setResult(null)
    setError(null)
  }

  async function calculate(event: FormEvent) {
    event.preventDefault()
    setResult(null)
    setError(null)
    if (!productId) {
      setError('product_required')
      return
    }
    setBusy(true)
    try {
      setResult(await getBreakEven(storeId, productId, variantId || null, budget.trim()))
    } catch (e) {
      setError(codeOf(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <h3 className="text-lg font-semibold">{t('promote.breakEven.title')}</h3>
      <p className="text-sm text-muted-foreground">{t('promote.breakEven.intro')}</p>
      <form noValidate onSubmit={calculate} className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="be-product" className="text-sm font-medium">
            {t('promote.product')}
          </label>
          <ProductSelect
            id="be-product"
            products={products}
            value={productId}
            onChange={(value) => {
              setProductId(value)
              setVariantId('')
              changed()
            }}
          />
        </div>
        {variants.length > 1 && (
          <div className="flex flex-col gap-1">
            <label htmlFor="be-variant" className="text-sm font-medium">
              {t('promote.breakEven.variant')}
            </label>
            <select
              id="be-variant"
              value={variantId}
              aria-invalid={error === 'choose_variant' ? true : undefined}
              onChange={(e) => {
                setVariantId(e.target.value)
                changed()
              }}
              className="w-full max-w-sm rounded-md border bg-background px-3 py-2 aria-invalid:border-destructive"
            >
              <option value="">{t('promote.breakEven.anyVariant')}</option>
              {variants.map((v) => (
                <option key={v.variant_id} value={v.variant_id}>
                  {v.title} ({v.price} ₪)
                </option>
              ))}
            </select>
          </div>
        )}
        <div className="flex flex-col gap-1">
          <label htmlFor="be-budget" className="text-sm font-medium">
            {t('promote.breakEven.budget')}
          </label>
          <input
            id="be-budget"
            type="text"
            inputMode="decimal"
            dir="ltr"
            autoComplete="off"
            value={budget}
            onChange={(e) => {
              setBudget(e.target.value)
              changed()
            }}
            className="w-32 rounded-md border px-3 py-2 text-start"
          />
        </div>
        <Button type="submit" disabled={busy} className="self-start">
          {t('promote.breakEven.calculate')}
        </Button>
      </form>
      {error && <ErrorLine code={error} />}
      <div className="flex flex-col gap-2 rounded-lg border-2 border-dashed p-4" aria-live="polite">
        {result && (
          <div className="flex flex-col gap-1">
            <p className="text-sm text-muted-foreground">
              {product?.title}
              {variants.length > 1 && ` (${result.variant_title})`}
            </p>
            <p className="flex items-baseline gap-3">
              <span className="text-5xl font-bold tabular-nums">{result.units_needed}</span>
              <span className="text-base">{t('promote.breakEven.unitsNeeded')}</span>
            </p>
            <p className="font-medium">{t('promote.breakEven.profitFrom', { unit: result.profit_starts_at_unit })}</p>
            <p dir="ltr" className="text-start text-sm text-muted-foreground tabular-nums">
              ₪{result.budget} ÷ ₪{result.profit_per_unit} = {result.exact_ratio}
            </p>
            <p className="text-sm text-muted-foreground">
              {t('promote.breakEven.profitLine', {
                price: result.price_with_vat,
                net: result.price_without_vat,
                cost: result.cost,
                profit: result.profit_per_unit,
              })}
            </p>
          </div>
        )}
        <p className="text-sm font-semibold">{t('promote.cannotPromise')}</p>
      </div>
    </div>
  )
}

const NONE = ''

// The ads the owner ran (he marks them; we are connected to no ad platform), and the
// sales before vs during each one.
function AdPeriods({
  storeId,
  products,
  periods,
  setPeriods,
}: {
  storeId: string
  products: PromoteProduct[]
  periods: AdPeriod[]
  setPeriods: (periods: AdPeriod[]) => void
}) {
  const { t } = useTranslation()
  const [productId, setProductId] = useState('')
  const [startsOn, setStartsOn] = useState('')
  const [endsOn, setEndsOn] = useState('')
  const [budget, setBudget] = useState('')
  const [note, setNote] = useState<NoteCode | typeof NONE>(NONE)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [comparison, setComparison] = useState<Comparison | null>(null)

  async function mark(event: FormEvent) {
    event.preventDefault()
    setError(null)
    if (!productId) return setError('product_required')
    if (!startsOn || !endsOn) return setError('dates_required')
    setBusy(true)
    try {
      const made = await markAdPeriod(storeId, {
        product_id: productId,
        starts_on: startsOn,
        ends_on: endsOn,
        budget: budget.trim() ? budget.trim() : null,
        note_code: note === NONE ? null : note,
      })
      setPeriods([made, ...periods])
      setBudget('')
    } catch (e) {
      setError(codeOf(e))
    } finally {
      setBusy(false)
    }
  }

  async function compare(id: string) {
    setError(null)
    try {
      setComparison(await compareAdPeriod(storeId, id))
    } catch (e) {
      setError(codeOf(e))
    }
  }

  async function remove(id: string) {
    setError(null)
    try {
      await deleteAdPeriod(storeId, id)
      setPeriods(periods.filter((p) => p.id !== id))
      if (comparison?.ad_period.id === id) setComparison(null)
    } catch (e) {
      setError(codeOf(e))
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <h3 className="text-lg font-semibold">{t('promote.periods.title')}</h3>
      <p className="text-sm text-muted-foreground">{t('promote.periods.intro')}</p>
      <form noValidate onSubmit={mark} className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="ad-product" className="text-sm font-medium">
            {t('promote.product')}
          </label>
          <ProductSelect id="ad-product" products={products} value={productId} onChange={setProductId} />
        </div>
        <div className="flex flex-wrap gap-4">
          <div className="flex flex-col gap-1">
            <label htmlFor="ad-starts" className="text-sm font-medium">
              {t('promote.periods.startsOn')}
            </label>
            <input
              id="ad-starts"
              type="date"
              value={startsOn}
              onChange={(e) => setStartsOn(e.target.value)}
              className="rounded-md border px-3 py-2"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="ad-ends" className="text-sm font-medium">
              {t('promote.periods.endsOn')}
            </label>
            <input
              id="ad-ends"
              type="date"
              value={endsOn}
              onChange={(e) => setEndsOn(e.target.value)}
              className="rounded-md border px-3 py-2"
            />
          </div>
        </div>
        <div className="flex flex-wrap gap-4">
          <div className="flex flex-col gap-1">
            <label htmlFor="ad-budget" className="text-sm font-medium">
              {t('promote.periods.budget')}
            </label>
            <input
              id="ad-budget"
              type="text"
              inputMode="decimal"
              dir="ltr"
              autoComplete="off"
              value={budget}
              onChange={(e) => setBudget(e.target.value)}
              className="w-32 rounded-md border px-3 py-2 text-start"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="ad-note" className="text-sm font-medium">
              {t('promote.periods.where')}
            </label>
            <select
              id="ad-note"
              value={note}
              onChange={(e) => setNote(e.target.value as NoteCode | typeof NONE)}
              className="rounded-md border bg-background px-3 py-2"
            >
              <option value={NONE}>{t('promote.periods.whereNone')}</option>
              {NOTE_CODES.map((code) => (
                <option key={code} value={code}>
                  {t(`promote.periods.note.${code}`)}
                </option>
              ))}
            </select>
          </div>
        </div>
        <Button type="submit" disabled={busy} className="self-start">
          {t('promote.periods.mark')}
        </Button>
      </form>
      {error && <ErrorLine code={error} />}

      {periods.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('promote.periods.empty')}</p>
      ) : (
        <ul className="flex flex-col divide-y rounded-lg border">
          {periods.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 p-3">
              <div className="flex flex-col">
                <span className="font-medium">{p.product_title}</span>
                <span className="text-sm text-muted-foreground">
                  <span dir="ltr">
                    {p.starts_on} – {p.ends_on}
                  </span>
                  {p.still_running && ` (${t('promote.periods.running')})`}
                  {p.budget && `, ${t('promote.periods.budgetLine', { budget: p.budget })}`}
                  {p.note_code && `, ${t(`promote.periods.note.${p.note_code}`)}`}
                </span>
              </div>
              <div className="flex gap-2">
                <Button type="button" size="sm" variant="outline" onClick={() => compare(p.id)}>
                  {t('promote.periods.compare')}
                </Button>
                <Button type="button" size="sm" variant="ghost" onClick={() => remove(p.id)}>
                  {t('promote.periods.delete')}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {comparison && <ComparisonTable comparison={comparison} />}
    </div>
  )
}

function ComparisonTable({ comparison }: { comparison: Comparison }) {
  const { t } = useTranslation()
  const { before, during, difference } = comparison
  const show = (value: string | null, prefix = '', suffix = '') =>
    value === null ? t('promote.compare.none') : `${prefix}${value}${suffix}`
  // A side with no days yet (an ad that started today) has no range to show.
  const range = (side: ComparisonSide) => (side.days === 0 ? t('promote.compare.none') : `${side.first} – ${side.last}`)
  const signed = (value: string | null) => (value !== null && !value.startsWith('-') ? `+${value}` : value)
  const rows = [
    { key: 'period', before: range(before), during: range(during), diff: '' },
    { key: 'days', before: String(before.days), during: String(during.days), diff: '' },
    { key: 'usableDays', before: String(before.usable_days), during: String(during.usable_days), diff: '' },
    {
      key: 'unitsPerDay',
      before: show(before.units_per_day),
      during: show(during.units_per_day),
      diff: show(signed(difference.units_per_day), '', difference.units_percent ? ` (${signed(difference.units_percent)}%)` : ''),
    },
    {
      key: 'salesPerDay',
      before: show(before.net_sales_per_day, '₪'),
      during: show(during.net_sales_per_day, '₪'),
      diff: show(
        signed(difference.net_sales_per_day),
        '₪',
        difference.net_sales_percent ? ` (${signed(difference.net_sales_percent)}%)` : '',
      ),
    },
  ]
  return (
    <div className="flex flex-col gap-2">
      <h4 className="font-semibold">{t('promote.compare.title', { product: comparison.ad_period.product_title })}</h4>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-muted-foreground">
              <th className="p-2 text-start font-medium" scope="col">
                <span className="sr-only">{t('promote.compare.what')}</span>
              </th>
              <th className="p-2 text-start font-medium" scope="col">
                {t('promote.compare.before')}
              </th>
              <th className="p-2 text-start font-medium" scope="col">
                {t('promote.compare.during')}
              </th>
              <th className="p-2 text-start font-medium" scope="col">
                {t('promote.compare.difference')}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key} className="border-b">
                <th scope="row" className="p-2 text-start font-medium">
                  {t(`promote.compare.rows.${r.key}`)}
                </th>
                <td dir="ltr" className="p-2 text-start tabular-nums">
                  {r.before}
                </td>
                <td dir="ltr" className="p-2 text-start tabular-nums">
                  {r.during}
                </td>
                <td dir="ltr" className="p-2 text-start tabular-nums">
                  {r.diff}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {before.unusable_days > 0 && (
        <p className="text-sm">{t('promote.compare.leftOutBefore', { days: before.unusable_days })}</p>
      )}
      {during.unusable_days > 0 && (
        <p className="text-sm">{t('promote.compare.leftOut', { days: during.unusable_days })}</p>
      )}
      {comparison.ads && <AdSpendTable ads={comparison.ads} />}
      <p className="text-sm text-muted-foreground">{t('promote.compare.notCause')}</p>
      <p className="text-sm font-semibold">{t('promote.cannotPromise')}</p>
    </div>
  )
}

// The ads' spend and results during the period (intent §11 stage 1, read-only). While
// the source is fake, every row carries the "fake data" badge: a made-up number must
// never be readable as a real one, also when only one row is on screen.
function AdSpendTable({ ads }: { ads: AdSpend }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-2 rounded-lg border p-3">
      <h5 className="font-semibold">{t('promote.ads.title')}</h5>
      <p className="text-xs text-muted-foreground">{t('promote.ads.note')}</p>
      <ul className="flex flex-col divide-y">
        {ads.campaigns.map((c) => (
          <li key={c.campaign_id} className="flex flex-col gap-1 py-2">
            <p className="flex flex-wrap items-center gap-2">
              <span dir="auto" className="font-medium">
                {c.campaign_name}
              </span>
              {c.is_fake && (
                <span className="rounded-full border border-destructive px-2 text-xs font-semibold text-destructive">
                  {t('promote.ads.fake')}
                </span>
              )}
            </p>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-4">
              {(['spend', 'impressions', 'clicks', 'results'] as const).map((key) => (
                <div key={key} className="flex flex-col">
                  <dt className="text-muted-foreground">{t(`promote.ads.${key}`)}</dt>
                  <dd dir="ltr" className="text-start font-medium tabular-nums">
                    {key === 'spend' ? `₪${c.spend}` : c[key]}
                  </dd>
                </div>
              ))}
            </dl>
          </li>
        ))}
      </ul>
      {ads.days_with_data < ads.days && (
        <p className="text-sm">{t('promote.ads.partial', { have: ads.days_with_data, days: ads.days })}</p>
      )}
    </div>
  )
}
