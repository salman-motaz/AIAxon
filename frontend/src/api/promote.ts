// The Promote screen (M-4.1..M-4.3). Money is a decimal string, never a JSON number.
// Errors are ApiError codes such as "cost_missing" or "budget_not_positive".
// Nothing here runs an ad: the owner runs it himself and marks its days.

import { request } from '@/api/decisions'

export type PromoteVariant = { variant_id: string; title: string; price: string }
export type PromoteProduct = { product_id: string; title: string; variants: PromoteVariant[] }

export type BreakEven = {
  product_id: string
  variant_id: string
  variant_title: string
  budget: string
  price_with_vat: string
  price_without_vat: string
  cost: string
  profit_per_unit: string
  units_needed: number
  exact_ratio: string
  profit_starts_at_unit: number
  can_promise: false // always: nobody knows whether the ad brings these sales
}

export type AdText = { product_id: string; text: string; missing: string[]; can_promise: false }

export const NOTE_CODES = ['facebook', 'instagram', 'google', 'tiktok', 'other'] as const
export type NoteCode = (typeof NOTE_CODES)[number]

export type AdPeriod = {
  id: string
  product_id: string
  product_title: string
  starts_on: string // YYYY-MM-DD, the store's days
  ends_on: string
  budget: string | null
  note_code: NoteCode | null
  still_running: boolean
  created_at: string
}

export type ComparisonSide = {
  first: string
  last: string
  days: number
  usable_days: number
  unusable_days: number // stock-outs, closed days, no data: left out
  units_per_day: string | null
  net_sales_per_day: string | null
}

// Ad results of the period, all the store's campaigns. Read-only; today only FAKE data.
export type AdCampaign = {
  campaign_id: string
  campaign_name: string
  spend: string // money, a decimal string
  impressions: number
  clicks: number
  results: number
  is_fake: boolean
}
export type AdSpend = { is_fake: boolean; days: number; days_with_data: number; campaigns: AdCampaign[] }

export type Comparison = {
  ad_period: AdPeriod
  before: ComparisonSide
  during: ComparisonSide
  difference: {
    units_per_day: string | null
    units_percent: string | null
    net_sales_per_day: string | null
    net_sales_percent: string | null
  }
  ads?: AdSpend | null // null / missing: ads are off, or nothing for these days
  can_promise: false
}

function postJson(body: object): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

const base = (storeId: string) => `/api/stores/${storeId}/promote`

export function listPromoteProducts(storeId: string): Promise<PromoteProduct[]> {
  return request<PromoteProduct[]>(`${base(storeId)}/products`)
}

// variantId null: the API uses the product's variants only when they all have the same
// price and cost, else it answers 409 "choose_variant" (never one size's price with
// another size's cost).
export function getBreakEven(
  storeId: string,
  productId: string,
  variantId: string | null,
  budget: string,
): Promise<BreakEven> {
  const body = variantId ? { product_id: productId, variant_id: variantId, budget } : { product_id: productId, budget }
  return request<BreakEven>(`${base(storeId)}/break-even`, postJson(body))
}

export function writeAdText(storeId: string, productId: string): Promise<AdText> {
  return request<AdText>(`${base(storeId)}/ad-text`, postJson({ product_id: productId }))
}

export function listAdPeriods(storeId: string): Promise<AdPeriod[]> {
  return request<AdPeriod[]>(`${base(storeId)}/ad-periods`)
}

export type NewAdPeriod = {
  product_id: string
  starts_on: string
  ends_on: string
  budget: string | null
  note_code: NoteCode | null
}

export function markAdPeriod(storeId: string, period: NewAdPeriod): Promise<AdPeriod> {
  return request<AdPeriod>(`${base(storeId)}/ad-periods`, postJson(period))
}

export function deleteAdPeriod(storeId: string, id: string): Promise<void> {
  return request<void>(`${base(storeId)}/ad-periods/${id}`, { method: 'DELETE' })
}

export function compareAdPeriod(storeId: string, id: string): Promise<Comparison> {
  return request<Comparison>(`${base(storeId)}/ad-periods/${id}/compare`)
}
