import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import en from '../i18n/locales/en.json'
import { SettingsScreen } from './SettingsScreen'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Store', created_at: '' }
const SETTINGS = {
  default_lead_time_days: 7,
  cover_target_days: 14,
  min_margin_percent: '15',
  dead_stock_days: 60,
  max_discount_percent: '30',
  alerts_enabled: true,
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

let puts: unknown[]
let alerts: unknown[]
let putAnswer: () => Response

beforeEach(async () => {
  puts = []
  alerts = []
  putAnswer = () => json({ ...SETTINGS, default_lead_time_days: 10, alerts_enabled: false })
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/stores') return Promise.resolve(json([STORE]))
      if (init?.method === 'PUT') {
        puts.push(JSON.parse(init.body as string))
        return Promise.resolve(putAnswer())
      }
      if (url === '/api/stores/s1/alerts') return Promise.resolve(json(alerts))
      return Promise.resolve(json(SETTINGS))
    }),
  )
  await act(() => i18n.changeLanguage('en'))
})
afterEach(() => vi.unstubAllGlobals())

const field = (name: keyof typeof en.settings.fields) => screen.findByLabelText(en.settings.fields[name])
const save = () => fireEvent.click(screen.getByRole('button', { name: en.settings.save }))

describe('SettingsScreen', () => {
  it('shows the settings and saves them, percents as text', async () => {
    render(<SettingsScreen />)
    expect(await field('default_lead_time_days')).toHaveValue('7')
    fireEvent.change(await field('default_lead_time_days'), { target: { value: '10' } })
    fireEvent.click(screen.getByLabelText(en.settings.alerts))
    save()
    expect(await screen.findByRole('status')).toHaveTextContent(en.settings.saved)
    expect(puts).toEqual([{ ...SETTINGS, default_lead_time_days: 10, alerts_enabled: false }])
  })

  it('shows which value the API refused', async () => {
    putAnswer = () => json({ detail: 'invalid_min_margin_percent' }, 422)
    render(<SettingsScreen />)
    fireEvent.change(await field('min_margin_percent'), { target: { value: '95' } })
    save()
    expect(await screen.findByRole('alert')).toHaveTextContent(en.settings.errors.invalid_min_margin_percent)
  })

  it('does not send days that are not a whole number', async () => {
    render(<SettingsScreen />)
    fireEvent.change(await field('cover_target_days'), { target: { value: '1.5' } })
    save()
    expect(await screen.findByRole('alert')).toHaveTextContent(en.settings.errors.invalid_cover_target_days)
    expect(puts).toEqual([])
  })

  it('lists the alerts that were sent', async () => {
    alerts = [
      { kind: 'run_out', product_title: 'Umbrella', variant_title: 'Default Title', created_at: '2026-12-29T09:00:00Z' },
      { kind: 'run_out', product_title: 'Shirt', variant_title: 'Blue', created_at: '2026-12-28T09:00:00Z' },
    ]
    render(<SettingsScreen />)
    const items = await screen.findAllByRole('listitem')
    expect(items.map((item) => item.querySelector('span')!.textContent)).toEqual([
      `${en.settings.alertsSent.kinds.run_out}: Umbrella`,
      `${en.settings.alertsSent.kinds.run_out}: Shirt (Blue)`,
    ])
  })

  it('says when no alert was sent yet', async () => {
    render(<SettingsScreen />)
    expect(await screen.findByText(en.settings.alertsSent.empty)).toBeInTheDocument()
  })
})
