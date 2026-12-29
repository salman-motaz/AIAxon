import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import en from '../i18n/locales/en.json'
import he from '../i18n/locales/he.json'
import ar from '../i18n/locales/ar.json'
import { canUndo } from '@/api/actions'
import { ActionsScreen } from './ActionsScreen'

const STORE = { id: 's1', platform: 'demo', platform_store_id: 'demo-1', name: 'Demo', created_at: '' }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

function action(over: object = {}) {
  return {
    id: 'a1',
    decision_id: 'd1',
    kind: 'discount',
    status: 'done',
    error: null,
    decision_type: 'dead_stock',
    decision_reason: 'discount',
    product_title: 'Umbrella',
    created_at: '2027-01-10T10:00:00Z',
    done_at: '2027-01-10T10:00:00Z',
    undone_at: null,
    // Hand numbers (phase-3.md, Task 3.6): 117.00 -> 84.00, compare_at 117.00.
    summary: {
      variants: 1,
      price_before: '117.00',
      compare_at_before: null,
      price_after: '84.00',
      compare_at_after: '117.00',
      bundle_title: null,
    },
    events: [
      { event: 'created', at: '2027-01-10T10:00:00Z', details: {} },
      { event: 'done', at: '2027-01-10T10:00:01Z', details: {} },
    ],
    ...over,
  }
}

let posts: string[]
function mockApi(list: unknown[], answer: () => Response) {
  posts = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/stores') return Promise.resolve(json([STORE]))
      if (init?.method === 'POST') {
        posts.push(url)
        return Promise.resolve(answer())
      }
      return Promise.resolve(json(list))
    }),
  )
}

beforeEach(async () => {
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('en'))
})
afterEach(() => vi.unstubAllGlobals())

describe('ActionsScreen', () => {
  it('shows the change with the old price struck through and the new one', async () => {
    mockApi([action()], () => json({}))
    render(<ActionsScreen />)

    const item = await screen.findByRole('listitem', { name: en.actions.kind.discount })
    expect(within(item).getByText('Umbrella')).toBeTruthy()
    const line = within(item).getByTestId('price-change')
    expect(line.querySelector('del')?.textContent).toContain('117.00')
    expect(line.querySelector('strong')?.textContent).toContain('84.00')
    expect(within(item).getByText(en.actions.status.done)).toBeTruthy()
    expect(within(item).getByText(en.actions.event.created)).toBeTruthy()
  })

  it('undo calls the API and shows the new status', async () => {
    mockApi([action()], () => json(action({ status: 'undone' })))
    render(<ActionsScreen />)

    fireEvent.click(await screen.findByRole('button', { name: en.actions.undo }))

    expect(await screen.findByText(en.actions.status.undone)).toBeTruthy()
    expect(posts).toEqual(['/api/stores/s1/actions/a1/undo'])
    expect(screen.queryByRole('button', { name: en.actions.undo })).toBeNull()
  })

  it('a refused undo (changed since) is explained and nothing else changes', async () => {
    mockApi([action()], () => json({ detail: 'changed_since' }, 409))
    render(<ActionsScreen />)

    fireEvent.click(await screen.findByRole('button', { name: en.actions.undo }))

    expect((await screen.findByRole('alert')).textContent).toBe(en.actions.errors.changed_since)
    expect(screen.getByText(en.actions.status.done)).toBeTruthy()
  })

  it('ask-the-owner: "I did it", no undo', async () => {
    const waiting = action({ kind: 'ask_owner', status: 'waiting_owner', decision_type: 'reorder',
      decision_reason: 'reorder', summary: { ...action().summary, price_before: null, price_after: null } })
    mockApi([waiting], () => json({ ...waiting, status: 'owner_done' }))
    render(<ActionsScreen />)

    expect(await screen.findByText(en.actions.status.waiting_owner)).toBeTruthy()
    expect(screen.queryByRole('button', { name: en.actions.undo })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: en.actions.iDidIt }))

    expect(await screen.findByText(en.actions.status.owner_done)).toBeTruthy()
    expect(posts).toEqual(['/api/stores/s1/actions/a1/done'])
  })

  it('a failed action says why, with no buttons', async () => {
    mockApi([action({ status: 'failed', error: 'executor_disabled' })], () => json({}))
    render(<ActionsScreen />)

    expect(await screen.findByText(en.actions.errors.executor_disabled)).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('an empty log invites to approve', async () => {
    mockApi([], () => json({}))
    render(<ActionsScreen />)
    expect(await screen.findByText(en.actions.empty)).toBeTruthy()
  })

  // M-6.1, the plan's numbers: baseline 2 a day × 14 usable days = 28 expected, 40 sold -> +12.
  const KNOWN = {
    known: true,
    reason: null,
    first_day: '2026-12-02',
    last_day: '2026-12-15',
    usable_days_before: 28,
    usable_days_during: 14,
    baseline_per_day: '2.00',
    expected_units: '28.0',
    actual_units: 40,
    impact: '12.0',
  }

  it("shows a discount's real impact as an estimate, with its numbers", async () => {
    mockApi([action({ impact: KNOWN })], () => json({}))
    render(<ActionsScreen />)

    const box = await screen.findByTestId('discount-impact')
    expect(box.textContent).toContain(en.actions.impact.title)
    expect(en.actions.impact.title.toLowerCase()).toContain('estimate')
    expect(box.textContent).toContain(
      'Sold 40 units on 14 days with stock, against about 28 expected from the 28 days before the discount (2 a day): +12 units.',
    )
    expect(box.textContent).toContain(en.actions.impact.note)
  })

  it('an unknown impact says why and shows no number', async () => {
    const unknown = { ...KNOWN, known: false, reason: 'few_usable_days', baseline_per_day: null,
      expected_units: null, actual_units: null, impact: null, usable_days_during: 0 }
    mockApi([action({ impact: unknown })], () => json({}))
    render(<ActionsScreen />)

    const box = await screen.findByTestId('discount-impact')
    expect(box.textContent).toContain(en.actions.impact.reason.few_usable_days)
    expect(box.textContent).not.toMatch(/[+-]\d/)
  })

  it('undo keeps the impact shown (the undo answer has none)', async () => {
    mockApi([action({ impact: KNOWN })], () => json(action({ status: 'undone' })))
    render(<ActionsScreen />)
    fireEvent.click(await screen.findByRole('button', { name: en.actions.undo }))
    expect(await screen.findByText(en.actions.status.undone)).toBeTruthy()
    expect(screen.getByTestId('discount-impact')).toBeTruthy()
  })

  it('no impact box for an action without one', async () => {
    mockApi([action({ kind: 'bundle', impact: null })], () => json({}))
    render(<ActionsScreen />)
    await screen.findByRole('listitem', { name: en.actions.kind.bundle })
    expect(screen.queryByTestId('discount-impact')).toBeNull()
  })

  it('the impact texts are in he, ar and en, and each says "estimate"', () => {
    const estimate = { en: 'estimate', he: 'הערכה', ar: 'تقدير' }
    for (const [name, locale] of [['en', en], ['he', he], ['ar', ar]] as const) {
      expect(Object.keys(locale.actions.impact.reason).sort()).toEqual(
        ['few_usable_days', 'no_baseline', 'too_short'],
      )
      expect(locale.actions.impact.title).toContain(estimate[name])
      expect(locale.actions.impact.known).toContain('{{impact}}')
      expect(locale.decisions.reason.stop_selling).toBeTruthy()
      expect(locale.decisions.numbers.contribution).toBeTruthy()
    }
  })

  it('every kind, status, event and error has a label in he, ar and en', () => {
    for (const locale of [he, ar, en]) {
      for (const group of ['kind', 'status', 'event', 'errors'] as const) {
        expect(Object.keys(locale.actions[group]).sort()).toEqual(Object.keys(en.actions[group]).sort())
      }
      expect(locale.nav.actions).toBeTruthy()
    }
    for (const code of ['executor_disabled', 'changed_since', 'action_not_done', 'decision_not_approved']) {
      expect(en.actions.errors).toHaveProperty(code)
    }
  })

  it('needs_check says so plainly and "Check the store again" reconciles it', async () => {
    const unsure = action({ status: 'needs_check', error: 'unclear_write' })
    mockApi([unsure], () => json(action({ status: 'done' })))
    render(<ActionsScreen />)

    expect(await screen.findByText(en.actions.status.needs_check)).toBeTruthy()
    expect(screen.getByText(en.actions.errors.unclear_write)).toBeTruthy()
    expect(screen.queryByRole('button', { name: en.actions.undo })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: en.actions.check }))

    expect(await screen.findByText(en.actions.status.done)).toBeTruthy()
    expect(posts).toEqual(['/api/stores/s1/actions/a1/reconcile'])
  })

  it('a run stuck half way is shown as needs_check, never "changing" forever', async () => {
    mockApi([action({ status: 'needs_check', error: 'stuck' })], () => json({}))
    render(<ActionsScreen />)
    expect(await screen.findByText(en.actions.errors.stuck)).toBeTruthy()
    expect(screen.queryByText(en.actions.status.running)).toBeNull()
    expect(screen.getByRole('button', { name: en.actions.check })).toBeTruthy()
  })

  it('only done store changes can be undone', () => {
    const brief = { id: 'a', error: null }
    expect(canUndo({ ...brief, kind: 'discount', status: 'done' })).toBe(true)
    expect(canUndo({ ...brief, kind: 'bundle', status: 'done' })).toBe(true)
    expect(canUndo({ ...brief, kind: 'price_change', status: 'needs_check' })).toBe(false)
    expect(canUndo({ ...brief, kind: 'ask_owner', status: 'done' })).toBe(false)
  })
})
