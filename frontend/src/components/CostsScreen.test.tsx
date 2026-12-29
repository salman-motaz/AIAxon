import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'
import type { CostsList, ShippingCost, VariantCost } from '@/api/costs'
import { CostsScreen } from '@/components/CostsScreen'
import i18n from '@/i18n'
import ar from '@/i18n/locales/ar.json'
import he from '@/i18n/locales/he.json'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Demo store', created_at: '2026-01-01T00:00:00Z' }
const ACCOUNT = { id: 'a1', email: 'owner@example.com', display_name: null }

function variant(over: Partial<VariantCost> & { variant_id: string }): VariantCost {
  return {
    product_id: 'p1',
    product_title: 'מטריה',
    variant_title: 'Default Title',
    sku: null,
    product_status: 'ACTIVE',
    cost: null,
    source: null,
    since: null,
    entered_at: null,
    ...over,
  }
}

// Three variants, shaped like the API contract: two without a cost, one from Shopify.
function costs(over: Partial<CostsList> = {}): CostsList {
  return {
    currency: 'ILS',
    timezone: 'Asia/Jerusalem',
    counts: { variants: 3, with_cost: 1, missing: 2 },
    variants: [
      variant({ variant_id: 'v1', sku: 'UMB-1' }),
      variant({
        variant_id: 'v2',
        product_id: 'p2',
        product_title: 'כובע',
        variant_title: 'אדום',
        sku: 'HAT-R',
        cost: '20.00',
        source: 'store',
        entered_at: '2026-12-01T10:00:00Z',
      }),
      variant({ variant_id: 'v3', product_id: 'p2', product_title: 'כובע', variant_title: 'כחול', sku: 'HAT-B' }),
    ],
    ...over,
  }
}

// The delivery cost (M-2.4): not entered yet, unless a test says otherwise.
function shipping(over: Partial<ShippingCost> = {}): ShippingCost {
  return { currency: 'ILS', timezone: 'Asia/Jerusalem', cost: null, since: null, history: [], ...over }
}

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

type Handler = (url: string, init?: RequestInit) => Promise<Response> | undefined

// Fake API: login, the store list, the costs list; `extra` answers anything else first.
function mockApi(extra: Handler = () => undefined) {
  const fn = vi.fn((url: string, init?: RequestInit) => {
    const answer = extra(url, init)
    if (answer) return answer
    if (url === '/api/auth/me') return json(ACCOUNT)
    if (url === '/api/stores') return json([STORE])
    if (url === '/api/stores/s1/costs') return json(costs())
    if (url === '/api/stores/s1/shipping-cost') return json(shipping())
    // The statistics screen opens first in <App />: keep it loading. A wrong answer
    // here would make it fail and unmount the app in the middle of a test.
    if (url.includes('/stats')) return new Promise<Response>(() => {})
    return json([]) // decisions, members
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

// The requests made with a given method, as [url, init].
function calls(fn: ReturnType<typeof mockApi>, method: string) {
  return fn.mock.calls.filter((c) => c[1]?.method === method)
}

const fill = (text: string, values: Record<string, string>) =>
  Object.entries(values).reduce((s, [k, v]) => s.replace(`{{${k}}}`, v), text)

const costInput = (name: string) => screen.getByRole('textbox', { name: fill(he.costs.costFor, { name }) })

beforeEach(async () => {
  localStorage.clear()
  sessionStorage.clear()
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  vi.unstubAllGlobals()
})

describe('purchase costs screen', () => {
  it('is the tab right after profit', async () => {
    mockApi()
    render(<App />)
    const nav = await screen.findByRole('navigation', { name: he.nav.label })
    const names = within(nav)
      .getAllByRole('button')
      .map((b) => b.textContent)
    expect(names.slice(0, 4)).toEqual([he.nav.stats, he.nav.decisions, he.nav.profit, he.nav.costs])
    fireEvent.click(within(nav).getByRole('button', { name: he.nav.costs }))
    expect(await screen.findByRole('heading', { name: he.costs.title })).toBeInTheDocument()
  })

  it('marks variants without a cost in words, and counts them', async () => {
    mockApi()
    render(<CostsScreen />)
    const markers = await screen.findAllByText(he.costs.missing)
    expect(markers).toHaveLength(2)
    expect(markers[0].closest('tr')).toHaveTextContent('מטריה')
    expect(markers[1].closest('tr')).toHaveTextContent('כובע – כחול')
    expect(screen.getByText(fill(he.costs.missingCount, { missing: '2', total: '3' }))).toBeInTheDocument()
    // The Shopify cost: its source and "from the start"; "Default Title" is not shown.
    const row = screen.getByText('כובע – אדום').closest('tr')!
    expect(row).toHaveTextContent(he.costs.source.store)
    expect(row).toHaveTextContent(he.costs.fromStart)
    expect(costInput('כובע – אדום')).toHaveValue('20.00')
    expect(screen.queryByText(/Default Title/)).not.toBeInTheDocument()
  })

  it('shows only the variants without a cost when asked', async () => {
    mockApi()
    render(<CostsScreen />)
    const toggle = await screen.findByRole('button', { name: he.costs.onlyMissing })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByText('HAT-R')).toBeInTheDocument()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText('HAT-R')).not.toBeInTheDocument()
    expect(screen.getByText('UMB-1')).toBeInTheDocument()
    expect(screen.getByText('HAT-B')).toBeInTheDocument()
  })

  it('saves only the changed rows, with the costs as typed text, in one request', async () => {
    let saved = false
    const fn = mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT') {
        saved = true
        return json({ saved: 1, unchanged: 0 })
      }
      if (url === '/api/stores/s1/costs' && saved) {
        const after = costs()
        after.variants[0] = { ...after.variants[0], cost: '85.50', source: 'manual' }
        return json({ ...after, counts: { variants: 3, with_cost: 2, missing: 1 } })
      }
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: ' 85.50 ' } })
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))

    expect(await screen.findByRole('status')).toHaveTextContent(fill(he.costs.saved, { saved: '1', unchanged: '0' }))
    const puts = calls(fn, 'PUT')
    expect(puts).toHaveLength(1)
    expect(JSON.parse(puts[0][1]!.body as string)).toEqual({ costs: [{ variant_id: 'v1', cost: '85.50' }] })
    // The list is loaded again: one variant is still missing.
    expect(await screen.findByText(fill(he.costs.missingCount, { missing: '1', total: '3' }))).toBeInTheDocument()
    expect(screen.getAllByText(he.costs.missing)).toHaveLength(1)
    expect(costInput('מטריה')).toHaveValue('85.50')
  })

  it('moves to the next cost on Enter, and does not save on the last row', async () => {
    const fn = mockApi()
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    costInput('מטריה').focus()
    fireEvent.keyDown(costInput('מטריה'), { key: 'Enter' })
    expect(costInput('כובע – אדום')).toHaveFocus()
    fireEvent.keyDown(costInput('כובע – אדום'), { key: 'Enter' })
    expect(costInput('כובע – כחול')).toHaveFocus()
    fireEvent.change(costInput('כובע – כחול'), { target: { value: '12' } })
    fireEvent.keyDown(costInput('כובע – כחול'), { key: 'Enter' })
    expect(costInput('כובע – כחול')).toHaveFocus()
    expect(calls(fn, 'PUT')).toHaveLength(0)
  })

  it('checks the typed cost before sending', async () => {
    const fn = mockApi()
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: '1.234' } })
    fireEvent.change(costInput('כובע – כחול'), { target: { value: '12,5,0' } }) // two commas: not guessed
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    expect(screen.getByText(he.costs.errors.too_many_decimals).closest('tr')).toHaveTextContent('מטריה')
    expect(screen.getByText(he.costs.errors.invalid).closest('tr')).toHaveTextContent('כובע – כחול')
    expect(costInput('מטריה')).toHaveAttribute('aria-invalid', 'true')
    // Never silent: one alert with the count, and the first bad row gets the focus.
    expect(screen.getByRole('alert')).toHaveTextContent(fill(he.costs.rowErrors_two, { n: '2' }))
    expect(costInput('מטריה')).toHaveFocus()
    expect(calls(fn, 'PUT')).toHaveLength(0)
  })

  it('sends Arabic and Persian digits, "٫" and a single "," as a plain decimal', async () => {
    const fn = mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT') return json({ saved: 2, unchanged: 0 })
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: ' ٨٥٫٥ ' } })
    fireEvent.change(costInput('כובע – כחול'), { target: { value: '۱۲,۵۰' } })
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    await screen.findByRole('status')
    expect(JSON.parse(calls(fn, 'PUT')[0][1]!.body as string)).toEqual({
      costs: [
        { variant_id: 'v1', cost: '85.5' },
        { variant_id: 'v3', cost: '12.50' },
      ],
    })
  })

  it('turns "Only missing" off when a bad row is hidden by it', async () => {
    mockApi()
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('כובע – אדום'), { target: { value: 'abc' } }) // has a cost: hidden by the filter
    const toggle = screen.getByRole('button', { name: he.costs.onlyMissing })
    fireEvent.click(toggle)
    expect(screen.queryByText('HAT-R')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByText(he.costs.errors.invalid).closest('tr')).toHaveTextContent('HAT-R')
    await waitFor(() => expect(costInput('כובע – אדום')).toHaveFocus())
    expect(screen.getByRole('alert')).toHaveTextContent(fill(he.costs.rowErrors_one, { n: '1' }))
  })

  it('keeps unsaved typing when the screen is opened again, and warns before leaving', async () => {
    mockApi()
    const first = render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: '10' } })
    const leave = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(leave)
    expect(leave.defaultPrevented).toBe(true)
    first.unmount()

    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    expect(costInput('מטריה')).toHaveValue('10')
    expect(costInput('כובע – אדום')).toHaveValue('20.00') // only the changed value was kept
    expect(JSON.parse(sessionStorage.getItem('aiaxon.costDrafts.s1')!)).toEqual({ v1: '10' })
  })

  it('forgets kept typing once it is saved, and does not warn any more', async () => {
    sessionStorage.setItem('aiaxon.costDrafts.s1', JSON.stringify({ v1: '10' }))
    let saved = false
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT') {
        saved = true
        return json({ saved: 1, unchanged: 0 })
      }
      if (url === '/api/stores/s1/costs' && saved) {
        const after = costs()
        after.variants[0] = { ...after.variants[0], cost: '10.00', source: 'manual' }
        return json(after)
      }
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    expect(costInput('מטריה')).toHaveValue('10')
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    await waitFor(() => expect(costInput('מטריה')).toHaveValue('10.00'))
    expect(sessionStorage.getItem('aiaxon.costDrafts.s1')).toBeNull()
    const leave = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(leave)
    expect(leave.defaultPrevented).toBe(false)
  })

  it('makes the inputs read-only while saving', async () => {
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT') return new Promise<Response>(() => {}) // never answers
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    await waitFor(() => expect(costInput('מטריה')).toHaveAttribute('readonly'))
  })

  it('says it saved even when loading the list again fails', async () => {
    let saved = false
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT') {
        saved = true
        return json({ saved: 1, unchanged: 0 })
      }
      if (url === '/api/stores/s1/costs' && saved) return Promise.reject(new TypeError('offline'))
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    expect(await screen.findByRole('status')).toHaveTextContent(fill(he.costs.saved, { saved: '1', unchanged: '0' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      fill(he.costs.reloadFailed, { error: he.costs.errors.network }),
    )
  })

  it('uses the Arabic plural form for the missing count', async () => {
    await act(() => i18n.changeLanguage('ar'))
    const many = costs({ counts: { variants: 20, with_cost: 9, missing: 11 } })
    mockApi((url) => (url === '/api/stores/s1/costs' ? json(many) : undefined))
    render(<CostsScreen />)
    expect(
      await screen.findByText(fill(ar.costs.missingCount_many, { missing: new Intl.NumberFormat('ar').format(11), total: new Intl.NumberFormat('ar').format(20) })),
    ).toBeInTheDocument()
    expect(ar.costs.missingCount_many).toContain('متغيّرًا')
  })

  it('shows the errors the server found on each row', async () => {
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT')
        return json({ detail: { errors: [{ variant_id: 'v3', code: 'not_found' }] } }, 422)
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: '10' } })
    fireEvent.change(costInput('כובע – כחול'), { target: { value: '12' } })
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    expect(await screen.findByText(he.costs.errors.not_found)).toBeInTheDocument()
    expect(screen.getByText(he.costs.errors.not_found).closest('tr')).toHaveTextContent('כובע – כחול')
    expect(screen.getByRole('alert')).toHaveTextContent(fill(he.costs.rowErrors_one, { n: '1' }))
    // Fixing the row clears its error, and the general alert goes with it.
    fireEvent.change(costInput('כובע – כחול'), { target: { value: '13' } })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it("shows a validation error in pydantic's shape as one general error", async () => {
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs' && init?.method === 'PUT')
        return json({ detail: [{ type: 'string_too_long', loc: ['body', 'costs', 0, 'cost'], msg: 'x' }] }, 422)
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.change(costInput('מטריה'), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: he.costs.save }))
    expect(await screen.findByRole('alert')).toHaveTextContent(he.costs.errors.unknown)
  })

  it('uploads a CSV file as the request body and reports what was saved', async () => {
    const fn = mockApi((url, init) => {
      if (url === '/api/stores/s1/costs/csv' && init?.method === 'POST')
        return json({ saved: 2, unchanged: 1, skipped: 4 })
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    expect(screen.getByRole('link', { name: he.costs.downloadTemplate })).toHaveAttribute(
      'href',
      '/api/stores/s1/costs/template.csv',
    )
    const file = new File(['variant_id,cost\nv1,10\n'], 'costs.csv', { type: 'text/csv' })
    fireEvent.change(screen.getByLabelText(he.costs.uploadCsv), { target: { files: [file] } })
    expect(await screen.findByRole('status')).toHaveTextContent(
      fill(he.costs.csvSaved, { saved: '2', unchanged: '1', skipped: '4' }),
    )
    const [post] = calls(fn, 'POST')
    expect(post[1]!.body).toBe(file)
    expect((post[1]!.headers as Record<string, string>)['Content-Type']).toBe('text/csv')
    // The list is loaded again after the upload.
    await waitFor(() => expect(fn.mock.calls.filter((c) => c[0] === '/api/stores/s1/costs')).toHaveLength(2))
  })

  it('lists the CSV errors by line, and whole-file errors without a line', async () => {
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs/csv' && init?.method === 'POST')
        return json(
          {
            detail: {
              errors: [
                { line: 3, code: 'negative' },
                { line: 7, code: 'sku_ambiguous' },
                { line: null, code: 'too_many_rows' },
                { line: null, code: 'invalid_file' },
              ],
            },
          },
          422,
        )
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    const file = new File(['x'], 'costs.csv', { type: 'text/csv' })
    fireEvent.change(screen.getByLabelText(he.costs.uploadCsv), { target: { files: [file] } })
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(he.costs.csvRejected)
    const items = within(alert)
      .getAllByRole('listitem')
      .map((li) => li.textContent)
    expect(items).toEqual([
      fill(he.costs.line, { line: '3', message: he.costs.errors.negative }),
      fill(he.costs.line, { line: '7', message: he.costs.errors.sku_ambiguous }),
      he.costs.errors.too_many_rows,
      he.costs.errors.invalid_file,
    ])
  })

  it('shows a too-large file as one message', async () => {
    mockApi((url, init) => {
      if (url === '/api/stores/s1/costs/csv' && init?.method === 'POST') return json({ detail: 'file_too_large' }, 413)
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    const file = new File(['x'], 'costs.csv', { type: 'text/csv' })
    fireEvent.change(screen.getByLabelText(he.costs.uploadCsv), { target: { files: [file] } })
    expect(await screen.findByRole('alert')).toHaveTextContent(he.costs.errors.file_too_large)
  })

  it("shows a variant's cost history under its row", async () => {
    const fn = mockApi((url) => {
      if (url === '/api/stores/s1/costs/v2/history')
        return json([
          { cost: '22.50', source: 'manual', valid_from: '2026-12-10T08:00:00Z', valid_to: null, entered_at: '2026-12-10T08:00:00Z' },
          { cost: '20.00', source: 'store', valid_from: null, valid_to: '2026-12-10T08:00:00Z', entered_at: '2026-12-01T10:00:00Z' },
        ])
    })
    render(<CostsScreen />)
    await screen.findAllByText(he.costs.missing)
    fireEvent.click(screen.getByRole('button', { name: fill(he.costs.historyFor, { name: 'כובע – אדום' }) }))
    // Intl's own answer for the same value (output differs a little between Node versions).
    // The text matchers turn its no-break space into a plain one, so do the same here.
    const ils = (n: number) =>
      new Intl.NumberFormat('he', { style: 'currency', currency: 'ILS', minimumFractionDigits: 2 })
        .format(n)
        .replace(/\s+/g, ' ')
    // Newest first: the typed cost (still current), then Shopify's first cost (from the start).
    expect((await screen.findByText(he.costs.current)).closest('tr')).toHaveTextContent(ils(22.5))
    expect(screen.getByText(he.costs.current).closest('tr')).toHaveTextContent(he.costs.source.manual)
    expect(screen.getByText(he.costs.fromStartShort).closest('tr')).toHaveTextContent(ils(20))
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/stores/s1/costs/v2/history')
  })

  describe('delivery cost per order', () => {
    // Like the history test above: Intl's answer, with spaces as the text matchers see them.
    const ils = (n: number) =>
      new Intl.NumberFormat('he', { style: 'currency', currency: 'ILS', minimumFractionDigits: 2 })
        .format(n)
        .replace(/\s+/g, ' ')
    const moment = (iso: string) =>
      new Intl.DateTimeFormat('he', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Jerusalem' }).format(
        new Date(iso),
      )
    const shippingInput = () => screen.getByRole('textbox', { name: fill(he.costs.shipping.label, { currency: 'ILS' }) })
    const saveShipping = () => screen.getByRole('button', { name: he.costs.shipping.save })

    it('says when no delivery cost is entered yet, and why it matters', async () => {
      mockApi()
      render(<CostsScreen />)
      expect(await screen.findByText(he.costs.shipping.none)).toBeInTheDocument()
      expect(screen.getByText(fill(he.costs.shipping.intro, { currency: 'ILS' }))).toBeInTheDocument()
      expect(shippingInput()).toHaveValue('')
    })

    it('shows the current value, since when, and the history newest first', async () => {
      const current = shipping({
        cost: '25.00',
        since: '2026-12-01T08:00:00Z',
        history: [
          { cost: '20.00', valid_from: null, valid_to: '2026-12-01T08:00:00Z', entered_at: '2026-11-01T08:00:00Z' },
          { cost: '25.00', valid_from: '2026-12-01T08:00:00Z', valid_to: null, entered_at: '2026-12-01T08:00:00Z' },
        ],
      })
      mockApi((url) => (url === '/api/stores/s1/shipping-cost' ? json(current) : undefined))
      render(<CostsScreen />)
      const text = fill(he.costs.shipping.current, {
        cost: ils(25),
        since: fill(he.costs.since, { when: moment('2026-12-01T08:00:00Z') }),
      })
      expect(await screen.findByText(text)).toBeInTheDocument()
      expect(shippingInput()).toHaveValue('25.00')
      const history = screen.getByText(he.costs.shipping.history, { selector: 'summary' }).closest('details') as HTMLElement
      const rows = within(history).getAllByRole('row').slice(1) // without the header
      expect(rows[0]).toHaveTextContent(ils(25))
      expect(rows[0]).toHaveTextContent(he.costs.current)
      expect(rows[1]).toHaveTextContent(ils(20))
      expect(rows[1]).toHaveTextContent(he.costs.fromStartShort)
    })

    it('saves the typed value as text and shows the answer', async () => {
      const saved = shipping({
        cost: '25.50',
        since: '2026-12-20T08:00:00Z',
        history: [{ cost: '25.50', valid_from: null, valid_to: null, entered_at: '2026-12-20T08:00:00Z' }],
      })
      const fn = mockApi((url, init) => {
        if (url === '/api/stores/s1/shipping-cost' && init?.method === 'PUT') return json(saved)
      })
      render(<CostsScreen />)
      await screen.findByText(he.costs.shipping.none)
      fireEvent.change(shippingInput(), { target: { value: '25,50' } })
      fireEvent.click(saveShipping())
      expect(await screen.findByText(he.costs.shipping.saved)).toBeInTheDocument()
      const put = calls(fn, 'PUT')
      expect(put).toHaveLength(1)
      expect(put[0][0]).toBe('/api/stores/s1/shipping-cost')
      expect(JSON.parse(put[0][1]?.body as string)).toEqual({ cost: '25.50' })
      expect(screen.getByText(fill(he.costs.shipping.current, {
        cost: ils(25.5),
        since: fill(he.costs.since, { when: moment('2026-12-20T08:00:00Z') }),
      }))).toBeInTheDocument()
      // Saving the delivery cost does not save the purchase costs.
      expect(calls(fn, 'PUT').filter((c) => c[0] === '/api/stores/s1/costs')).toHaveLength(0)
    })

    it('checks the value before sending', async () => {
      const fn = mockApi()
      render(<CostsScreen />)
      await screen.findByText(he.costs.shipping.none)
      fireEvent.change(shippingInput(), { target: { value: '-5' } })
      fireEvent.click(saveShipping())
      expect(await screen.findByRole('alert')).toHaveTextContent(he.costs.errors.negative)
      expect(shippingInput()).toHaveAttribute('aria-invalid', 'true')
      expect(calls(fn, 'PUT')).toHaveLength(0)
    })

    it("shows the server's error code in words", async () => {
      mockApi((url, init) => {
        if (url === '/api/stores/s1/shipping-cost' && init?.method === 'PUT')
          return json({ detail: { errors: [{ code: 'too_many_decimals' }] } }, 422) // the API's shape
      })
      render(<CostsScreen />)
      await screen.findByText(he.costs.shipping.none)
      fireEvent.change(shippingInput(), { target: { value: '25' } })
      fireEvent.click(saveShipping())
      expect(await screen.findByRole('alert')).toHaveTextContent(he.costs.errors.too_many_decimals)
      expect(screen.queryByText(he.costs.shipping.saved)).not.toBeInTheDocument()
    })

    it('keeps the costs list working when the delivery cost cannot be loaded', async () => {
      mockApi((url) => (url === '/api/stores/s1/shipping-cost' ? json({ detail: 'store_not_found' }, 404) : undefined))
      render(<CostsScreen />)
      expect(await screen.findByRole('alert')).toHaveTextContent(he.costs.errors.store_not_found)
      expect(screen.getAllByText(he.costs.missing)).toHaveLength(2)
    })
  })
})
