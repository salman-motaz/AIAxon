import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import ar from '../i18n/locales/ar.json'
import en from '../i18n/locales/en.json'
import he from '../i18n/locales/he.json'
import { InvoicesScreen } from './InvoicesScreen'

const STORE = { id: 's1', platform: 'demo', platform_store_id: 'x', name: 'Store', created_at: '' }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

const COSTS = {
  currency: 'ILS',
  timezone: 'Asia/Jerusalem',
  counts: { variants: 2, with_cost: 1, missing: 1 },
  variants: [
    {
      variant_id: 'v1',
      product_id: 'p1',
      product_title: 'Charger',
      variant_title: 'Default Title',
      sku: 'CHG-1',
      product_status: 'ACTIVE',
      cost: '38.00',
      source: 'manual',
      since: null,
      entered_at: null,
    },
    {
      variant_id: 'v2',
      product_id: 'p2',
      product_title: 'Case',
      variant_title: 'Large',
      sku: null,
      product_status: 'ACTIVE',
      cost: null,
      source: null,
      since: null,
      entered_at: null,
    },
  ],
}

const line = (extra: object) => ({
  id: 'l1',
  line_no: 1,
  description: 'USB charger',
  quantity: '10',
  unit_cost: '40.00',
  line_total: '400.00',
  needs_check: false,
  variant_id: 'v1',
  status: 'proposed',
  ...extra,
})
const SECOND = line({
  id: 'l2',
  line_no: 2,
  description: 'Cover',
  quantity: '5',
  unit_cost: '20.00',
  line_total: '90.00',
  needs_check: true,
  variant_id: null,
})
const INVOICE = {
  id: 'i1',
  file_name: 'march.pdf',
  uploaded_at: '2026-12-29T10:00:00Z',
  status: 'read',
  reader: 'tesseract',
  error: null,
  lines: [line({}), SECOND],
}

let sent: { url: string; method: string; body: unknown }[] = []
let listed: object
let uploadAnswer: () => Response

beforeEach(async () => {
  await i18n.changeLanguage('en')
  sent = []
  listed = { reader: 'tesseract', currency: 'ILS', invoices: [INVOICE] }
  uploadAnswer = () => json({ ...INVOICE, id: 'i2', file_name: 'new.png' }, 201)
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      if (method !== 'GET') sent.push({ url, method, body: init?.body })
      if (url === '/api/stores') return json([STORE])
      if (url.endsWith('/costs')) return json(COSTS)
      if (method === 'POST') return uploadAnswer()
      if (method === 'PUT') {
        const body = JSON.parse(init!.body as string)
        const id = url.split('/').pop()
        const before = id === 'l1' ? line({}) : SECOND
        const after =
          body.action === 'confirm'
            ? { ...before, ...body, status: 'confirmed' }
            : { ...before, status: 'skipped' }
        return json({ line: after, invoice_status: 'read', cost_changed: true })
      }
      return json(listed)
    }),
  )
})

afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('he'))
})

const form = (name: string) => screen.getByRole('form', { name })

describe('InvoicesScreen', () => {
  it('shows what was read, pre-fills the product and saves nothing on its own', async () => {
    render(<InvoicesScreen />)
    expect(await screen.findByText(en.invoices.noVat)).toBeInTheDocument()
    const first = within(form('USB charger'))
    expect(first.getByLabelText(en.invoices.line.product)).toHaveValue('v1')
    expect(first.getByLabelText(en.invoices.line.quantity)).toHaveValue('10')
    expect(first.getByLabelText(en.invoices.line.unitCost)).toHaveValue('40.00')
    expect(first.queryByText(en.invoices.line.needsCheck)).toBeNull()
    const second = within(form('Cover'))
    expect(second.getByLabelText(en.invoices.line.product)).toHaveValue('')
    expect(second.getByText(en.invoices.line.needsCheck)).toBeInTheDocument()
    expect(sent).toEqual([])
  })

  it('confirms one line with what the owner corrected', async () => {
    render(<InvoicesScreen />)
    await screen.findByText(en.invoices.noVat)
    const first = within(form('USB charger'))
    fireEvent.change(first.getByLabelText(en.invoices.line.unitCost), { target: { value: '41.50' } })
    fireEvent.click(first.getByRole('button', { name: en.invoices.line.confirm }))
    expect(await screen.findByText(/41\.50.*Charger/)).toBeInTheDocument()
    expect(sent).toHaveLength(1)
    expect(sent[0].url).toBe('/api/stores/s1/invoices/i1/lines/l1')
    expect(JSON.parse(sent[0].body as string)).toEqual({
      action: 'confirm',
      variant_id: 'v1',
      unit_cost: '41.50',
      quantity: '10',
    })
    expect(form('Cover')).toBeInTheDocument() // the other line still waits
  })

  it('asks for a product before confirming, and can skip', async () => {
    render(<InvoicesScreen />)
    await screen.findByText(en.invoices.noVat)
    const second = within(form('Cover'))
    fireEvent.click(second.getByRole('button', { name: en.invoices.line.confirm }))
    expect(second.getByRole('alert')).toHaveTextContent(en.invoices.errors.variant_required)
    expect(sent).toEqual([])
    fireEvent.click(second.getByRole('button', { name: en.invoices.line.skip }))
    expect(await screen.findByText(en.invoices.line.skipped)).toBeInTheDocument()
    expect(JSON.parse(sent[0].body as string)).toEqual({ action: 'skip' })
  })

  it('uploads a file as the request body and shows why nothing was read', async () => {
    uploadAnswer = () =>
      json({ ...INVOICE, id: 'i3', status: 'failed', error: 'no_lines', lines: [] }, 201)
    render(<InvoicesScreen />)
    const input = await screen.findByLabelText(en.invoices.upload)
    const file = new File(['x'], 'scan 1.jpg', { type: '' })
    fireEvent.change(input, { target: { files: [file] } })
    expect(await screen.findByText(en.invoices.errors.no_lines)).toBeInTheDocument()
    expect(sent[0].url).toBe('/api/stores/s1/invoices?file_name=scan+1.jpg')
    expect(sent[0].body).toBe(file)
  })

  it('refuses a file over 5 MB without sending it', async () => {
    render(<InvoicesScreen />)
    const input = await screen.findByLabelText(en.invoices.upload)
    const big = new File(['x'], 'big.png')
    Object.defineProperty(big, 'size', { value: 5_000_001 })
    fireEvent.change(input, { target: { files: [big] } })
    expect(screen.getByRole('alert')).toHaveTextContent(en.invoices.errors.file_too_large)
    expect(sent).toEqual([])
  })

  it('says when the reader is the fake one', async () => {
    listed = { reader: 'fake', currency: 'ILS', invoices: [] }
    render(<InvoicesScreen />)
    expect(await screen.findByText(en.invoices.fakeReader)).toBeInTheDocument()
    expect(screen.getByText(en.invoices.empty)).toBeInTheDocument()
  })

  it('has every text in all three languages', () => {
    const keys = (o: object, prefix = ''): string[] =>
      Object.entries(o).flatMap(([k, v]) =>
        typeof v === 'string' ? [prefix + k] : keys(v as object, `${prefix}${k}.`),
      )
    expect(keys(he.invoices)).toEqual(keys(en.invoices))
    expect(keys(ar.invoices)).toEqual(keys(en.invoices))
    for (const locale of [he, ar, en]) {
      expect(locale.nav.invoices).toBeTruthy()
      expect(locale.costs.source.invoice).toBeTruthy()
    }
  })
})
