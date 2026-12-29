import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  listActions,
  markActionDone,
  reconcileAction,
  undoAction,
  type Action,
  type DiscountImpact,
} from '@/api/actions'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import { ActionStatus } from '@/components/ActionStatus'
import { formatMoney, statusBorder } from '@/lib/actionDisplay'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; storeId: string; actions: Action[] }

// The change log (M-3.5, M-3.6): everything approving a decision did, newest first. Each
// change shows the price before and after, its status in words, and Undo while it can be
// undone; ask-the-owner items get "I did it". The steps are folded away under each one.
export function ActionsScreen() {
  const { t, i18n } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })
  const [busy, setBusy] = useState<string | null>(null)
  const [errors, setErrors] = useState<Record<string, string>>({})

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const actions = await listActions(store.id)
        if (!cancelled) setLoad({ state: 'ready', storeId: store.id, actions })
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  function errorText(code: string): string {
    return t(`actions.errors.${code}`, { defaultValue: t('actions.errors.unknown') })
  }

  if (load.state === 'loading') return <p>{t('actions.loading')}</p>
  if (load.state === 'error') return <p role="alert">{errorText(load.code)}</p>
  if (load.state === 'no-store') return <p>{t('actions.noStore')}</p>

  const { storeId } = load

  async function run(id: string, call: typeof undoAction) {
    setBusy(id)
    setErrors((prev) => ({ ...prev, [id]: '' }))
    try {
      const updated = await call(storeId, id)
      setLoad((prev) =>
        prev.state === 'ready'
          ? {
              ...prev,
              // The answer of undo / done has no impact (only the list computes it): keep it.
              actions: prev.actions.map((a) => (a.id === id ? { ...updated, impact: updated.impact ?? a.impact } : a)),
            }
          : prev,
      )
    } catch (e) {
      setErrors((prev) => ({ ...prev, [id]: e instanceof ApiError ? e.code : 'unknown' }))
    } finally {
      setBusy(null)
    }
  }

  const when = (iso: string) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(iso))

  return (
    <div className="flex w-full flex-col gap-4">
      <h2 className="text-2xl font-semibold">{t('actions.title')}</h2>
      <p className="text-sm text-muted-foreground">{t('actions.intro')}</p>
      {load.actions.length === 0 ? (
        <p>{t('actions.empty')}</p>
      ) : (
        <ol className="flex flex-col gap-3">
          {load.actions.map((a) => {
            const s = a.summary
            return (
              <li
                key={a.id}
                aria-label={t(`actions.kind.${a.kind}`)}
                className={`flex flex-col gap-2 rounded-md border border-s-4 p-3 text-start ${statusBorder(a.status)}`}
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="font-semibold">
                    {t(`actions.kind.${a.kind}`)}
                    {a.product_title && <span className="ms-2 font-normal">{a.product_title}</span>}
                  </h3>
                  <time dateTime={a.created_at} className="text-sm text-muted-foreground">
                    {when(a.created_at)}
                  </time>
                </div>
                {a.decision_reason && (
                  <p className="text-sm text-muted-foreground">
                    {t(`decisions.reason.${a.decision_reason}`, { defaultValue: a.decision_reason })}
                  </p>
                )}
                {a.kind === 'bundle' && s.bundle_title && (
                  <p>{t('actions.bundleLine', { title: s.bundle_title })}</p>
                )}
                {s.price_after && a.kind !== 'ask_owner' && (
                  // The old price struck through, the new one bold: the change in one line.
                  <p className="flex flex-wrap items-baseline gap-2 text-lg" data-testid="price-change">
                    {s.price_before && (
                      <>
                        <span className="sr-only">{t('actions.priceBefore')}</span>
                        <del className="text-muted-foreground">{formatMoney(s.price_before, i18n.language)}</del>
                        <span aria-hidden="true">{i18n.dir() === 'rtl' ? '←' : '→'}</span>
                      </>
                    )}
                    <span className="sr-only">{t('actions.priceAfter')}</span>
                    <strong>{formatMoney(s.price_after, i18n.language)}</strong>
                    {s.variants > 1 && (
                      <span className="text-sm text-muted-foreground">
                        {t('actions.variantCount', { count: s.variants })}
                      </span>
                    )}
                  </p>
                )}
                {a.impact && <ImpactLine impact={a.impact} />}
                <ActionStatus
                  action={a}
                  busy={busy === a.id}
                  onUndo={() => run(a.id, undoAction)}
                  onDone={() => run(a.id, markActionDone)}
                  onCheck={() => run(a.id, reconcileAction)}
                />
                {errors[a.id] && (
                  <p role="alert" className="text-sm text-destructive">
                    {errorText(errors[a.id])}
                  </p>
                )}
                {a.events.length > 0 && (
                  <details className="text-sm">
                    <summary className="cursor-pointer text-muted-foreground">{t('actions.steps')}</summary>
                    <ul className="mt-1 flex flex-col gap-0.5 ps-4">
                      {a.events.map((e, i) => (
                        <li key={i}>
                          <time dateTime={e.at} className="text-muted-foreground">
                            {when(e.at)}
                          </time>{' '}
                          {t(`actions.event.${e.event}`, { defaultValue: e.event })}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}

// What a discount really did so far (M-6.1), always called an estimate. An unknown one says
// why instead of showing a number (an out-of-stock shelf would read as "it lost sales").
function ImpactLine({ impact }: { impact: DiscountImpact }) {
  const { t, i18n } = useTranslation()
  const units = (value: string, sign = false, digits = 1) =>
    new Intl.NumberFormat(i18n.language, {
      maximumFractionDigits: digits,
      signDisplay: sign ? 'exceptZero' : 'auto',
    }).format(Number(value))
  return (
    <section
      aria-label={t('actions.impact.title')}
      data-testid="discount-impact"
      className="rounded-md bg-muted/50 p-2 text-sm"
    >
      <h4 className="font-medium">{t('actions.impact.title')}</h4>
      {impact.known && impact.impact && impact.expected_units && impact.baseline_per_day ? (
        <>
          <p>
            {t('actions.impact.known', {
              actual: impact.actual_units,
              days: impact.usable_days_during,
              expected: units(impact.expected_units),
              perDay: units(impact.baseline_per_day, false, 2),
              impact: units(impact.impact, true),
            })}
          </p>
          <p className="text-muted-foreground">{t('actions.impact.note')}</p>
        </>
      ) : (
        <p className="text-muted-foreground">
          {t(`actions.impact.reason.${impact.reason ?? 'too_short'}`)}
        </p>
      )}
    </section>
  )
}
