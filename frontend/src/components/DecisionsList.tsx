import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  approveDecision,
  ApiError,
  listDecisions,
  listStores,
  rejectDecision,
  type Decision,
} from '@/api/decisions'
import { DecisionCard } from '@/components/DecisionCard'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string; decisions: Decision[] }

export function DecisionsList() {
  const { t } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set())
  // Error code per decision id (from a failed approve / reject)
  const [cardErrors, setCardErrors] = useState<Record<string, string>>({})

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const stores = await listStores()
        if (stores.length === 0) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        // Which store: ?store=<id> in the address if it is one of the account's stores
        // (make seed-decisions prints this address), otherwise the first one the API
        // returns (oldest). A real store picker comes later with login and statistics.
        const wanted = new URLSearchParams(window.location.search).get('store')
        const store = stores.find((s) => s.id === wanted) ?? stores[0]
        const decisions = await listDecisions(store.id)
        if (!cancelled) setLoad({ state: 'ready', storeId: store.id, decisions })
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
  function errorText(code: string): string {
    return t(`decisions.errors.${code}`, { defaultValue: t('decisions.errors.unknown') })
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

  if (load.state === 'loading') return <p>{t('decisions.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>
  if (load.state === 'no-store') return <p>{t('decisions.noStore')}</p>
  if (load.decisions.length === 0) return <p>{t('decisions.empty')}</p>

  const { storeId } = load
  return (
    <div className="flex w-full flex-col gap-4">
      {load.decisions.map((d) => (
        <DecisionCard
          key={d.id}
          decision={d}
          busy={busyIds.has(d.id)}
          error={cardErrors[d.id] ? errorText(cardErrors[d.id]) : null}
          onApprove={() => decide(storeId, d.id, approveDecision)}
          onReject={() => decide(storeId, d.id, rejectDecision)}
        />
      ))}
    </div>
  )
}
