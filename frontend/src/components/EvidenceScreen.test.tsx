import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import en from '../i18n/locales/en.json'
import he from '../i18n/locales/he.json'
import ar from '../i18n/locales/ar.json'
import { EvidenceScreen } from './EvidenceScreen'

const STORE = { id: 's1', platform: 'demo', platform_store_id: 'demo-1', name: 'Demo', created_at: '' }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

const none = { approved: 0, rejected: 0, pending: 0, accepted_percent: null }
// Hand numbers (phase-4.md, Task 4.3): 3 approved, 1 rejected, 1 pending -> 75% of decided.
const five = { approved: 3, rejected: 1, pending: 1, accepted_percent: '75.0' }

function usage(over: object = {}) {
  return {
    demo: false,
    types: [
      { type: 'reorder', ...five },
      { type: 'profit', ...none },
      { type: 'dead_stock', ...none },
      { type: 'promote', ...none },
    ],
    total: five,
    ...over,
  }
}
const WEEKS = [{ week: '2026-W53', starts_on: '2026-12-28', owners_approved: 1, approved: 3, rejected: 1 }]

function mockApi(decisions: unknown = usage(), weeks: unknown[] = WEEKS) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url === '/api/stores') return Promise.resolve(json([STORE]))
      if (url === '/api/stores/s1/usage/decisions') return Promise.resolve(json(decisions))
      if (url === '/api/stores/s1/usage/weekly') return Promise.resolve(json({ timezone: 'Asia/Jerusalem', weeks }))
      return Promise.resolve(json({ detail: 'unexpected' }, 500))
    }),
  )
}

const cells = (row: HTMLElement) => within(row).getAllByRole('cell').map((c) => c.textContent)
const rowOf = (table: HTMLElement, header: string) =>
  within(table).getByRole('rowheader', { name: header }).closest('tr')!

beforeEach(async () => {
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('en'))
})
afterEach(() => vi.unstubAllGlobals())

describe('EvidenceScreen', () => {
  it('shows the two tables with the numbers from the API', async () => {
    mockApi()
    render(<EvidenceScreen />)

    const byType = await screen.findByRole('table', { name: en.evidence.byType })
    expect(cells(rowOf(byType, en.decisions.type.reorder))).toEqual(['3', '1', '1', '75%'])
    // Nothing answered: a dash, never 0%.
    expect(cells(rowOf(byType, en.decisions.type.profit))).toEqual(['0', '0', '0', '—'])
    expect(cells(rowOf(byType, en.evidence.total))).toEqual(['3', '1', '1', '75%'])

    const byWeek = screen.getByRole('table', { name: en.evidence.byWeek })
    expect(cells(rowOf(byWeek, 'Dec 28, 2026'))).toEqual(['1', '3', '1'])
    expect(screen.getByText(en.evidence.intro)).toBeInTheDocument()
    expect(screen.queryByText(en.evidence.demo)).not.toBeInTheDocument()
  })

  it('labels a demo store', async () => {
    mockApi(usage({ demo: true }))
    render(<EvidenceScreen />)
    expect(await screen.findByText(en.evidence.demo)).toBeInTheDocument()
  })

  it('says there is nothing yet, and offers the decisions', async () => {
    mockApi(usage({ types: [], total: none }), [])
    const open = vi.fn()
    render(<EvidenceScreen onOpenDecisions={open} />)
    expect(await screen.findByText(en.evidence.empty)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: en.evidence.openDecisions }))
    expect(open).toHaveBeenCalled()
  })

  it('shows decisions that wait even before any click', async () => {
    mockApi(usage({ total: { ...none, pending: 2 } }), [])
    render(<EvidenceScreen />)
    expect(await screen.findByRole('table', { name: en.evidence.byType })).toBeInTheDocument()
    expect(screen.getByText(en.evidence.noWeeks)).toBeInTheDocument()
  })

  it('shows an error in words', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('down'))))
    render(<EvidenceScreen />)
    expect(await screen.findByRole('alert')).toHaveTextContent(en.evidence.errors.network)
  })

  it('has the same keys in he, ar and en', () => {
    const keys = (o: object): string[] =>
      Object.entries(o).flatMap(([k, v]) => (typeof v === 'object' ? keys(v as object).map((x) => `${k}.${x}`) : [k]))
    for (const locale of [he, ar]) {
      expect(keys(locale.evidence).sort()).toEqual(keys(en.evidence).sort())
      expect(locale.nav.evidence).toBeTruthy()
    }
  })

  it('asks to log in again when the session has ended', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ detail: 'not_logged_in' }), { status: 401 })),
    )
    render(<EvidenceScreen />)
    expect(await screen.findByRole('alert')).toHaveTextContent(i18n.t('evidence.errors.not_logged_in'))
    for (const locale of [he, ar, en]) expect(locale.evidence.errors.not_logged_in).toBeTruthy()
  })
})
