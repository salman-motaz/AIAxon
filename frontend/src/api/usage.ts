// The beta numbers (S-4.3, M-5.4). Percentages are decimal strings from the API, or null
// when nothing was answered yet; the screen never calculates them.

import { request, type DecisionType } from '@/api/decisions'

export type Counts = {
  approved: number
  rejected: number
  pending: number
  accepted_percent: string | null
}

export type DecisionUsage = {
  demo: boolean // a demo store: some clicks may be sample ones
  types: (Counts & { type: DecisionType })[]
  total: Counts
}

export type WeekUsage = {
  week: string // ISO week, "2026-W53"
  starts_on: string // its Monday, YYYY-MM-DD
  owners_approved: number
  approved: number
  rejected: number
}

export type WeeklyUsage = { timezone: string; weeks: WeekUsage[] }

const base = (storeId: string) => `/api/stores/${storeId}/usage`

export function getDecisionUsage(storeId: string): Promise<DecisionUsage> {
  return request<DecisionUsage>(`${base(storeId)}/decisions`)
}

export function getWeeklyUsage(storeId: string): Promise<WeeklyUsage> {
  return request<WeeklyUsage>(`${base(storeId)}/weekly`)
}

// The API keeps at most one per account per store per hour.
export function recordDecisionsOpened(storeId: string): Promise<{ recorded: boolean }> {
  return request(`${base(storeId)}/screen`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ screen: 'decisions' }),
  })
}
