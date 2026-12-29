// Season tags and supplier lead time per product (S-3.1).

import { request } from '@/api/decisions'

export const SEASONS = ['winter', 'summer', 'ramadan', 'holidays', 'back_to_school', 'all_year'] as const
export type Season = (typeof SEASONS)[number]

export type ProductSeason = {
  product_id: string
  title: string
  product_type: string
  season: Season | null // null = no tag yet
  status: 'suggested' | 'confirmed' | null // 'suggested' = the LLM's guess, not checked
  source: 'llm' | 'owner' | null
  suggested_season: Season | null
  lead_time_days: number | null // null = the store's default
  // When sales rise in THIS store, learned from its own history (S-5.2); null with less
  // than 12 months of history or no clear season. Numbers from the backend's code.
  learned: LearnedSeason | null
}

export type LearnedSeason = {
  start_month: number // 1..12
  end_month: number // 1..12; smaller than start_month when the season crosses the new year
  uplift: string // "1.80": the season's months sell 1.80 × an ordinary month
  months_of_history: number
}

export type SeasonsList = {
  default_lead_time_days: number
  // Products whose season the owner has not confirmed: their reorder suggestions are
  // smaller and less sure (phase-3 review I-1). Counted by the backend.
  unconfirmed_count: number
  products: ProductSeason[]
}

export type SavedSeason = Pick<ProductSeason, 'product_id' | 'season' | 'status' | 'source' | 'suggested_season'>

export function getSeasons(storeId: string): Promise<SeasonsList> {
  return request<SeasonsList>(`/api/stores/${storeId}/seasons`)
}

// Queues a background job: the answers appear when the list is loaded again.
export function suggestSeasons(storeId: string): Promise<{ queued: boolean }> {
  return request(`/api/stores/${storeId}/seasons/suggest`, { method: 'POST' })
}

function putJson(body: object): RequestInit {
  return { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export function confirmSeason(storeId: string, productId: string, season: Season): Promise<SavedSeason> {
  return request<SavedSeason>(`/api/stores/${storeId}/seasons/${productId}`, putJson({ season }))
}

// null = back to the store's default.
export function saveLeadTime(storeId: string, productId: string, days: number | null): Promise<void> {
  const url = `/api/stores/${storeId}/products/${productId}/lead-time`
  return request<void>(url, days === null ? { method: 'DELETE' } : putJson({ lead_time_days: days }))
}
