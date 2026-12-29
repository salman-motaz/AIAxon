import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import {
  getProfit,
  type Contribution,
  type ContributionTotals,
  type ProductProfit,
  type Profit,
  type ProfitFlag,
} from '@/api/profit'
import { PERIODS, type Period } from '@/api/stats'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; profit: Profit; id: number } // id: which request this answer came from

// Display only. Intl formats the decimal string itself (not a float), so every digit is
// kept exactly; as many decimals as the string has, like the other screens.
function formatMoney(value: string, currency: string, language: string): string {
  const decimals = value.includes('.') ? value.split('.')[1].length : 0
  return new Intl.NumberFormat(language, {
    style: 'currency',
    currency,
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(value as `${number}`)
}

// The API sends a percent as "14.3" (already ×100 and rounded): we only add the sign.
// No style: 'percent' here, because that would multiply by 100 in the browser.
function formatPercent(value: string, language: string): string {
  const decimals = value.includes('.') ? value.split('.')[1].length : 0
  return (
    new Intl.NumberFormat(language, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(
      value as `${number}`,
    ) + '%'
  )
}

function formatCount(value: number, language: string): string {
  return new Intl.NumberFormat(language).format(value)
}

// A calendar day in store time: read and print it in UTC so the day never shifts.
function formatDay(day: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeZone: 'UTC' }).format(
    new Date(`${day}T00:00:00Z`),
  )
}

// A real moment (UTC), shown in the store's time zone.
function formatMoment(iso: string, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(
    new Date(iso),
  )
}

type Props = {
  onEnterCosts: () => void // opens the Costs screen, where a missing cost is entered
}

// The profit screen (M-2.2): profit per product for a period, with loss and thin-margin
// flags. No cost means no profit: we say so and ask for the cost, never show 0.
// M-2.4 adds the contribution margin beside it (returns, shipping, payment fees), each
// part with its source, and says plainly what is not included.
export function ProfitScreen({ onEnterCosts }: Props) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [storeId, setStoreId] = useState<string | null>(null)
  const [days, setDays] = useState<Period>(30)
  // Each request gets a number; only the newest one may show its answer (like statistics).
  const latest = useRef(0)

  async function loadProfit(id: string, period: Period) {
    const mine = ++latest.current
    setLoad({ state: 'loading' })
    try {
      const profit = await getProfit(id, period)
      if (latest.current === mine) setLoad({ state: 'ready', profit, id: mine })
    } catch (e) {
      if (latest.current === mine) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
    }
  }

  useEffect(() => {
    const requests = latest // the same ref object; named here for the cleanup below
    async function run() {
      const mine = latest.current
      let store
      try {
        store = chooseStore(await listStores())
      } catch (e) {
        if (latest.current === mine) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
        return
      }
      if (latest.current !== mine) return // the screen was closed meanwhile
      if (!store) {
        setLoad({ state: 'no-store' })
        return
      }
      setStoreId(store.id)
      await loadProfit(store.id, 30)
    }
    run()
    return () => {
      requests.current++ // closed: ignore any answer still on its way
    }
  }, [])

  function choosePeriod(period: Period) {
    setDays(period)
    if (storeId) loadProfit(storeId, period)
  }

  // Same error codes as the statistics endpoint, so the same messages.
  function errorText(code: string): string {
    return t(`stats.errors.${code}`, { defaultValue: t('stats.errors.unknown') })
  }

  return (
    <section className="flex w-full flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">{t('profit.title')}</h2>

      {storeId && (
        <div role="group" aria-label={t('stats.period')} className="flex flex-wrap gap-2">
          {PERIODS.map((p) => (
            <Button
              key={p}
              type="button"
              size="sm"
              variant={days === p ? 'default' : 'outline'}
              aria-pressed={days === p}
              onClick={() => choosePeriod(p)}
            >
              {t(`stats.periods.${p}`, { n: formatCount(p, lang) })}
            </Button>
          ))}
        </div>
      )}

      {load.state === 'loading' && <p>{t('profit.loading')}</p>}
      {load.state === 'no-store' && <p>{t('profit.noStore')}</p>}
      {load.state === 'error' && <p role="alert">{errorText(load.code)}</p>}
      {/* A new key for each answer: the body starts fresh, so no breakdown stays open
          for a row that now shows another product. */}
      {load.state === 'ready' && <ProfitBody key={load.id} profit={load.profit} onEnterCosts={onEnterCosts} />}
    </section>
  )
}

function ProfitBody({ profit, onEnterCosts }: { profit: Profit; onEnterCosts: () => void }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const money = (v: string) => formatMoney(v, profit.currency, lang)
  const percent = (v: string) => formatPercent(v, lang)
  const count = (v: number) => formatCount(v, lang)
  const thin = percent(profit.thin_margin)
  const totals = profit.totals

  // A missing number is said in words, never shown as 0.
  const noCost = <span className="text-muted-foreground">{t('profit.noCost')}</span>
  const show = (v: string | null, format: (s: string) => string) => (v === null ? noCost : format(v))
  // A missing contribution margin is "not known" (a cost or restock info is missing), never 0.
  const notKnown = <span className="text-muted-foreground">{t('profit.notKnown')}</span>
  const known = (v: string | null, format: (s: string) => string) => (v === null ? notKnown : format(v))
  const contribution = totals.contribution
  // Which products have their breakdown open, by row key.
  const [open, setOpen] = useState<Set<string>>(new Set())
  function toggle(key: string) {
    setOpen((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  // Counting rows by their flag (the backend set the flags); no money is computed here.
  const lossCount = profit.products.filter((p) => p.flag === 'loss').length
  const thinCount = profit.products.filter((p) => p.flag === 'thin').length

  const vatRates = profit.vat
    .map((v) => t('profit.vatRate', { rate: percent(v.rate), date: formatDay(v.valid_from, lang) }))
    .join(', ')

  return (
    <>
      <p className="text-sm">
        {t('stats.range', { from: formatDay(profit.from, lang), to: formatDay(profit.to, lang) })}
      </p>
      <p className="text-sm text-muted-foreground">
        {profit.synced_at
          ? t('stats.syncedAt', { when: formatMoment(profit.synced_at, profit.timezone, lang) })
          : t('stats.neverSynced')}
      </p>
      {/* Be honest about missing data (intent §12): never let a partial number look complete. */}
      {profit.history_from === null && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('stats.noHistory')}
        </p>
      )}
      {profit.history_from !== null && !profit.complete && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('stats.historyFrom', { date: formatDay(profit.history_from, lang) })}
        </p>
      )}

      <h3 className="text-lg font-semibold">{t('profit.summaryTitle')}</h3>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1 sm:grid-cols-2">
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.columns.revenue')}</dt>
          <dd className="font-medium">{money(totals.revenue)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.columns.cost')}</dt>
          <dd className="font-medium">{show(totals.cost, money)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.columns.profit')}</dt>
          <dd className="font-medium">{show(totals.profit, money)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.columns.margin')}</dt>
          <dd className="font-medium">{show(totals.margin, percent)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.columns.contribution')}</dt>
          <dd className="font-medium">{known(contribution.amount, money)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.columns.contributionMargin')}</dt>
          <dd className="font-medium">{known(contribution.margin, percent)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.lossCount')}</dt>
          <dd className="font-medium">{count(lossCount)}</dd>
        </div>
        <div className="flex justify-between gap-4 border-b py-1">
          <dt>{t('profit.thinCount', { n: thin })}</dt>
          <dd className="font-medium">{count(thinCount)}</dd>
        </div>
      </dl>

      {/* No cost → no total profit: say why and ask for the costs (intent §7). */}
      {totals.profit === null && totals.products_without_cost > 0 && (
        <div role="note" className="flex flex-wrap items-center gap-2 rounded-md border p-3 text-sm">
          <p>
            {t('profit.totalNeedsCosts', { count: totals.products_without_cost, n: count(totals.products_without_cost) })}
          </p>
          {/* Only when some cost can still be entered (not all of them were deleted). */}
          {totals.products_needing_cost > 0 && (
            <Button type="button" size="sm" onClick={onEnterCosts}>
              {t('profit.enterCosts')}
            </Button>
          )}
        </div>
      )}

      {/* The parts of the contribution margin for the whole period. */}
      <h4 className="font-semibold">{t('profit.breakdown.title')}</h4>
      <Breakdown contribution={contribution} money={money} count={count} />
      <ContributionNotes
        contribution={contribution}
        deliveryCostEntered={profit.shipping_cost.cost !== null}
        count={count}
        onEnterCosts={onEnterCosts}
      />

      <h3 className="text-lg font-semibold">{t('profit.productsTitle')}</h3>
      {profit.products.length === 0 ? (
        <p>{t('profit.empty')}</p>
      ) : (
        // On a phone the table is wider than the screen: it scrolls sideways inside this box.
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <caption className="sr-only">{t('profit.productsTitle')}</caption>
            <thead>
              <tr className="border-b">
                <th className="p-2 text-start">{t('profit.columns.product')}</th>
                <th className="p-2 text-end">{t('profit.columns.units')}</th>
                <th className="p-2 text-end">{t('profit.columns.revenue')}</th>
                <th className="p-2 text-end">{t('profit.columns.cost')}</th>
                <th className="p-2 text-end">{t('profit.columns.profit')}</th>
                <th className="p-2 text-end">{t('profit.columns.margin')}</th>
                <th className="p-2 text-end">{t('profit.columns.contribution')}</th>
                <th className="p-2 text-end">{t('profit.columns.contributionMargin')}</th>
                <th className="p-2 text-start">{t('profit.columns.status')}</th>
                <th className="p-2 text-start">
                  <span className="sr-only">{t('profit.breakdown.show')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {profit.products.map((p, i) => {
                // product_id can be null (product unknown to us), so the position is part of the key.
                const key = `${p.product_id ?? p.title}-${i}`
                const isOpen = open.has(key)
                return (
                  <Fragment key={key}>
                    <tr className={p.flag === 'loss' ? 'border-b bg-destructive/10' : 'border-b'}>
                      <td className="p-2 text-start">
                        {p.title}
                        {p.deleted && <span className="ms-2 text-muted-foreground">({t('stats.sold.deleted')})</span>}
                      </td>
                      <td className="p-2 text-end">{count(p.units)}</td>
                      <td className="p-2 text-end whitespace-nowrap">{money(p.revenue)}</td>
                      <td className="p-2 text-end whitespace-nowrap">
                        {show(p.cost, money)}
                        {/* Where the cost came from (each number shows its source). */}
                        {p.cost !== null && p.cost_sources.length > 0 && (
                          <span className="block text-xs text-muted-foreground">
                            {p.cost_sources.map((s) => t(`costs.source.${s}`, { defaultValue: s })).join(', ')}
                          </span>
                        )}
                      </td>
                      <td className="p-2 text-end whitespace-nowrap font-medium">{show(p.profit, money)}</td>
                      <td className="p-2 text-end whitespace-nowrap">{show(p.margin, percent)}</td>
                      <td className="p-2 text-end whitespace-nowrap font-medium">
                        {known(p.contribution.amount, money)}
                        {/* What this row's number leaves out, in short words (each code from the API). */}
                        {p.contribution.missing.length > 0 && (
                          <span className="block text-xs font-normal text-muted-foreground">
                            {p.contribution.missing.map((m) => t(`profit.missing.${m}`, { defaultValue: m })).join(', ')}
                          </span>
                        )}
                      </td>
                      <td className="p-2 text-end whitespace-nowrap">{known(p.contribution.margin, percent)}</td>
                      <td className="p-2 text-start">
                        <Status product={p} thin={thin} count={count} onEnterCosts={onEnterCosts} />
                      </td>
                      <td className="p-2 text-start">
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          aria-expanded={isOpen}
                          aria-label={t('profit.breakdown.showFor', { name: p.title })}
                          onClick={() => toggle(key)}
                        >
                          {t('profit.breakdown.show')}
                        </Button>
                      </td>
                    </tr>
                    {/* The breakdown opens in its own row under the product, so the table stays short. */}
                    {isOpen && (
                      <tr className="border-b">
                        <td colSpan={10} className="p-2">
                          <Breakdown contribution={p.contribution} money={money} count={count} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Where every number comes from, so the owner can check it himself (intent §12.3). */}
      <h3 className="text-lg font-semibold">{t('profit.sourcesTitle')}</h3>
      <ul className="list-disc ps-5 text-sm text-muted-foreground">
        <li>
          {t('profit.sources.revenue')}
          {vatRates && ` ${t('profit.sources.vat', { rates: vatRates })}`}
        </li>
        <li>{t('profit.sources.cost')}</li>
        <li>{t('profit.sources.profit')}</li>
        <li>{t('profit.sources.margin')}</li>
        <li>{t('profit.sources.thin', { n: thin })}</li>
        <li>{t('profit.sources.contribution')}</li>
        <li>{t('profit.sources.contributionMargin')}</li>
        <li>{t('profit.sources.returns')}</li>
        <li>{t('profit.sources.restock')}</li>
        <li>
          {profit.shipping_cost.cost === null
            ? t('profit.sources.shippingNotSet')
            : t('profit.sources.shipping', {
                cost: money(profit.shipping_cost.cost),
                since:
                  profit.shipping_cost.since === null
                    ? t('costs.fromStart')
                    : t('costs.since', { when: formatMoment(profit.shipping_cost.since, profit.timezone, lang) }),
              })}
        </li>
        <li>{t('profit.sources.fees')}</li>
        <li>{t('profit.sources.split')}</li>
      </ul>
      <p role="note" className="rounded-md border p-3 text-sm">
        {t('profit.notIncluded')}
      </p>
    </>
  )
}

// The parts of a contribution margin, each as the API sent it. Something not known is
// said in words: "not included" for shipping and fees, "not known" for the restock cost.
function Breakdown({
  contribution,
  money,
  count,
}: {
  contribution: Contribution
  money: (v: string) => string
  count: (n: number) => string
}) {
  const { t } = useTranslation()
  const word = (key: string) => <span className="text-muted-foreground">{t(key)}</span>
  const rows: [string, ReactNode][] = [
    [t('profit.breakdown.returns'), money(contribution.returns)],
    [t('profit.breakdown.returnedUnits'), count(contribution.returned_units)],
    [
      t('profit.breakdown.restocked'),
      contribution.restocked_cost === null ? word('profit.notKnown') : money(contribution.restocked_cost),
    ],
    [t('profit.breakdown.shipping'), contribution.shipping === null ? word('profit.notIncludedValue') : money(contribution.shipping)],
    [
      t('profit.breakdown.fees'),
      contribution.payment_fees === null ? word('profit.notIncludedValue') : money(contribution.payment_fees),
    ],
  ]
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label} className="flex justify-between gap-4 border-b py-1">
          <dt>{label}</dt>
          <dd className="font-medium whitespace-nowrap">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

// One plain note for each thing the period's contribution margin is missing (intent §12:
// never let a partial number look complete).
function ContributionNotes({
  contribution,
  deliveryCostEntered,
  count,
  onEnterCosts,
}: {
  contribution: ContributionTotals
  deliveryCostEntered: boolean
  count: (n: number) => string
  onEnterCosts: () => void
}) {
  const { t } = useTranslation()
  const missing = contribution.missing
  const orders = { total: count(contribution.orders) }
  return (
    <>
      {missing.includes('cost') && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('profit.notes.cost')}
        </p>
      )}
      {missing.includes('restock') && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('profit.notes.restock')}
        </p>
      )}
      {missing.includes('refunds') && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('profit.notes.refunds')}
        </p>
      )}
      {missing.includes('shipping_cost') &&
        (deliveryCostEntered ? (
          // The cost is entered, but some orders don't say what the customer paid for shipping.
          <p role="note" className="rounded-md border p-3 text-sm">
            {t('profit.notes.shippingOrders', { ...orders, n: count(contribution.orders_without_shipping) })}
          </p>
        ) : (
          <div role="note" className="flex flex-wrap items-center gap-2 rounded-md border p-3 text-sm">
            <p>{t('profit.notes.shippingCost')}</p>
            <Button type="button" size="sm" onClick={onEnterCosts}>
              {t('profit.enterShippingCost')}
            </Button>
          </div>
        ))}
      {missing.includes('payment_fees') && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('profit.notes.fees', { ...orders, n: count(contribution.orders_without_fees) })}
        </p>
      )}
    </>
  )
}

const FLAG_CLASS: Record<ProfitFlag, string> = {
  loss: 'font-semibold text-destructive',
  thin: 'font-semibold',
  ok: '',
  no_cost: 'font-semibold',
}

// The status in words, not only a colour, so everyone can read it.
function Status({
  product,
  thin,
  count,
  onEnterCosts,
}: {
  product: ProductProfit
  thin: string
  count: (n: number) => string
  onEnterCosts: () => void
}) {
  const { t } = useTranslation()
  if (product.flag !== 'no_cost') {
    return <span className={FLAG_CLASS[product.flag]}>{t(`profit.flag.${product.flag}`, { n: thin })}</span>
  }
  // The backend lists only variants the Costs screen shows. None = the product or the
  // variant was deleted from the store, so its cost can't be entered any more.
  const canEnter = product.missing_variants.length > 0
  return (
    <div className="flex flex-col items-start gap-1">
      <span className={FLAG_CLASS.no_cost}>{canEnter ? t('profit.flag.no_cost') : t('profit.flag.no_cost_deleted')}</span>
      {product.units_without_cost > 0 && (
        <span className="text-xs text-muted-foreground">
          {t('profit.unitsWithoutCost', { n: count(product.units_without_cost) })}
        </span>
      )}
      {canEnter && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          aria-label={t('profit.enterCostFor', { name: product.title })}
          onClick={onEnterCosts}
        >
          {t('profit.enterCost')}
        </Button>
      )}
    </div>
  )
}
