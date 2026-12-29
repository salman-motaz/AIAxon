// The alerts that were emailed (S-3.5). Read only.

import { request } from '@/api/decisions'

export type Alert = {
  kind: 'run_out'
  product_title: string
  variant_title: string
  created_at: string
}

export function listAlerts(storeId: string): Promise<Alert[]> {
  return request<Alert[]>(`/api/stores/${storeId}/alerts`)
}
