// Store statistics (M-1.3): what sold, products and stock for a period.
// All money values are decimal strings (e.g. "1234.50"), already calculated by the
// backend. The browser only shows them; it never adds or rounds them.

import { request } from '@/api/decisions'

// The periods the API accepts, like Shopify's "Last N days" presets.
export const PERIODS = [7, 30, 90, 365] as const
export type Period = (typeof PERIODS)[number]

export type SalesSummary = {
  orders: number
  units_sold: number
  units_returned: number
  gross_sales: string
  discounts: string
  returns: string
  net_sales: string
  shipping: string
  taxes: string
  total_sales: string
}

export type SoldProduct = {
  product_id: string | null // null when we have no record of the product at all
  title: string
  deleted: boolean // deleted from the store (or unknown to us): show it, marked
  units_sold: number
  units_returned: number
  net_units: number
  gross_sales: string
  discounts: string
  returns: string
  net_sales: string
}

export type ProductCounts = {
  total: number
  active: number
  draft: number
  archived: number
  out_of_stock: number
}

export type ProductStatus = 'ACTIVE' | 'DRAFT' | 'ARCHIVED'

export type StockRow = {
  product_id: string
  title: string
  status: ProductStatus
  variants: number
  tracked_variants: number
  available: number | null // null = the store does not track stock for this product
  out_of_stock_variants: number
}

export type Stats = {
  currency: string // e.g. "ILS"
  timezone: string // the store's time zone, e.g. "Asia/Jerusalem"
  from: string // first day of the period, "YYYY-MM-DD" in store time
  to: string // last day of the period (included)
  history_from: string | null // first day we have orders for; null = no finished history copy yet
  complete: boolean // true when every order of the period was copied (the API compares exact times)
  synced_at: string | null // when the last sync finished (UTC)
  sales: SalesSummary
  sold_products: SoldProduct[] // already sorted by net sales
  products: ProductCounts
  stock: StockRow[] // already sorted by title
}

export function getStats(storeId: string, days: Period): Promise<Stats> {
  return request<Stats>(`/api/stores/${storeId}/stats?days=${days}`)
}
