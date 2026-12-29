import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import en from '../i18n/locales/en.json'
import { SeasonsScreen } from './SeasonsScreen'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Store', created_at: '' }
const untagged = {
  product_type: '',
  season: null,
  status: null,
  source: null,
  suggested_season: null,
  lead_time_days: null,
  learned: null,
}
const LIST = {
  default_lead_time_days: 7,
  products: [
    {
      ...untagged,
      product_id: 'p1',
      title: 'Umbrella',
      season: 'winter',
      status: 'suggested',
      source: 'llm',
      suggested_season: 'winter',
    },
    { ...untagged, product_id: 'p2', title: 'Charger' },
  ],
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

let calls: { url: string; method: string; body: unknown }[]

beforeEach(async () => {
  calls = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/stores') return Promise.resolve(json([STORE]))
      if (!init?.method) return Promise.resolve(json(LIST))
      const body = init.body ? JSON.parse(init.body as string) : null
      calls.push({ url, method: init.method, body })
      if (url.endsWith('/suggest')) return Promise.resolve(json({ queued: true }, 202))
      if (url.endsWith('/lead-time')) return Promise.resolve(new Response(null, { status: 204 }))
      return Promise.resolve(
        json({ product_id: 'p1', season: body.season, status: 'confirmed', source: 'owner', suggested_season: 'winter' }),
      )
    }),
  )
  await act(() => i18n.changeLanguage('en'))
})
afterEach(() => vi.unstubAllGlobals())

const row = async (title: string) => (await screen.findByRole('heading', { name: title })).closest('li')!
const label = (template: string, name: string) => template.replace('{{name}}', name)

describe('SeasonsScreen', () => {
  it("shows the season learned in this store, and whether the reorder suggestions use it", async () => {
    const learned = { start_month: 11, end_month: 2, uplift: '1.80', months_of_history: 14 }
    const list = {
      ...LIST,
      products: [
        { ...LIST.products[0], learned },
        { ...LIST.products[1], season: 'winter', status: 'confirmed', source: 'owner', learned },
      ],
    }
    vi.mocked(fetch).mockImplementation((url) =>
      Promise.resolve(url === '/api/stores' ? json([STORE]) : json(list)),
    )
    render(<SeasonsScreen />)
    const text = en.seasons.learned.range
      .replace('{{uplift}}', '1.80')
      .replace('{{from}}', 'November')
      .replace('{{to}}', 'February')
      .replace('{{months}}', '14')
    const umbrella = await row('Umbrella')
    expect(umbrella).toHaveTextContent(text)
    expect(umbrella).toHaveTextContent(en.seasons.learned.notUsed) // only suggested
    expect(await row('Charger')).toHaveTextContent(en.seasons.learned.used)
  })

  it('marks a one-month season as noise, and a confirmed all_year as not used', async () => {
    const list = {
      ...LIST,
      products: [
        { ...LIST.products[0], learned: { start_month: 4, end_month: 4, uplift: '1.80', months_of_history: 24 } },
        {
          ...LIST.products[1],
          season: 'all_year',
          status: 'confirmed',
          source: 'owner',
          learned: { start_month: 12, end_month: 1, uplift: '1.55', months_of_history: 24 },
        },
      ],
    }
    vi.mocked(fetch).mockImplementation((url) =>
      Promise.resolve(url === '/api/stores' ? json([STORE]) : json(list)),
    )
    render(<SeasonsScreen />)
    const umbrella = await row('Umbrella')
    expect(umbrella).toHaveTextContent(en.seasons.learned.noise)
    expect(umbrella).toHaveTextContent(
      en.seasons.learned.single.replace('{{uplift}}', '1.80').replace('{{from}}', 'April').replace('{{months}}', '24'),
    )
    expect(await row('Charger')).toHaveTextContent(en.seasons.learned.allYear)
  })

  it('shows no learned line without a learned season', async () => {
    render(<SeasonsScreen />)
    expect(await row('Charger')).not.toHaveTextContent('×')
  })

  it('marks a suggestion as not confirmed, and confirming corrects it', async () => {
    render(<SeasonsScreen />)
    const umbrella = await row('Umbrella')
    expect(umbrella).toHaveTextContent(en.seasons.status.suggested.replace('{{season}}', en.seasons.names.winter))
    expect(await row('Charger')).toHaveTextContent(en.seasons.status.none)

    fireEvent.change(within(umbrella).getByLabelText(label(en.seasons.seasonFor, 'Umbrella')), {
      target: { value: 'all_year' },
    })
    fireEvent.click(within(umbrella).getByRole('button', { name: label(en.seasons.confirmFor, 'Umbrella') }))

    const confirmed = en.seasons.status.confirmed.replace('{{season}}', en.seasons.names.all_year)
    expect(await within(umbrella).findByText(confirmed)).toBeInTheDocument()
    expect(calls).toEqual([{ url: '/api/stores/s1/seasons/p1', method: 'PUT', body: { season: 'all_year' } }])
  })

  it('cannot confirm a product before a season is chosen', async () => {
    render(<SeasonsScreen />)
    const charger = await row('Charger')
    expect(within(charger).getByRole('button', { name: label(en.seasons.confirmFor, 'Charger') })).toBeDisabled()
  })

  it('asks for suggestions and says they take a moment', async () => {
    render(<SeasonsScreen />)
    fireEvent.click(await screen.findByRole('button', { name: en.seasons.suggest }))
    expect(await screen.findByRole('status')).toHaveTextContent(en.seasons.queued)
    expect(calls).toEqual([{ url: '/api/stores/s1/seasons/suggest', method: 'POST', body: null }])
  })

  it('saves and clears the lead time of one product', async () => {
    render(<SeasonsScreen />)
    const charger = await row('Charger')
    const input = within(charger).getByLabelText(label(en.seasons.leadTimeFor, 'Charger'))
    const button = within(charger).getByRole('button', { name: label(en.seasons.saveLeadTimeFor, 'Charger') })

    fireEvent.change(input, { target: { value: '21' } })
    fireEvent.click(button)
    // Saved: the field is editable again and there is nothing left to save.
    await vi.waitFor(() => {
      expect(input).not.toHaveAttribute('readonly')
      expect(button).toBeDisabled()
    })
    fireEvent.change(input, { target: { value: '' } })
    await act(async () => {
      fireEvent.click(button)
    })
    const url = '/api/stores/s1/products/p2/lead-time'
    expect(calls).toEqual([
      { url, method: 'PUT', body: { lead_time_days: 21 } },
      { url, method: 'DELETE', body: null },
    ])
  })
})
