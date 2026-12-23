import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'
import type { ProductProfit, Profit } from '@/api/profit'
import { ProfitScreen } from '@/components/ProfitScreen'
import i18n from '@/i18n'
import he from '@/i18n/locales/he.json'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Demo store', created_at: '2026-01-01T00:00:00Z' }
const ACCOUNT = { id: 'a1', email: 'owner@example.com', display_name: null }

function product(over: Partial<ProductProfit> & { title: string }): ProductProfit {
  return {
    product_id: 'p1',
    deleted: false,
    units: 1,
    revenue: '99.00',
    cost: '85.00',
    profit: '14.00',
    margin: '14.1',
    flag: 'ok',
    units_without_cost: 0,
    cost_sources: ['manual'],
    missing_variants: [],
    ...over,
  }
}

// A 30-day answer shaped like the API contract, sorted problems first. The numbers are the
// intent's example: 117₪ with 18% VAT → 99₪, bought at 85₪ → profit 14₪ (margin 14.1%).
function profit(over: Partial<Profit> = {}): Profit {
  return {
    currency: 'ILS',
    timezone: 'Asia/Jerusalem',
    from: '2026-11-16',
    to: '2026-12-15',
    complete: true,
    history_from: '2025-12-16',
    synced_at: '2026-12-16T10:00:00Z',
    thin_margin: '10',
    vat: [{ valid_from: '2025-01-01', rate: '18' }],
    totals: {
      revenue: '1287.00',
      cost: '1186.00',
      profit: '101.00',
      margin: '7.8',
      flag: 'thin',
      products: 3,
      products_without_cost: 0,
      products_needing_cost: 0,
    },
    products: [
      product({ product_id: 'p2', title: 'כובע', revenue: '100.00', cost: '120.00', profit: '-20.00', margin: '-20.0', flag: 'loss', cost_sources: ['store'] }),
      product({ product_id: 'p3', title: 'צעיף', units: 10, revenue: '990.00', cost: '935.00', profit: '55.00', margin: '5.6', flag: 'thin', cost_sources: ['csv', 'manual'] }),
      product({ product_id: 'p1', title: 'מטריה', revenue: '197.00', cost: '131.00', profit: '66.00', margin: '33.5' }),
    ],
    ...over,
  }
}

// A product sold without a purchase cost: no cost, no profit, no margin.
const NO_COST = product({
  product_id: 'p4',
  title: 'כפפות',
  units: 3,
  revenue: '150.00',
  cost: null,
  profit: null,
  margin: null,
  flag: 'no_cost',
  units_without_cost: 3,
  cost_sources: [],
  missing_variants: ['v4'],
})

const NO_COST_TOTALS = {
  revenue: '1437.00',
  cost: null,
  profit: null,
  margin: null,
  flag: 'no_cost' as const,
  products: 4,
  products_without_cost: 1,
  products_needing_cost: 1,
}

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

// Fake API: the store list, then the profit answer chosen by the test.
function mockApi(answer: (url: string) => Promise<Response> = () => json(profit())) {
  const fn = vi.fn((url: string) => {
    if (url === '/api/auth/me') return json(ACCOUNT)
    if (url === '/api/stores') return json([STORE])
    if (url.startsWith('/api/stores/s1/profit')) return answer(url)
    // The other store screens are not tested here: they get an error and show it.
    if (url.startsWith('/api/stores/s1/')) return json({ detail: 'store_not_found' }, 404)
    return json([])
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

// Compare with Intl's own answer for the same value (Intl output differs between Node versions).
const ils = (n: number) =>
  new Intl.NumberFormat('he', { style: 'currency', currency: 'ILS', minimumFractionDigits: 2 }).format(n)
const pct = (n: number, decimals: number) =>
  new Intl.NumberFormat('he', { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(n) + '%'

function summaryValue(label: string) {
  return screen.getByText(label, { selector: 'dt' }).nextElementSibling?.textContent
}

function row(title: string) {
  return screen.getByText(title).closest('tr') as HTMLElement
}

// The text of each cell in a product's row. Compared as whole strings, because Intl puts
// non-breaking spaces and direction marks inside amounts.
function cells(title: string) {
  return Array.from(row(title).querySelectorAll('td')).map((td) => td.textContent)
}

const period = (n: 7 | 30 | 90 | 365) => he.stats.periods[n].replace('{{n}}', String(n))

beforeEach(async () => {
  localStorage.clear()
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

describe('profit screen', () => {
  it('is the tab after statistics and asks for 30 days', async () => {
    const fn = mockApi()
    render(<App />)
    const tabs = within(await screen.findByRole('navigation')).getAllByRole('button').map((b) => b.textContent)
    expect(tabs).toEqual([he.nav.stats, he.nav.profit, he.nav.costs, he.nav.decisions, he.nav.team])
    fireEvent.click(screen.getByRole('button', { name: he.nav.profit }))
    expect(await screen.findByRole('heading', { name: he.profit.summaryTitle })).toBeInTheDocument()
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s1/profit?days=30')
  })

  it('shows the numbers exactly as the API gives them', async () => {
    mockApi()
    render(<ProfitScreen onEnterCosts={() => {}} />)
    await screen.findByRole('heading', { name: he.profit.summaryTitle })
    expect(summaryValue(he.profit.columns.revenue)).toBe(ils(1287))
    expect(summaryValue(he.profit.columns.cost)).toBe(ils(1186))
    expect(summaryValue(he.profit.columns.profit)).toBe(ils(101))
    expect(summaryValue(he.profit.columns.margin)).toBe(pct(7.8, 1))
    expect(cells('מטריה')).toEqual([
      'מטריה',
      '1',
      ils(197),
      ils(131) + he.costs.source.manual,
      ils(66),
      pct(33.5, 1),
      he.profit.flag.ok,
    ])
    // A loss keeps its minus sign and is written in words, with a coloured row.
    expect(cells('כובע')[4]).toBe(ils(-20))
    expect(cells('כובע')[6]).toBe(he.profit.flag.loss)
    expect(row('כובע')).toHaveClass('bg-destructive/10')
  })

  it('marks a thin margin with the threshold from the API', async () => {
    mockApi()
    render(<ProfitScreen onEnterCosts={() => {}} />)
    await screen.findByRole('heading', { name: he.profit.summaryTitle })
    const thin = he.profit.flag.thin.replace('{{n}}', pct(10, 0))
    expect(row('צעיף')).toHaveTextContent(thin)
    expect(row('צעיף')).not.toHaveClass('bg-destructive/10')
    expect(summaryValue(he.profit.lossCount)).toBe('1')
    expect(summaryValue(he.profit.thinCount.replace('{{n}}', pct(10, 0)))).toBe('1')
  })

  it('shows where each cost came from', async () => {
    mockApi()
    render(<ProfitScreen onEnterCosts={() => {}} />)
    await screen.findByRole('heading', { name: he.profit.summaryTitle })
    expect(row('כובע')).toHaveTextContent(he.costs.source.store)
    expect(row('צעיף')).toHaveTextContent(`${he.costs.source.csv}, ${he.costs.source.manual}`)
    expect(row('מטריה')).toHaveTextContent(he.costs.source.manual)
  })

  it('explains the sources, the VAT rates used and what is not included yet', async () => {
    mockApi()
    render(<ProfitScreen onEnterCosts={() => {}} />)
    await screen.findByRole('heading', { name: he.profit.sourcesTitle })
    const day = new Intl.DateTimeFormat('he', { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date('2025-01-01T00:00:00Z'))
    const rate = he.profit.vatRate.replace('{{rate}}', pct(18, 0)).replace('{{date}}', day)
    expect(screen.getByText(he.profit.sources.revenue, { exact: false })).toHaveTextContent(rate)
    expect(screen.getByText(he.profit.sources.cost)).toBeInTheDocument()
    expect(screen.getByText(he.profit.sources.profit)).toBeInTheDocument()
    expect(screen.getByText(he.profit.sources.margin)).toBeInTheDocument()
    expect(screen.getByText(he.profit.notIncluded)).toBeInTheDocument()
  })

  it('never shows 0 for a product without a cost, and asks for it', async () => {
    mockApi(() => json(profit({ totals: NO_COST_TOTALS, products: [NO_COST, ...profit().products] })))
    const onEnterCosts = vi.fn()
    render(<ProfitScreen onEnterCosts={onEnterCosts} />)
    await screen.findByRole('heading', { name: he.profit.summaryTitle })
    const gloves = row('כפפות')
    // revenue is known; cost, profit and margin are "no cost", never 0
    expect(cells('כפפות').slice(2, 6)).toEqual([ils(150), he.profit.noCost, he.profit.noCost, he.profit.noCost])
    expect(gloves).toHaveTextContent(he.profit.flag.no_cost)
    expect(gloves).toHaveTextContent(he.profit.unitsWithoutCost.replace('{{n}}', '3'))
    fireEvent.click(within(gloves).getByRole('button', { name: he.profit.enterCostFor.replace('{{name}}', 'כפפות') }))
    expect(onEnterCosts).toHaveBeenCalledTimes(1)
  })

  it('gives no total profit while a cost is missing, and says why', async () => {
    mockApi(() => json(profit({ totals: NO_COST_TOTALS, products: [NO_COST, ...profit().products] })))
    const onEnterCosts = vi.fn()
    render(<ProfitScreen onEnterCosts={onEnterCosts} />)
    expect(await screen.findByText(he.profit.totalNeedsCosts_one)).toBeInTheDocument()
    expect(summaryValue(he.profit.columns.revenue)).toBe(ils(1437))
    expect(summaryValue(he.profit.columns.cost)).toBe(he.profit.noCost)
    expect(summaryValue(he.profit.columns.profit)).toBe(he.profit.noCost)
    expect(summaryValue(he.profit.columns.margin)).toBe(he.profit.noCost)
    fireEvent.click(screen.getByRole('button', { name: he.profit.enterCosts }))
    expect(onEnterCosts).toHaveBeenCalledTimes(1)
  })

  it('opens the costs screen from the profit screen', async () => {
    mockApi(() => json(profit({ totals: NO_COST_TOTALS, products: [NO_COST] })))
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: he.nav.profit }))
    fireEvent.click(await screen.findByRole('button', { name: he.profit.enterCosts }))
    expect(screen.getByRole('button', { name: he.nav.costs })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('heading', { name: he.profit.title })).not.toBeInTheDocument()
  })

  it('offers no button for a deleted product, whose cost cannot be entered', async () => {
    const gone = { ...NO_COST, product_id: 'p9', title: 'כובע ישן', deleted: true, missing_variants: [] }
    const totals = { ...NO_COST_TOTALS, products_needing_cost: 0 }
    mockApi(() => json(profit({ totals, products: [gone] })))
    render(<ProfitScreen onEnterCosts={() => {}} />)
    const old = await screen.findByText(he.profit.flag.no_cost_deleted)
    const tr = old.closest('tr') as HTMLElement
    expect(tr).toHaveTextContent(`(${he.stats.sold.deleted})`)
    expect(within(tr).queryByRole('button')).not.toBeInTheDocument()
    // Nothing can be entered anywhere: the totals note explains, without a dead-end button.
    expect(screen.queryByRole('button', { name: he.profit.enterCosts })).not.toBeInTheDocument()
  })

  it('offers no button when only a deleted variant of a product lacks a cost', async () => {
    // The product is still in the store, but the variant sold was deleted (missing_variants empty).
    const variantGone = { ...NO_COST, missing_variants: [] }
    mockApi(() => json(profit({ totals: { ...NO_COST_TOTALS, products_needing_cost: 0 }, products: [variantGone] })))
    render(<ProfitScreen onEnterCosts={() => {}} />)
    const tr = (await screen.findByText(he.profit.flag.no_cost_deleted)).closest('tr') as HTMLElement
    expect(within(tr).queryByRole('button')).not.toBeInTheDocument()
  })

  it('keeps the last chosen period when an older answer arrives late', async () => {
    let sendSeven: (r: Response) => void = () => {}
    const seven = new Promise<Response>((resolve) => (sendSeven = resolve))
    const ninety = { ...profit().totals, revenue: '9000.00' }
    const fn = mockApi((url) => {
      if (url.endsWith('days=7')) return seven
      if (url.endsWith('days=90')) return json(profit({ totals: ninety }))
      return json(profit())
    })
    render(<ProfitScreen onEnterCosts={() => {}} />)
    await screen.findByRole('heading', { name: he.profit.summaryTitle })
    fireEvent.click(screen.getByRole('button', { name: period(7) }))
    fireEvent.click(screen.getByRole('button', { name: period(90) }))
    await waitFor(() => expect(summaryValue(he.profit.columns.revenue)).toBe(ils(9000)))

    await act(async () => {
      sendSeven(new Response(JSON.stringify(profit({ totals: { ...ninety, revenue: '7.00' } }))))
      await new Promise((r) => setTimeout(r, 0)) // let the late answer be read and handled
    })
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s1/profit?days=7')
    expect(summaryValue(he.profit.columns.revenue)).toBe(ils(9000))
    expect(screen.getByRole('button', { name: period(90) })).toHaveAttribute('aria-pressed', 'true')
  })

  it('says from which date there is data when the period is not complete', async () => {
    mockApi(() => json(profit({ history_from: '2026-12-01', complete: false })))
    render(<ProfitScreen onEnterCosts={() => {}} />)
    const day = new Intl.DateTimeFormat('he', { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date('2026-12-01T00:00:00Z'))
    expect(await screen.findByText(he.stats.historyFrom.replace('{{date}}', day))).toBeInTheDocument()
  })

  it('shows an empty message when nothing sold', async () => {
    mockApi(() => json(profit({ products: [] })))
    render(<ProfitScreen onEnterCosts={() => {}} />)
    expect(await screen.findByText(he.profit.empty)).toBeInTheDocument()
  })

  it('translates an API error', async () => {
    mockApi(() => json({ detail: 'store_not_found' }, 404))
    render(<ProfitScreen onEnterCosts={() => {}} />)
    expect(await screen.findByRole('alert')).toHaveTextContent(he.stats.errors.store_not_found)
  })

  it('shows "no store" when the account has no store', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json([])))
    render(<ProfitScreen onEnterCosts={() => {}} />)
    expect(await screen.findByText(he.profit.noStore)).toBeInTheDocument()
  })
})
