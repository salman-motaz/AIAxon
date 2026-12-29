// Purchase costs (M-1.4): the cost of one unit of each variant, without VAT, in the
// store's currency. Costs travel as decimal strings ("85.50") both ways, never as
// numbers, so no float ever touches someone's money.

import { ApiError, request } from '@/api/decisions'
import type { ProductStatus } from '@/api/stats'

export type CostSource = 'store' | 'manual' | 'csv' | 'invoice'

export type VariantCost = {
  variant_id: string
  product_id: string
  product_title: string
  variant_title: string | null
  sku: string | null
  product_status: ProductStatus
  cost: string | null // null = no cost yet: profit cannot be computed for it
  source: CostSource | null
  since: string | null // UTC moment the cost applies from; null = from the start (or no cost)
  entered_at: string | null
}

export type CostsList = {
  currency: string
  timezone: string // IANA, e.g. Asia/Jerusalem: dates are shown in the store's zone
  counts: { variants: number; with_cost: number; missing: number }
  variants: VariantCost[]
}

export type CostHistoryRow = {
  cost: string
  source: CostSource
  valid_from: string | null // null = from the start
  valid_to: string | null // null = still the current cost
  entered_at: string | null
}

// One problem the API found. Typed costs name the variant; CSV errors name the line
// (null = the whole file). `code` is a short word that the screen translates.
export type RowError = { variant_id: string; code: string }
export type LineError = { line: number | null; code: string }

// Saving is all or nothing: a 422 lists every problem, and nothing was saved.
export class CostsRejected<E> extends ApiError {
  errors: E[]
  constructor(errors: E[]) {
    super('rejected')
    this.errors = errors
  }
}

// Like request() in decisions.ts, but also reads the list of errors of a 422
// ({detail: {errors: [...]}}), which request() would turn into "unknown".
async function send<T, E>(url: string, init: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, init)
  } catch {
    throw new ApiError('network')
  }
  if (response.ok) return (await response.json()) as T
  let detail: unknown
  try {
    detail = (await response.json()).detail
  } catch {
    throw new ApiError('unknown') // the body was not JSON
  }
  if (typeof detail === 'string') throw new ApiError(detail)
  const errors = (detail as { errors?: unknown } | null)?.errors
  if (Array.isArray(errors)) throw new CostsRejected<E>(errors as E[])
  throw new ApiError('unknown')
}

export function getCosts(storeId: string): Promise<CostsList> {
  return request<CostsList>(`/api/stores/${storeId}/costs`)
}

export function getCostHistory(storeId: string, variantId: string): Promise<CostHistoryRow[]> {
  return request<CostHistoryRow[]>(`/api/stores/${storeId}/costs/${variantId}/history`)
}

export function saveCosts(
  storeId: string,
  costs: { variant_id: string; cost: string }[],
): Promise<{ saved: number; unchanged: number }> {
  return send<{ saved: number; unchanged: number }, RowError>(`/api/stores/${storeId}/costs`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ costs }),
  })
}

// The file to fill in: every variant with its current cost. A plain link downloads it.
export function templateUrl(storeId: string): string {
  return `/api/stores/${storeId}/costs/template.csv`
}

// The file itself is the request body (no multipart form): the API reads raw bytes.
export function uploadCostsCsv(
  storeId: string,
  file: Blob,
): Promise<{ saved: number; unchanged: number; skipped: number }> {
  return send<{ saved: number; unchanged: number; skipped: number }, LineError>(
    `/api/stores/${storeId}/costs/csv`,
    { method: 'POST', headers: { 'Content-Type': 'text/csv' }, body: file },
  )
}

// What one delivery costs the owner (M-2.4), without VAT, for the contribution margin on
// the Profit screen. Shopify knows what the customer paid for shipping, not what the
// courier charges the store, so the owner enters it here. A decimal string, like costs.
export type ShippingCostHistoryRow = {
  cost: string
  valid_from: string | null // null = from the start
  valid_to: string | null // null = still the current value
  entered_at: string
}

export type ShippingCost = {
  currency: string
  timezone: string
  cost: string | null // null = not entered yet: shipping is left out of the contribution margin
  since: string | null // UTC moment the current value applies from; null = from the start
  history: ShippingCostHistoryRow[]
}

export function getShippingCost(storeId: string): Promise<ShippingCost> {
  return request<ShippingCost>(`/api/stores/${storeId}/shipping-cost`)
}

// The answer is the same as getShippingCost, with the new value in it. A bad value comes
// back as one error code (empty, invalid, negative, ...), like a typed cost.
export async function putShippingCost(storeId: string, cost: string): Promise<ShippingCost> {
  try {
    return await send<ShippingCost, { code: string }>(`/api/stores/${storeId}/shipping-cost`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cost }),
    })
  } catch (e) {
    // If the API sends a list of errors, there is only one value: show the first code.
    if (e instanceof CostsRejected) throw new ApiError((e.errors[0] as { code?: string })?.code ?? 'unknown')
    throw e
  }
}
