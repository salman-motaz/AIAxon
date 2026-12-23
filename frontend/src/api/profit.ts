// Profit per product (M-2.2): price without VAT minus purchase cost, for a period.
// Every amount and percent is a decimal string already calculated by the backend
// (e.g. "14.00", "12.5"). The browser only shows them; it never adds, divides or rounds.

import { request } from '@/api/decisions'
import type { Period } from '@/api/stats'

// loss = profit below 0; thin = margin under thin_margin; no_cost = some units have no
// purchase cost, so there is no profit to show (we never guess a cost).
export type ProfitFlag = 'loss' | 'thin' | 'ok' | 'no_cost'

export type CostSource = 'store' | 'manual' | 'csv'

export type ProfitTotals = {
  revenue: string
  cost: string | null // null when any product in the period has no cost
  profit: string | null
  margin: string | null // percent, e.g. "14.3"
  flag: ProfitFlag
  products: number
  products_without_cost: number
  products_needing_cost: number // of those, the ones whose cost can still be entered
}

export type ProductProfit = {
  product_id: string | null // null when we have no record of the product at all
  title: string
  deleted: boolean // deleted from the store (or unknown to us)
  units: number
  revenue: string // what customers paid, after discounts, without VAT
  cost: string | null // null = no purchase cost for some units sold
  profit: string | null
  margin: string | null // percent
  flag: ProfitFlag
  units_without_cost: number
  cost_sources: CostSource[] // where the costs used came from
  missing_variants: string[] // variants the Costs screen can take a cost for (empty if deleted)
}

export type VatRate = {
  valid_from: string // "YYYY-MM-DD"
  rate: string // percent, e.g. "18"
}

export type Profit = {
  currency: string
  timezone: string
  from: string
  to: string
  complete: boolean
  history_from: string | null
  synced_at: string | null
  thin_margin: string // percent: a margin under this is "thin"
  vat: VatRate[] // the VAT rates used to take VAT out of the prices
  totals: ProfitTotals
  products: ProductProfit[] // already sorted: problems first
}

export function getProfit(storeId: string, days: Period): Promise<Profit> {
  return request<Profit>(`/api/stores/${storeId}/profit?days=${days}`)
}
