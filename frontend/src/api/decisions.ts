// Calls to the backend API. The browser uses "/api/..." and Vite forwards it (see vite.config.ts).
import type { ActionBrief } from '@/api/actions'

export type DecisionType = 'reorder' | 'profit' | 'dead_stock' | 'promote'
export type Unit = 'ILS' | 'units' | 'days' | 'percent'

export type DecisionNumber = {
  name: string
  value: string // decimal string such as "14.15"; never a float
  unit: Unit
}

export type Decision = {
  id: string
  type: DecisionType
  product_id: string | null // the product the decision is about; null when it is not about one product
  product_title: string | null // the product's current title (it may have changed since the decision was made)
  reason: string | null // why, inside the type: 'loss', 'thin_margin', 'reorder', 'reorder_capped', 'discount', 'bundle'... A string, not a fixed list, so a new reason from the API does not break the screen
  variant_id: string | null // reorder decisions are per variant (size, colour); null otherwise
  variant_title: string | null
  related_product_id: string | null // a bundle's partner: the product sold together with this one
  related_product_title: string | null
  season_unknown: boolean // a reorder for a product with no season tag: the guard could not check the season
  numbers: DecisionNumber[] // in reading order
  explanation: string | null
  confidence: 'low' | 'medium' | 'high'
  status: 'pending' | 'approved' | 'rejected'
  created_at: string
  decided_at: string | null
  // What approving it did in the store (M-3.5); null when nothing (pending, rejected, or no
  // change needed). The approve answer carries the full action, a superset of this.
  action: ActionBrief | null
}

export type Store = {
  id: string
  platform: string
  platform_store_id: string
  name: string
  created_at: string
}

// An error that carries the API's "detail" code (e.g. "decision_already_decided").
export class ApiError extends Error {
  code: string
  constructor(code: string) {
    super(code)
    this.code = code
  }
}

// Shared by every API file. Throws ApiError with the API's code when the answer is not 2xx.
export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, init)
  } catch {
    throw new ApiError('network')
  }
  if (!response.ok) {
    let code = 'unknown'
    try {
      const body = await response.json()
      if (typeof body.detail === 'string') code = body.detail
    } catch {
      // The body was not JSON; keep "unknown".
    }
    throw new ApiError(code)
  }
  if (response.status === 204) return undefined as T // "No Content": nothing to read
  return (await response.json()) as T
}

export function listStores(): Promise<Store[]> {
  return request<Store[]>('/api/stores')
}

// Which store the screens show: ?store=<id> in the address if it is one of the account's
// stores (make seed-decisions prints this address), otherwise the first one the API
// returns (oldest). A real store picker comes later with login and statistics.
export function chooseStore(stores: Store[]): Store | undefined {
  const wanted = new URLSearchParams(window.location.search).get('store')
  return stores.find((s) => s.id === wanted) ?? stores[0]
}

// After Shopify, the API sends the browser back with ?connect=<id>; this finishes the
// connection as the logged-in account (only the account that started it can).
export function finishConnect(id: string): Promise<{ connected: boolean; store_id: string; store: string }> {
  return request('/api/stores/connect/finish', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id }),
  })
}

export function listDecisions(storeId: string): Promise<Decision[]> {
  return request<Decision[]>(`/api/stores/${storeId}/decisions`)
}

export function approveDecision(storeId: string, id: string): Promise<Decision> {
  return request<Decision>(`/api/stores/${storeId}/decisions/${id}/approve`, { method: 'POST' })
}

export function rejectDecision(storeId: string, id: string): Promise<Decision> {
  return request<Decision>(`/api/stores/${storeId}/decisions/${id}/reject`, { method: 'POST' })
}
