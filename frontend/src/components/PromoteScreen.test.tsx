import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import ar from '../i18n/locales/ar.json'
import en from '../i18n/locales/en.json'
import he from '../i18n/locales/he.json'
import { PromoteScreen } from './PromoteScreen'

const STORE = { id: 's1', platform: 'demo', platform_store_id: 'x', name: 'Store', created_at: '' }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

const CANDIDATE = {
  id: 'd1',
  type: 'promote',
  product_id: 'p1',
  product_title: 'Water bottle',
  reason: 'promote',
  variant_id: null,
  variant_title: null,
  related_product_id: null,
  related_product_title: null,
  season_unknown: false,
  numbers: [
    { name: 'profit_per_unit', value: '30.00', unit: 'ILS' },
    { name: 'margin', value: '60.0', unit: 'percent' },
    { name: 'units_in_stock', value: '70', unit: 'units' },
    { name: 'days_of_cover', value: '40.0', unit: 'days' },
    { name: 'units_sold_30d', value: '54', unit: 'units' },
  ],
  explanation: 'Explained.',
  confidence: 'medium',
  status: 'pending',
  created_at: '',
  decided_at: null,
  action: null,
}
const OTHER = { ...CANDIDATE, id: 'd2', type: 'reorder', product_title: 'Charger' }

// Intent §6: 100 / 40 = 2.5 -> 3 extra sales, profit from the 4th.
const BREAK_EVEN = {
  product_id: 'p1',
  variant_id: 'v1',
  variant_title: 'Default Title',
  budget: '100.00',
  price_with_vat: '118.00',
  price_without_vat: '100.00',
  cost: '60.00',
  profit_per_unit: '40.00',
  units_needed: 3,
  exact_ratio: '2.50',
  profit_starts_at_unit: 4,
  can_promise: false,
}

const PERIOD = {
  id: 'a1',
  product_id: 'p1',
  product_title: 'Water bottle',
  starts_on: '2026-12-11',
  ends_on: '2026-12-20',
  budget: '150.00',
  note_code: 'instagram',
  still_running: false,
  created_at: '',
}

const COMPARISON = {
  ad_period: PERIOD,
  before: {
    first: '2026-12-01',
    last: '2026-12-10',
    days: 10,
    usable_days: 10,
    unusable_days: 0,
    units_per_day: '2.00',
    net_sales_per_day: '40.00',
  },
  during: {
    first: '2026-12-11',
    last: '2026-12-20',
    days: 10,
    usable_days: 7,
    unusable_days: 3,
    units_per_day: '3.00',
    net_sales_per_day: '60.00',
  },
  difference: { units_per_day: '1.00', units_percent: '50.0', net_sales_per_day: '20.00', net_sales_percent: '50.0' },
  can_promise: false,
}

type Answer = () => Response
let answers: Record<string, Answer>
let posts: { url: string; body: unknown }[]
let periods: unknown[]

beforeEach(async () => {
  posts = []
  periods = []
  answers = {
    'POST /api/stores/s1/promote/break-even': () => json(BREAK_EVEN),
    'POST /api/stores/s1/promote/ad-text': () =>
      json({ product_id: 'p1', text: 'Water bottle, now 59.00 ₪.', missing: ['photos'], can_promise: false }),
    'POST /api/stores/s1/promote/ad-periods': () => json(PERIOD, 201),
    'GET /api/stores/s1/promote/ad-periods/a1/compare': () => json(COMPARISON),
    'DELETE /api/stores/s1/promote/ad-periods/a1': () => new Response(null, { status: 204 }),
  }
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (init?.body) posts.push({ url, body: JSON.parse(init.body as string) })
      if (url === '/api/stores') return Promise.resolve(json([STORE]))
      if (url === '/api/stores/s1/decisions') return Promise.resolve(json([CANDIDATE, OTHER]))
      if (url === '/api/stores/s1/promote/products')
        return Promise.resolve(
          json([
            { product_id: 'p1', title: 'Water bottle', variants: [{ variant_id: 'v1', title: 'Default Title', price: '59.00' }] },
            {
              product_id: 'p2',
              title: 'Shirt',
              variants: [
                { variant_id: 'vl', title: 'L', price: '117.00' },
                { variant_id: 'vs', title: 'S', price: '99.00' },
              ],
            },
          ]),
        )
      if (url === '/api/stores/s1/promote/ad-periods' && method === 'GET') return Promise.resolve(json(periods))
      const answer = answers[`${method} ${url}`]
      return Promise.resolve(answer ? answer() : json({ detail: 'unknown' }, 500))
    }),
  )
  await act(() => i18n.changeLanguage('en'))
})
afterEach(() => vi.unstubAllGlobals())

const p = en.promote

describe('PromoteScreen', () => {
  it('lists only the pending promote decisions, with their numbers', async () => {
    render(<PromoteScreen />)
    expect(await screen.findByText('Water bottle', { selector: 'p' })).toBeInTheDocument()
    expect(screen.queryByText('Charger')).not.toBeInTheDocument()
    expect(screen.getByText(en.decisions.numbers.units_sold_30d)).toBeInTheDocument()
    expect(screen.getByText('₪30.00')).toBeInTheDocument()
  })

  it('shows "we can\'t promise" before and after a break-even, and the intent example', async () => {
    render(<PromoteScreen />)
    expect(await screen.findByText(p.cannotPromise)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(p.breakEven.budget), { target: { value: '100' } })
    fireEvent.click(screen.getByRole('button', { name: p.breakEven.calculate }))
    expect(await screen.findByText('3')).toBeInTheDocument()
    expect(screen.getByText(p.breakEven.profitFrom.replace('{{unit}}', '4'))).toBeInTheDocument()
    expect(screen.getByText('₪100.00 ÷ ₪40.00 = 2.50')).toBeInTheDocument()
    expect(screen.getByText(p.cannotPromise)).toBeInTheDocument()
    expect(posts).toContainEqual({ url: '/api/stores/s1/promote/break-even', body: { product_id: 'p1', budget: '100' } })
  })

  it('asks for a variant when the sizes differ, and sends the chosen one', async () => {
    answers['POST /api/stores/s1/promote/break-even'] = () => json({ detail: 'choose_variant' }, 409)
    render(<PromoteScreen />)
    expect(screen.queryByLabelText(p.breakEven.variant)).not.toBeInTheDocument() // one variant
    fireEvent.change(await screen.findByLabelText(p.product, { selector: '#be-product' }), { target: { value: 'p2' } })
    fireEvent.change(screen.getByLabelText(p.breakEven.budget), { target: { value: '100' } })
    fireEvent.click(screen.getByRole('button', { name: p.breakEven.calculate }))
    expect(await screen.findByRole('alert')).toHaveTextContent(p.errors.choose_variant)

    // S: 99.00 -> 83.90 - 50 = 33.90 -> 100 / 33.90 = 2.95 -> 3 sales
    answers['POST /api/stores/s1/promote/break-even'] = () =>
      json({ ...BREAK_EVEN, product_id: 'p2', variant_id: 'vs', variant_title: 'S', profit_per_unit: '33.90', exact_ratio: '2.95' })
    fireEvent.change(screen.getByLabelText(p.breakEven.variant), { target: { value: 'vs' } })
    fireEvent.click(screen.getByRole('button', { name: p.breakEven.calculate }))
    expect(await screen.findByText('Shirt (S)')).toBeInTheDocument()
    expect(posts).toContainEqual({
      url: '/api/stores/s1/promote/break-even',
      body: { product_id: 'p2', variant_id: 'vs', budget: '100' },
    })
    // Changing the budget clears the old result: it never reads as another question's.
    fireEvent.change(screen.getByLabelText(p.breakEven.budget), { target: { value: '200' } })
    expect(screen.queryByText('Shirt (S)')).not.toBeInTheDocument()
    expect(screen.getByText(p.cannotPromise)).toBeInTheDocument()
  })

  it('translates a refused budget and a missing cost', async () => {
    answers['POST /api/stores/s1/promote/break-even'] = () => json({ detail: 'budget_not_positive' }, 422)
    render(<PromoteScreen />)
    fireEvent.change(await screen.findByLabelText(p.breakEven.budget), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: p.breakEven.calculate }))
    expect(await screen.findByRole('alert')).toHaveTextContent(p.errors.budget_not_positive)

    answers['POST /api/stores/s1/promote/break-even'] = () => json({ detail: 'cost_missing' }, 409)
    fireEvent.click(screen.getByRole('button', { name: p.breakEven.calculate }))
    expect(await screen.findByText(p.errors.cost_missing)).toBeInTheDocument()
  })

  it('writes an ad text and says photos are missing; a refused text is explained', async () => {
    render(<PromoteScreen />)
    fireEvent.click(await screen.findByRole('button', { name: p.adText.write }))
    expect(await screen.findByText('Water bottle, now 59.00 ₪.')).toBeInTheDocument()
    expect(screen.getByText(p.adText.noPhotos)).toBeInTheDocument()

    answers['POST /api/stores/s1/promote/ad-text'] = () => json({ detail: 'ad_text_refused' }, 422)
    fireEvent.click(screen.getByRole('button', { name: p.adText.write }))
    expect(await screen.findByRole('alert')).toHaveTextContent(p.errors.ad_text_refused)
  })

  it('marks an ad, compares before and during with the left-out days, and deletes it', async () => {
    render(<PromoteScreen />)
    expect(await screen.findByText(p.periods.empty)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(p.product, { selector: '#ad-product' }), { target: { value: 'p1' } })
    fireEvent.change(screen.getByLabelText(p.periods.startsOn), { target: { value: '2026-12-11' } })
    fireEvent.change(screen.getByLabelText(p.periods.endsOn), { target: { value: '2026-12-20' } })
    fireEvent.change(screen.getByLabelText(p.periods.budget), { target: { value: '150' } })
    fireEvent.change(screen.getByLabelText(p.periods.where), { target: { value: 'instagram' } })
    fireEvent.click(screen.getByRole('button', { name: p.periods.mark }))
    expect(await screen.findByRole('button', { name: p.periods.compare })).toBeInTheDocument()
    expect(posts).toContainEqual({
      url: '/api/stores/s1/promote/ad-periods',
      body: { product_id: 'p1', starts_on: '2026-12-11', ends_on: '2026-12-20', budget: '150', note_code: 'instagram' },
    })

    fireEvent.click(screen.getByRole('button', { name: p.periods.compare }))
    const table = await screen.findByRole('table')
    const units = within(table).getByRole('row', { name: new RegExp(p.compare.rows.unitsPerDay) })
    expect(units).toHaveTextContent('2.00')
    expect(units).toHaveTextContent('3.00')
    expect(units).toHaveTextContent('+1.00 (+50.0%)')
    expect(screen.getByText(p.compare.leftOut.replace('{{days}}', '3'))).toBeInTheDocument()
    expect(screen.getByText(p.compare.notCause)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: p.periods.delete }))
    expect(await screen.findByText(p.periods.empty)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('shows fake ad spend with a "fake data" badge on every row, and nothing when ads are off', async () => {
    periods = [PERIOD]
    const campaign = { impressions: 2000, clicks: 40, results: 4, is_fake: true }
    answers['GET /api/stores/s1/promote/ad-periods/a1/compare'] = () =>
      json({
        ...COMPARISON,
        ads: {
          is_fake: true,
          days: 10,
          days_with_data: 8,
          campaigns: [
            { ...campaign, campaign_id: 'c1', campaign_name: 'FAKE campaign 1', spend: '20.20' },
            { ...campaign, campaign_id: 'c2', campaign_name: 'FAKE campaign 2', spend: '31.00' },
          ],
        },
      })
    render(<PromoteScreen />)
    fireEvent.click(await screen.findByRole('button', { name: p.periods.compare }))
    expect(await screen.findByText('₪20.20')).toBeInTheDocument()
    expect(screen.getByText('₪31.00')).toBeInTheDocument()
    expect(screen.getAllByText(p.ads.fake)).toHaveLength(2)
    expect(screen.getByText(p.ads.partial.replace('{{have}}', '8').replace('{{days}}', '10'))).toBeInTheDocument()

    answers['GET /api/stores/s1/promote/ad-periods/a1/compare'] = () => json({ ...COMPARISON, ads: null })
    fireEvent.click(screen.getByRole('button', { name: p.periods.compare }))
    await screen.findByText(p.compare.notCause)
    await vi.waitFor(() => expect(screen.queryByText(p.ads.title)).not.toBeInTheDocument())
  })

  it('has the ad and cost-rise texts in all three languages', () => {
    for (const locale of [he, ar, en]) {
      expect(locale.promote.ads.fake).toBeTruthy()
      expect(locale.decisions.reason.cost_rise).toBeTruthy()
      for (const name of ['old_cost', 'new_cost', 'rise_percent'] as const) {
        expect(locale.decisions.numbers[name]).toBeTruthy()
      }
    }
  })

  it('does not send an ad without dates', async () => {
    render(<PromoteScreen />)
    fireEvent.change(await screen.findByLabelText(p.product, { selector: '#ad-product' }), { target: { value: 'p1' } })
    fireEvent.click(screen.getByRole('button', { name: p.periods.mark }))
    expect(await screen.findByRole('alert')).toHaveTextContent(p.errors.dates_required)
    expect(posts.filter((x) => x.url.endsWith('/ad-periods'))).toEqual([])
  })

  it('has every promote text in Hebrew and Arabic too, and labels the new number and reason', () => {
    const keys = (o: object, prefix = ''): string[] =>
      Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? keys(v, `${prefix}${k}.`) : [`${prefix}${k}`]))
    expect(keys(he.promote).sort()).toEqual(keys(en.promote).sort())
    expect(keys(ar.promote).sort()).toEqual(keys(en.promote).sort())
    for (const locale of [he, ar, en]) {
      expect(locale.decisions.numbers.units_sold_30d).toBeTruthy()
      expect(locale.decisions.reason.promote).toBeTruthy()
      expect(locale.nav.promote).toBeTruthy()
    }
  })
})
