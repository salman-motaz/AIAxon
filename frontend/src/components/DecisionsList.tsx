import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  approveDecision,
  ApiError,
  chooseStore,
  listDecisions,
  listStores,
  rejectDecision,
  type Decision,
} from '@/api/decisions'
import { markActionDone, reconcileAction, undoAction } from '@/api/actions'
import { getConfig } from '@/api/config'
import { getSeasons } from '@/api/seasons'
import { recordDecisionsOpened } from '@/api/usage'
import { DecisionCard } from '@/components/DecisionCard'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string; decisions: Decision[] }

type Props = {
  onOpenSeasons?: () => void // the banner's button: open the Seasons tab
}

export function DecisionsList({ onOpenSeasons }: Props = {}) {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  // Products with no season the owner confirmed (from the backend); 0 = no banner.
  const [unconfirmed, setUnconfirmed] = useState(0)
  // The explanations come from the FAKE draft writer (GET /config): each card says so.
  const [draftWriter, setDraftWriter] = useState(false)
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set())
  // Error code per decision id (from a failed approve / reject)
  const [cardErrors, setCardErrors] = useState<Record<string, string>>({})

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        // Usage count only (S-4.3): not waited for, and a failure changes nothing here.
        recordDecisionsOpened(store.id).catch(() => {})
        const decisions = await listDecisions(store.id)
        if (!cancelled) setLoad({ state: 'ready', storeId: store.id, decisions })
        try {
          const config = await getConfig()
          if (!cancelled) setDraftWriter(config.explanations_by === 'draft')
        } catch {
          // A label only: without it the decisions still show.
        }
        try {
          const seasons = await getSeasons(store.id)
          const count = Number(seasons.unconfirmed_count)
          if (!cancelled && Number.isInteger(count) && count > 0) setUnconfirmed(count)
        } catch {
          // The banner is a reminder only: without it the decisions still show.
        }
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  // Translated message for an API error code, with a generic fallback.
  // Action codes (executor_disabled, changed_since ...) live under actions.errors.
  function errorText(code: string): string {
    return t(`decisions.errors.${code}`, {
      defaultValue: t(`actions.errors.${code}`, { defaultValue: t('decisions.errors.unknown') }),
    })
  }

  async function decide(storeId: string, id: string, action: typeof approveDecision) {
    setBusyIds((prev) => new Set(prev).add(id))
    // Clear this card's old error before trying again.
    setCardErrors((prev) => ({ ...prev, [id]: '' }))
    try {
      const updated = await action(storeId, id)
      // Replace the card's decision with the one the API returned (new status).
      setLoad((prev) =>
        prev.state === 'ready'
          ? { ...prev, decisions: prev.decisions.map((d) => (d.id === id ? updated : d)) }
          : prev,
      )
    } catch (e) {
      const code = e instanceof ApiError ? e.code : 'unknown'
      setCardErrors((prev) => ({ ...prev, [id]: code }))
      // Our screen was out of date: load the real list so the card shows the real status
      // (a decision that no longer exists disappears).
      if (code === 'decision_already_decided' || code === 'decision_not_found') {
        try {
          const fresh = await listDecisions(storeId)
          setLoad((prev) => (prev.state === 'ready' ? { ...prev, decisions: fresh } : prev))
        } catch {
          // Keep what we have; the error message above is still shown.
        }
      }
    } finally {
      setBusyIds((prev) => {
        const next = new Set(prev)
        next.delete(id)
        return next
      })
    }
  }

  // Undo / "I did it" on the card's action: only the action's status changes on the card.
  async function act(storeId: string, decision: Decision, call: typeof undoAction) {
    if (!decision.action) return
    const { id } = decision
    setBusyIds((prev) => new Set(prev).add(id))
    setCardErrors((prev) => ({ ...prev, [id]: '' }))
    try {
      const a = await call(storeId, decision.action.id)
      const brief = { id: a.id, kind: a.kind, status: a.status, error: a.error }
      setLoad((prev) =>
        prev.state === 'ready'
          ? { ...prev, decisions: prev.decisions.map((d) => (d.id === id ? { ...d, action: brief } : d)) }
          : prev,
      )
    } catch (e) {
      setCardErrors((prev) => ({ ...prev, [id]: e instanceof ApiError ? e.code : 'unknown' }))
    } finally {
      setBusyIds((prev) => {
        const next = new Set(prev)
        next.delete(id)
        return next
      })
    }
  }

  if (load.state === 'loading') return <p>{t('decisions.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>
  if (load.state === 'no-store') return <p>{t('decisions.noStore')}</p>

  // Phase-3 review I-1: say it instead of staying silent. The count comes from code.
  const banner =
    unconfirmed > 0 ? (
      <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-start">
        <p>{t('decisions.seasonsBanner.text', { count: unconfirmed })}</p>
        {onOpenSeasons && (
          <Button type="button" variant="outline" onClick={onOpenSeasons}>
            {t('decisions.seasonsBanner.open')}
          </Button>
        )}
      </div>
    ) : null

  if (load.decisions.length === 0)
    return (
      <div className="flex w-full flex-col gap-4">
        {banner}
        <p>{t('decisions.empty')}</p>
      </div>
    )

  const { storeId } = load
  return (
    <div className="flex w-full flex-col gap-4">
      {banner}
      {load.decisions.map((d) => (
        <DecisionCard
          key={d.id}
          decision={d}
          busy={busyIds.has(d.id)}
          error={cardErrors[d.id] ? errorText(cardErrors[d.id]) : null}
          onApprove={() => decide(storeId, d.id, approveDecision)}
          onReject={() => decide(storeId, d.id, rejectDecision)}
          onUndo={() => act(storeId, d, undoAction)}
          onDone={() => act(storeId, d, markActionDone)}
          onCheck={() => act(storeId, d, reconcileAction)}
          draftWriter={draftWriter}
        />
      ))}
    </div>
  )
}
