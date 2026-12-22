import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'
import { StatsScreen } from '@/components/StatsScreen'
import i18n from '@/i18n'
import he from '@/i18n/locales/he.json'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Demo store', created_at: '2026-01-01T00:00:00Z' }
const ACCOUNT = { id: 'a1', email: 'owner@example.com', display_name: null }

// A 30-day answer shaped exactly like the API contract. Discounts and returns are
// positive amounts, and net = gross − discounts − returns (1234.50 − 50.00 − 20.00);
// total = net + shipping + taxes (1164.50 + 30.00 + 209.61).
function stats(over: object = {}) {
  return {
    currency: 'ILS',
    timezone: 'Asia/Jerusalem',
    from: '2026-11-16',
    to: '2026-12-15',
    history_from: '2025-12-16',
    complete: true,
    synced_at: '2026-12-16T10:00:00Z',
    sales: {
      orders: 12,
      units_sold: 1234,
      units_returned: 2,
      gross_sales: '1234.50',
      discounts: '50.00',
      returns: '20.00',
      net_sales: '1164.50',
      shipping: '30.00',
      taxes: '209.61',
      total_sales: '1404.11',
    },
    sold_products: [
      {
        product_id: 'p1',
        title: 'מטריה',
        deleted: false,
        units_sold: 5,
        units_returned: 1,
        net_units: 4,
        gross_sales: '500.00',
        discounts: '0.00',
        returns: '100.00',
        net_sales: '400.00', // 500.00 − 0.00 − 100.00
      },
    ],
    products: { total: 2, active: 1, draft: 1, archived: 0, out_of_stock: 1 },
    stock: [
      { product_id: 'p2', title: 'כובע', status: 'DRAFT', variants: 1, tracked_variants: 0, available: null, out_of_stock_variants: 0 },
      { product_id: 'p1', title: 'מטריה', status: 'ACTIVE', variants: 2, tracked_variants: 2, available: 0, out_of_stock_variants: 2 },
    ],
    ...over,
  }
}

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

// Fake API: the store list, then the statistics answer chosen by the test.
function mockApi(answer: (url: string) => Promise<Response> = () => json(stats())) {
  const fn = vi.fn((url: string) => {
    if (url === '/api/auth/me') return json(ACCOUNT)
    if (url === '/api/stores') return json([STORE])
    if (url.startsWith('/api/stores/s1/stats')) return answer(url)
    return json([]) // decisions, members, invites
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

// Intl output differs a little between Node versions (spaces, marks), so tests compare
// with Intl's own answer for the same value instead of a hand-written string.
const ils = (n: number) =>
  new Intl.NumberFormat('he', { style: 'currency', currency: 'ILS', minimumFractionDigits: 2 }).format(n)

// The value next to a label in the sales summary (<dt>label</dt><dd>value</dd>).
function summaryValue(label: string) {
  return screen.getByText(label, { selector: 'dt' }).nextElementSibling?.textContent
}

beforeEach(async () => {
  localStorage.clear()
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

describe('statistics screen', () => {
  it('is the first screen after login, in Hebrew RTL, with formatted numbers', async () => {
    const fn = mockApi()
    render(<App />)
    expect(await screen.findByRole('heading', { name: he.stats.salesTitle })).toBeInTheDocument()
    expect(document.documentElement).toHaveAttribute('dir', 'rtl')
    expect(screen.getByRole('button', { name: he.nav.stats })).toHaveAttribute('aria-pressed', 'true')
    expect(summaryValue(he.stats.sales.gross_sales)).toBe(ils(1234.5))
    expect(summaryValue(he.stats.sales.total_sales)).toBe(ils(1404.11))
    expect(summaryValue(he.stats.sales.units_sold)).toBe(new Intl.NumberFormat('he').format(1234))
    expect(screen.getByText(he.stats.vatNote)).toBeInTheDocument()
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s1/stats?days=30')
  })

  it('shows the dates used, so they can be compared with Shopify', async () => {
    mockApi()
    render(<StatsScreen />)
    const day = (d: string) =>
      new Intl.DateTimeFormat('he', { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date(`${d}T00:00:00Z`))
    const range = he.stats.range.replace('{{from}}', day('2026-11-16')).replace('{{to}}', day('2026-12-15'))
    expect(await screen.findByText(range)).toBeInTheDocument()
  })

  it('asks for 7 days when that period is chosen', async () => {
    const fn = mockApi((url) => json(url.endsWith('days=7') ? stats({ from: '2026-12-09' }) : stats()))
    render(<StatsScreen />)
    await screen.findByRole('heading', { name: he.stats.salesTitle })
    const seven = screen.getByRole('button', { name: he.stats.periods['7'].replace('{{n}}', '7') })
    fireEvent.click(seven)
    await waitFor(() => expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s1/stats?days=7'))
    expect(seven).toHaveAttribute('aria-pressed', 'true')
    expect(await screen.findByRole('heading', { name: he.stats.salesTitle })).toBeInTheDocument()
  })

  it('marks out-of-stock products in words, and untracked stock as not tracked', async () => {
    mockApi()
    render(<StatsScreen />)
    const marker = await screen.findByText(he.stats.stock.outOfStock)
    expect(marker.closest('tr')).toHaveTextContent('מטריה')
    expect(screen.getAllByText(he.stats.stock.outOfStock)).toHaveLength(1)
    expect(screen.getByText(he.stats.stock.notTracked).closest('tr')).toHaveTextContent('כובע')
  })

  it('warns that the numbers may be incomplete when no history copy has finished', async () => {
    mockApi(() => json(stats({ history_from: null, complete: false, synced_at: null })))
    render(<StatsScreen />)
    expect(await screen.findByText(he.stats.noHistory)).toBeInTheDocument()
    expect(screen.getByText(he.stats.neverSynced)).toBeInTheDocument()
  })

  it('says from which date there is data when the period is not complete', async () => {
    mockApi(() => json(stats({ history_from: '2026-12-01', complete: false })))
    render(<StatsScreen />)
    const day = new Intl.DateTimeFormat('he', { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date('2026-12-01T00:00:00Z'))
    expect(await screen.findByRole('note')).toHaveTextContent(he.stats.historyFrom.replace('{{date}}', day))
    expect(screen.queryByText(he.stats.noHistory)).not.toBeInTheDocument()
  })

  // The history starts mid-day on the period's first day: same date, but the API says
  // it is not complete, and the screen follows the API, not a date comparison.
  it('shows the note on the history first day when the API says not complete', async () => {
    mockApi(() => json(stats({ from: '2025-12-16', history_from: '2025-12-16', complete: false })))
    render(<StatsScreen />)
    const day = new Intl.DateTimeFormat('he', { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date('2025-12-16T00:00:00Z'))
    expect(await screen.findByRole('note')).toHaveTextContent(he.stats.historyFrom.replace('{{date}}', day))
  })

  it('shows no note when the period is complete', async () => {
    mockApi()
    render(<StatsScreen />)
    await screen.findByRole('heading', { name: he.stats.salesTitle })
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('marks a product deleted from the store, even when its id is known', async () => {
    const gone = { ...stats().sold_products[0], product_id: 'p9', title: 'כובע ישן', deleted: true }
    mockApi(() => json(stats({ sold_products: [stats().sold_products[0], gone] })))
    render(<StatsScreen />)
    const mark = await screen.findByText(`(${he.stats.sold.deleted})`)
    expect(mark.closest('tr')).toHaveTextContent('כובע ישן')
    expect(screen.getAllByText(`(${he.stats.sold.deleted})`)).toHaveLength(1)
  })

  it('keeps the last chosen period when an older answer arrives late', async () => {
    // 7 then 90 quickly; the 7-day answer is slow and arrives after the 90-day one.
    let sendSeven: (r: Response) => void = () => {}
    const seven = new Promise<Response>((resolve) => (sendSeven = resolve))
    const fn = mockApi((url) => {
      if (url.endsWith('days=7')) return seven
      if (url.endsWith('days=90')) return json(stats({ from: '2026-09-17', sales: { ...stats().sales, orders: 90 } }))
      return json(stats())
    })
    render(<StatsScreen />)
    await screen.findByRole('heading', { name: he.stats.salesTitle })
    fireEvent.click(screen.getByRole('button', { name: he.stats.periods['7'].replace('{{n}}', '7') }))
    fireEvent.click(screen.getByRole('button', { name: he.stats.periods['90'].replace('{{n}}', '90') }))
    await waitFor(() => expect(summaryValue(he.stats.sales.orders)).toBe('90'))

    await act(async () => {
      sendSeven(new Response(JSON.stringify(stats({ from: '2026-12-09', sales: { ...stats().sales, orders: 7 } }))))
      await new Promise((r) => setTimeout(r, 0)) // let the late answer be read and handled
    })
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s1/stats?days=7')
    expect(summaryValue(he.stats.sales.orders)).toBe('90')
    expect(screen.getByRole('button', { name: he.stats.periods['90'].replace('{{n}}', '90') })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })

  it('shows an empty message when nothing sold', async () => {
    mockApi(() => json(stats({ sold_products: [] })))
    render(<StatsScreen />)
    expect(await screen.findByText(he.stats.soldEmpty)).toBeInTheDocument()
  })

  it('translates an API error', async () => {
    mockApi(() => json({ detail: 'store_not_found' }, 404))
    render(<StatsScreen />)
    expect(await screen.findByRole('alert')).toHaveTextContent(he.stats.errors.store_not_found)
  })

  it('shows a generic message for an unknown error', async () => {
    mockApi(() => json({ detail: 'something_new' }, 500))
    render(<StatsScreen />)
    expect(await screen.findByRole('alert')).toHaveTextContent(he.stats.errors.unknown)
  })

  it('shows "no store" when the account has no store', async () => {
    vi.stubGlobal('fetch', vi.fn(() => json([])))
    render(<StatsScreen />)
    expect(await screen.findByText(he.stats.noStore)).toBeInTheDocument()
  })

  it('switches to the decisions and team tabs', async () => {
    mockApi()
    render(<App />)
    await screen.findByRole('heading', { name: he.stats.salesTitle })
    fireEvent.click(screen.getByRole('button', { name: he.nav.decisions }))
    expect(await screen.findByRole('heading', { name: he.decisions.title })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: he.stats.salesTitle })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: he.nav.team }))
    expect(await screen.findByRole('heading', { name: he.members.title })).toBeInTheDocument()
  })
})
