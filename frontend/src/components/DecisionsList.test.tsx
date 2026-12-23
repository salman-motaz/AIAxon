import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'
import i18n from '@/i18n'
import he from '@/i18n/locales/he.json'
import ar from '@/i18n/locales/ar.json'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Demo store', created_at: '2026-01-01T00:00:00Z' }

function decision(over: object = {}) {
  return {
    id: 'd1',
    type: 'profit',
    product_id: null,
    product_title: null,
    reason: null,
    numbers: [
      { name: 'price_with_vat', value: '117.00', unit: 'ILS' },
      { name: 'price_without_vat', value: '99.15', unit: 'ILS' },
      { name: 'profit_per_unit', value: '14.15', unit: 'ILS' },
      { name: 'cost', value: '14.155', unit: 'ILS' },
      { name: 'weird_name', value: '0.5', unit: 'percent' },
      { name: 'days_of_cover', value: '4', unit: 'days' },
      { name: 'order_quantity', value: '66', unit: 'units' },
    ],
    explanation: null,
    confidence: 'high',
    status: 'pending',
    created_at: '2026-12-01T00:00:00Z',
    decided_at: null,
    ...over,
  }
}

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

// These tests are about decisions, so someone is always logged in: /api/auth/me
// answers with an account, the store team panel (MembersPanel) gets empty lists,
// every other URL goes to the test's own fake.
const ACCOUNT = { id: 'a1', email: 'owner@example.com', display_name: null }
function loggedIn(fake: (url: string, init?: RequestInit) => Promise<Response>) {
  return vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/auth/me') return json(ACCOUNT)
    if (/\/(members|invites)$/.test(url)) return json([])
    if (url.includes('/stats?')) return json({ detail: 'store_not_found' }, 404) // not shown here
    return fake(url, init)
  })
}

// Fake fetch: routes by URL; "post" decides the answer to approve / reject.
function mockApi(opts: { stores?: unknown[]; post?: () => Promise<Response>; list?: unknown[] } = {}) {
  const fn = loggedIn((url: string, init?: RequestInit) => {
    if (init?.method === 'POST') return opts.post ? opts.post() : json(decision({ status: 'approved' }))
    if (url === '/api/stores') return json(opts.stores ?? [STORE])
    return json(opts.list ?? [decision()])
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

// Statistics is the first screen after login; these tests open the Decisions tab.
async function renderDecisions() {
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: he.nav.decisions }))
}

beforeEach(async () => {
  localStorage.clear()
  window.history.replaceState(null, '', '/') // no ?store= left over from another test
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

describe('decisions screen', () => {
  it('shows decisions in Hebrew with RTL and formatted numbers', async () => {
    mockApi()
    await renderDecisions()
    expect(await screen.findByText(he.decisions.type.profit)).toBeInTheDocument()
    expect(document.documentElement).toHaveAttribute('dir', 'rtl')
    expect(screen.getByText(he.decisions.numbers.price_with_vat)).toBeInTheDocument()
    expect(screen.getAllByText(/₪/, { selector: 'dd' })).toHaveLength(4)
    expect(screen.getByText(he.decisions.status.pending)).toBeInTheDocument()
  })

  // Reads the displayed value next to a label (the <dd> after the <dt>). Only <dt>s: a label
  // such as "רווח" is also the name of a tab.
  function valueOf(label: string) {
    return screen.getByText(label, { selector: 'dt' }).nextElementSibling?.textContent
  }

  it('shows exact digits in Hebrew: ILS, percent, days, units', async () => {
    mockApi()
    await renderDecisions()
    await screen.findByText(he.decisions.type.profit)
    expect(valueOf(he.decisions.numbers.profit_per_unit)).toContain('14.15')
    expect(valueOf(he.decisions.numbers.profit_per_unit)).toContain('₪')
    expect(valueOf(he.decisions.numbers.profit_per_unit)).not.toContain('14.155')
    expect(valueOf(he.decisions.numbers.price_without_vat)).toContain('99.15')
    // Exact text: Hebrew puts ₪ after the number, with invisible RTL marks (U+200F).
    expect(valueOf(he.decisions.numbers.price_with_vat)).toBe('\u200f117.00\u00a0\u200f₪')
    expect(valueOf(he.decisions.numbers.cost)).toContain('14.155')
    expect(valueOf('weird_name')).toBe('0.5%')
    expect(valueOf(he.decisions.numbers.days_of_cover)).toBe('4')
    expect(valueOf(he.decisions.numbers.order_quantity)).toBe('66')
  })

  it('uses the Arabic locale for formatting', async () => {
    mockApi()
    await renderDecisions()
    await screen.findByText(he.decisions.type.profit)
    await act(() => i18n.changeLanguage('ar'))
    // Arabic labels, and the 4 days / 66 units still show their own digits.
    expect(valueOf(ar.decisions.numbers.order_quantity)).toMatch(/66|٦٦/)
    expect(valueOf(ar.decisions.numbers.profit_per_unit)).toMatch(/14[.,٫]15|١٤[.,٫]١٥/)
  })

  it('falls back to the raw name when a number has no translation', async () => {
    mockApi()
    await renderDecisions()
    expect(await screen.findByText('weird_name')).toBeInTheDocument()
  })

  it('approve calls POST .../approve and shows the new status', async () => {
    const fn = mockApi()
    await renderDecisions()
    fireEvent.click(await screen.findByRole('button', { name: he.decisions.approve }))
    expect(await screen.findByText(he.decisions.status.approved)).toBeInTheDocument()
    expect(fn).toHaveBeenCalledWith('/api/stores/s1/decisions/d1/approve', { method: 'POST' })
    expect(screen.queryByRole('button', { name: he.decisions.approve })).not.toBeInTheDocument()
  })

  it('reject calls POST .../reject and shows the new status', async () => {
    const fn = mockApi({ post: () => json(decision({ status: 'rejected' })) })
    await renderDecisions()
    fireEvent.click(await screen.findByRole('button', { name: he.decisions.reject }))
    expect(await screen.findByText(he.decisions.status.rejected)).toBeInTheDocument()
    expect(fn).toHaveBeenCalledWith('/api/stores/s1/decisions/d1/reject', { method: 'POST' })
  })

  it('on 409 shows the message and reloads the list: the card shows the real status', async () => {
    let listCalls = 0
    const fn = loggedIn((url: string, init?: RequestInit) => {
      if (init?.method === 'POST') return json({ detail: 'decision_already_decided' }, 409)
      if (url === '/api/stores') return json([STORE])
      listCalls += 1
      // First load: pending. After the 409 we reload: someone already approved it.
      return json([decision(listCalls === 1 ? {} : { status: 'approved', decided_at: '2026-12-02T00:00:00Z' })])
    })
    vi.stubGlobal('fetch', fn)
    await renderDecisions()
    fireEvent.click(await screen.findByRole('button', { name: he.decisions.approve }))
    expect(await screen.findByText(he.decisions.status.approved)).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(he.decisions.errors.decision_already_decided)
    expect(screen.queryByRole('button', { name: he.decisions.approve })).not.toBeInTheDocument()
    expect(listCalls).toBe(2)
  })

  it('shows a generic message when the network fails', async () => {
    vi.stubGlobal('fetch', loggedIn(() => Promise.reject(new Error('down'))))
    await renderDecisions()
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(he.decisions.errors.network))
  })

  it('shows "no store" when the account has no store', async () => {
    mockApi({ stores: [] })
    await renderDecisions()
    expect(await screen.findByText(he.decisions.noStore)).toBeInTheDocument()
  })

  // Two stores; each store's list has one decision of a different type.
  const STORE_2 = { ...STORE, id: 's2', platform_store_id: 'y', name: 'Second store' }
  function mockTwoStores() {
    const fn = loggedIn((url: string) => {
      if (url === '/api/stores') return json([STORE, STORE_2])
      if (url.startsWith('/api/stores/s2/')) return json([decision({ id: 'd2', type: 'reorder' })])
      return json([decision()])
    })
    vi.stubGlobal('fetch', fn)
    return fn
  }

  it('?store=<id> opens that store when the account has it', async () => {
    window.history.replaceState(null, '', '/?store=s2')
    const fn = mockTwoStores()
    await renderDecisions()
    expect(await screen.findByText(he.decisions.type.reorder)).toBeInTheDocument()
    expect(screen.queryByText(he.decisions.type.profit)).not.toBeInTheDocument()
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s2/decisions')
  })

  it('an unknown ?store= falls back to the first store', async () => {
    window.history.replaceState(null, '', '/?store=not-mine')
    const fn = mockTwoStores()
    await renderDecisions()
    expect(await screen.findByText(he.decisions.type.profit)).toBeInTheDocument()
    const urls = fn.mock.calls.map((c) => c[0])
    expect(urls).toContain('/api/stores/s1/decisions')
    expect(urls).not.toContain('/api/stores/not-mine/decisions')
  })

  // M-2.3: a type 2 decision as the nightly profit job sends it (numbers in the API's order).
  function lossDecision(over: object = {}) {
    return decision({
      id: 'd3',
      product_id: 'p1',
      product_title: 'מטריה כחולה',
      reason: 'loss',
      numbers: [
        { name: 'units_sold', value: '4', unit: 'units' },
        { name: 'revenue', value: '167.80', unit: 'ILS' },
        { name: 'total_cost', value: '180.00', unit: 'ILS' },
        { name: 'profit', value: '-12.20', unit: 'ILS' },
        { name: 'margin', value: '-7.3', unit: 'percent' },
        { name: 'period_days', value: '30', unit: 'days' },
      ],
      explanation: 'המוצר נמכר ב-30 הימים האחרונים בהפסד של 12.20 ₪.',
      ...over,
    })
  }

  it('shows a "sold at a loss" decision: product, reason in words, labelled numbers, explanation', async () => {
    mockApi({ list: [lossDecision()] })
    await renderDecisions()
    expect(await screen.findByText('מטריה כחולה')).toBeInTheDocument()
    // Still one heading per card: the type.
    expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(1)
    expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent(he.decisions.type.profit)
    expect(screen.getByText(he.decisions.reason.loss)).toBeInTheDocument()
    expect(valueOf(he.decisions.numbers.units_sold)).toBe('4')
    expect(valueOf(he.decisions.numbers.revenue)).toContain('167.80')
    expect(valueOf(he.decisions.numbers.total_cost)).toContain('180.00')
    // The minus sign stays (Intl may put an invisible direction mark before it).
    expect(valueOf(he.decisions.numbers.profit)).toMatch(/-[\u200e\u200f]?12\.20/)
    expect(valueOf(he.decisions.numbers.profit)).toContain('₪')
    expect(valueOf(he.decisions.numbers.margin)).toMatch(/-[\u200e\u200f]?7\.3%/)
    expect(valueOf(he.decisions.numbers.period_days)).toBe('30')
    expect(screen.getByText('המוצר נמכר ב-30 הימים האחרונים בהפסד של 12.20 ₪.')).toBeInTheDocument()
  })

  it('shows a "thin margin" decision with its limit', async () => {
    const thin = lossDecision({
      reason: 'thin_margin',
      numbers: [
        { name: 'profit', value: '5.00', unit: 'ILS' },
        { name: 'margin', value: '4.8', unit: 'percent' },
        { name: 'thin_margin', value: '10', unit: 'percent' },
      ],
    })
    mockApi({ list: [thin] })
    await renderDecisions()
    expect(await screen.findByText(he.decisions.reason.thin_margin)).toBeInTheDocument()
    expect(screen.queryByText(he.decisions.reason.loss)).not.toBeInTheDocument()
    expect(valueOf(he.decisions.numbers.thin_margin)).toBe('10%')
  })

  it('shows no explanation when it is null (it failed the number check)', async () => {
    mockApi({ list: [lossDecision({ explanation: null })] })
    await renderDecisions()
    const card = (await screen.findByText('מטריה כחולה')).closest('article')!
    // Only the product title is a <p> in the card: no explanation paragraph, no error.
    expect(Array.from(card.querySelectorAll('p')).map((p) => p.textContent)).toEqual(['מטריה כחולה'])
  })

  it('an unknown reason shows its raw code and does not crash', async () => {
    mockApi({ list: [lossDecision({ reason: 'something_new' })] })
    await renderDecisions()
    expect(await screen.findByText('something_new')).toBeInTheDocument()
    expect(screen.getByText('מטריה כחולה')).toBeInTheDocument()
  })

  it('a decision without product or reason renders as before', async () => {
    mockApi()
    await renderDecisions()
    const card = (await screen.findByText(he.decisions.type.profit)).closest('article')!
    expect(card.querySelectorAll('p')).toHaveLength(0)
    expect(screen.queryByText(he.decisions.reason.loss)).not.toBeInTheDocument()
    expect(screen.queryByText(he.decisions.reason.thin_margin)).not.toBeInTheDocument()
  })
})
