// Store settings (S-3.1). Percents are decimal strings ("12.5"), never JSON numbers.
// Errors are ApiError codes such as "invalid_min_margin_percent".

import { request } from '@/api/decisions'

export type StoreSettings = {
  default_lead_time_days: number
  cover_target_days: number
  min_margin_percent: string
  dead_stock_days: number
  max_discount_percent: string
  alerts_enabled: boolean
}

export function getSettings(storeId: string): Promise<StoreSettings> {
  return request<StoreSettings>(`/api/stores/${storeId}/settings`)
}

export function putSettings(storeId: string, settings: StoreSettings): Promise<StoreSettings> {
  return request<StoreSettings>(`/api/stores/${storeId}/settings`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(settings),
  })
}
