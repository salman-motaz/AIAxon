import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import { getStats, PERIODS, type Period, type Stats, type StockRow } from '@/api/stats'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; stats: Stats }

// Display only: the backend already calculated and rounded every amount. We keep as many
// decimals as the string has, and Number() is exact far beyond what store amounts need.
function formatMoney(value: string, currency: string, language: string): string {
  const decimals = value.includes('.') ? value.split('.')[1].length : 0
  return new Intl.NumberFormat(language, {
    style: 'currency',
    currency,
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(Number(value))
}

function formatCount(value: number, language: string): string {
  return new Intl.NumberFormat(language).format(value)
}

// "2026-12-15" is a calendar day in store time, not a moment. Reading and printing it in
// UTC keeps the same day whatever time zone the browser is in.
function formatDay(day: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeZone: 'UTC' }).format(
    new Date(`${day}T00:00:00Z`),
  )
}

// The sync time is a real moment (UTC): show it in the store's time zone, like Shopify.
function formatMoment(iso: string, timeZone: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(
    new Date(iso),
  )
}

// Out of stock = the store tracks stock for it and every tracked variant is at 0 or below
// (the same rule the API uses for the "out of stock" count).
function isOutOfStock(row: StockRow): boolean {
  return row.tracked_variants > 0 && row.out_of_stock_variants === row.tracked_variants
}

// The statistics screen (M-1.3): what sold in a period, the products, and the stock.
// Shows the same store as the other screens (chooseStore).
export function StatsScreen() {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [storeId, setStoreId] = useState<string | null>(null)
  const [days, setDays] = useState<Period>(30)
  // Each request gets a number; only the newest one may show its answer. Clicking
  // 7 then 90 quickly must never end with the 7-day numbers on the 90-day button.
  const latest = useRef(0)

  async function loadStats(id: string, period: Period) {
    const mine = ++latest.current
    setLoad({ state: 'loading' })
    try {
      const stats = await getStats(id, period)
      if (latest.current === mine) setLoad({ state: 'ready', stats })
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
      await loadStats(store.id, 30)
    }
    run()
    return () => {
      requests.current++ // closed: ignore any answer still on its way
    }
  }, [])

  function choosePeriod(period: Period) {
    setDays(period)
    if (storeId) loadStats(storeId, period)
  }

  function errorText(code: string): string {
    return t(`stats.errors.${code}`, { defaultValue: t('stats.errors.unknown') })
  }

  return (
    <section className="flex w-full flex-col gap-4 text-start">
      <h2 className="text-2xl font-semibold">{t('stats.title')}</h2>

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

      {load.state === 'loading' && <p>{t('stats.loading')}</p>}
      {load.state === 'no-store' && <p>{t('stats.noStore')}</p>}
      {load.state === 'error' && <p role="alert">{errorText(load.code)}</p>}
      {load.state === 'ready' && <StatsBody stats={load.stats} />}
    </section>
  )
}

function StatsBody({ stats }: { stats: Stats }) {
  const { t, i18n } = useTranslation()
  const lang = i18n.language
  const money = (v: string) => formatMoney(v, stats.currency, lang)
  const count = (v: number) => formatCount(v, lang)
  const s = stats.sales

  // Summary rows in the order of Shopify's sales report.
  const summary: [string, string][] = [
    ['orders', count(s.orders)],
    ['units_sold', count(s.units_sold)],
    ['units_returned', count(s.units_returned)],
    ['gross_sales', money(s.gross_sales)],
    ['discounts', money(s.discounts)],
    ['returns', money(s.returns)],
    ['net_sales', money(s.net_sales)],
    ['shipping', money(s.shipping)],
    ['taxes', money(s.taxes)],
    ['total_sales', money(s.total_sales)],
  ]

  const productCounts: [string, number][] = [
    ['total', stats.products.total],
    ['active', stats.products.active],
    ['draft', stats.products.draft],
    ['archived', stats.products.archived],
    ['out_of_stock', stats.products.out_of_stock],
  ]

  return (
    <>
      {/* The exact dates, so the owner can pick the same range in Shopify and compare. */}
      <p className="text-sm">
        {t('stats.range', { from: formatDay(stats.from, lang), to: formatDay(stats.to, lang) })}
      </p>
      <p className="text-sm text-muted-foreground">
        {stats.synced_at
          ? t('stats.syncedAt', { when: formatMoment(stats.synced_at, stats.timezone, lang) })
          : t('stats.neverSynced')}
      </p>
      {/* Be honest about missing data (intent §12): never let a partial number look complete. */}
      {stats.history_from === null && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('stats.noHistory')}
        </p>
      )}
      {/* The backend decides "complete" by exact times: the history's first day is only
          partly copied, which comparing dates here would miss. */}
      {stats.history_from !== null && !stats.complete && (
        <p role="note" className="rounded-md border p-3 text-sm">
          {t('stats.historyFrom', { date: formatDay(stats.history_from, lang) })}
        </p>
      )}

      <h3 className="text-lg font-semibold">{t('stats.salesTitle')}</h3>
      <p className="text-sm text-muted-foreground">{t('stats.vatNote')}</p>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1 sm:grid-cols-2">
        {summary.map(([key, value]) => (
          <div key={key} className="flex justify-between gap-4 border-b py-1">
            <dt>{t(`stats.sales.${key}`)}</dt>
            <dd className="font-medium">{value}</dd>
          </div>
        ))}
      </dl>

      <h3 className="text-lg font-semibold">{t('stats.soldTitle')}</h3>
      {stats.sold_products.length === 0 ? (
        <p>{t('stats.soldEmpty')}</p>
      ) : (
        // On a phone the table is wider than the screen: it scrolls sideways inside this box.
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b">
                <th className="p-2 text-start">{t('stats.sold.title')}</th>
                <th className="p-2 text-end">{t('stats.sold.net_units')}</th>
                <th className="p-2 text-end">{t('stats.sold.units_sold')}</th>
                <th className="p-2 text-end">{t('stats.sold.units_returned')}</th>
                <th className="p-2 text-end">{t('stats.sold.gross_sales')}</th>
                <th className="p-2 text-end">{t('stats.sold.discounts')}</th>
                <th className="p-2 text-end">{t('stats.sold.returns')}</th>
                <th className="p-2 text-end">{t('stats.sold.net_sales')}</th>
              </tr>
            </thead>
            <tbody>
              {stats.sold_products.map((p, i) => (
                // product_id can be null (product unknown to us), so the position is part of the key.
                <tr key={`${p.product_id ?? p.title}-${i}`} className="border-b">
                  <td className="p-2 text-start">
                    {p.title}
                    {p.deleted && (
                      <span className="ms-2 text-muted-foreground">({t('stats.sold.deleted')})</span>
                    )}
                  </td>
                  <td className="p-2 text-end">{count(p.net_units)}</td>
                  <td className="p-2 text-end">{count(p.units_sold)}</td>
                  <td className="p-2 text-end">{count(p.units_returned)}</td>
                  <td className="p-2 text-end whitespace-nowrap">{money(p.gross_sales)}</td>
                  <td className="p-2 text-end whitespace-nowrap">{money(p.discounts)}</td>
                  <td className="p-2 text-end whitespace-nowrap">{money(p.returns)}</td>
                  <td className="p-2 text-end whitespace-nowrap font-medium">{money(p.net_sales)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h3 className="text-lg font-semibold">{t('stats.productsTitle')}</h3>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-1 sm:grid-cols-3">
        {productCounts.map(([key, value]) => (
          <div key={key} className="flex justify-between gap-4 border-b py-1">
            <dt>{t(`stats.products.${key}`)}</dt>
            <dd className="font-medium">{count(value)}</dd>
          </div>
        ))}
      </dl>

      {stats.stock.length === 0 ? (
        <p>{t('stats.stockEmpty')}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b">
                <th className="p-2 text-start">{t('stats.stock.title')}</th>
                <th className="p-2 text-start">{t('stats.stock.status')}</th>
                <th className="p-2 text-end">{t('stats.stock.available')}</th>
                <th className="p-2 text-end">{t('stats.stock.variants')}</th>
                <th className="p-2 text-end">{t('stats.stock.out_of_stock_variants')}</th>
              </tr>
            </thead>
            <tbody>
              {stats.stock.map((row) => {
                const out = isOutOfStock(row)
                return (
                  <tr key={row.product_id} className={out ? 'border-b bg-destructive/10' : 'border-b'}>
                    <td className="p-2 text-start">
                      {row.title}
                      {/* Written in words too, not only a colour, so everyone can see it. */}
                      {out && (
                        <span className="ms-2 font-semibold text-destructive">{t('stats.stock.outOfStock')}</span>
                      )}
                    </td>
                    <td className="p-2 text-start">{t(`stats.status.${row.status}`, { defaultValue: row.status })}</td>
                    <td className="p-2 text-end">
                      {row.available === null ? (
                        <span className="text-muted-foreground">{t('stats.stock.notTracked')}</span>
                      ) : (
                        count(row.available)
                      )}
                    </td>
                    <td className="p-2 text-end">{count(row.variants)}</td>
                    <td className="p-2 text-end">{count(row.out_of_stock_variants)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
