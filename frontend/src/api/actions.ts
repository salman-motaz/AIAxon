// What approving a decision did in the store (M-3.5, M-3.6): the change log, undo, "I did it".
import { request } from '@/api/decisions'

export type ActionKind = 'price_change' | 'discount' | 'bundle' | 'ask_owner'
// needs_check: we could not tell what the store has (a write and its read back both failed,
// or a run stopped half way); the owner checks and presses "Check the store again".
export type ActionStatus =
  | 'planned'
  | 'running'
  | 'waiting_owner'
  | 'done'
  | 'failed'
  | 'undone'
  | 'owner_done'
  | 'needs_check'

// The short form the decisions list carries for each decision (null: nothing was done).
export type ActionBrief = {
  id: string
  kind: ActionKind
  status: ActionStatus
  error: string | null // a code such as 'executor_disabled', translated by the screen
}

export type ActionEvent = { event: string; at: string; details: Record<string, unknown> }

// The real impact of a discount so far (M-6.1): an estimate, not a promise. Units are
// decimal strings ("12.0"); known false = not enough usable days (reason says why).
export type DiscountImpact = {
  known: boolean
  reason: 'too_short' | 'few_usable_days' | 'no_baseline' | null
  first_day: string // the window counted: the day after the discount .. last_day
  last_day: string
  usable_days_before: number
  usable_days_during: number
  baseline_per_day: string | null
  expected_units: string | null
  actual_units: number | null
  impact: string | null // actual − expected; may be negative
}

export type Action = ActionBrief & {
  decision_id: string | null
  decision_type: string | null
  decision_reason: string | null
  product_title: string | null
  created_at: string
  done_at: string | null
  undone_at: string | null
  // Prices are decimal strings ("84.00"), never floats. null = not known / not set.
  summary: {
    variants: number
    price_before: string | null
    compare_at_before: string | null
    price_after: string | null
    compare_at_after: string | null
    bundle_title: string | null
  }
  events: ActionEvent[] // every step, oldest first
  // Only in the list (GET /actions), only for a discount that was made; else null.
  impact?: DiscountImpact | null
}

// Only a change we made in the store, and that is done, can be undone.
const UNDOABLE: ActionKind[] = ['price_change', 'discount', 'bundle']
export function canUndo(a: ActionBrief): boolean {
  return a.status === 'done' && UNDOABLE.includes(a.kind)
}

export function listActions(storeId: string): Promise<Action[]> {
  return request<Action[]>(`/api/stores/${storeId}/actions`)
}

export function undoAction(storeId: string, id: string): Promise<Action> {
  return request<Action>(`/api/stores/${storeId}/actions/${id}/undo`, { method: 'POST' })
}

export function markActionDone(storeId: string, id: string): Promise<Action> {
  return request<Action>(`/api/stores/${storeId}/actions/${id}/done`, { method: 'POST' })
}

// Read the store again and settle a needs_check action (done / failed / undone).
export function reconcileAction(storeId: string, id: string): Promise<Action> {
  return request<Action>(`/api/stores/${storeId}/actions/${id}/reconcile`, { method: 'POST' })
}
