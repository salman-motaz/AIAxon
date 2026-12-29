import { useTranslation } from 'react-i18next'
import { ActionStatus } from '@/components/ActionStatus'
import { Button } from '@/components/ui/button'
import type { Decision, DecisionNumber } from '@/api/decisions'

// Formats a decimal string for display only. The value comes from the backend as a string;
// Number() is used here just to show it, never to calculate.
// We show exactly the digits the string has ("117.00" stays 117.00, "14.155" stays 14.155):
// min and max fraction digits are both set to the string's own decimals, so nothing is rounded.
function formatNumber(n: DecisionNumber, language: string): string {
  const decimals = n.value.includes('.') ? n.value.split('.')[1].length : 0
  const digits = { minimumFractionDigits: decimals, maximumFractionDigits: decimals }
  // Display only: Number() is exact up to ~15 significant digits, far more than store amounts need.
  const value = Number(n.value)
  switch (n.unit) {
    case 'ILS':
      return new Intl.NumberFormat(language, { style: 'currency', currency: 'ILS', ...digits }).format(value)
    case 'percent':
      return new Intl.NumberFormat(language, digits).format(value) + '%'
    default: // 'units' and 'days'
      return new Intl.NumberFormat(language, digits).format(value)
  }
}

type Props = {
  decision: Decision
  busy: boolean
  error: string | null // translated message, or null
  onApprove: () => void
  onReject: () => void
  onUndo: () => void // undo the change approving it made in the store (M-3.5)
  onDone: () => void // "I did it" for an ask-the-owner action
  onCheck: () => void // read the store again for a needs_check action
  draftWriter?: boolean // the explanation is the FAKE draft writer's, not an AI model's
}

// Shopify names the only variant of a product "Default Title": it says nothing to the owner.
const NO_VARIANT_NAME = 'Default Title'

export function DecisionCard({
  decision,
  busy,
  error,
  onApprove,
  onReject,
  onUndo,
  onDone,
  onCheck,
  draftWriter = false,
}: Props) {
  const { t, i18n } = useTranslation()
  const loss = decision.reason === 'loss'
  const variant =
    decision.variant_title && decision.variant_title !== NO_VARIANT_NAME ? decision.variant_title : null

  return (
    // A loss gets a red border too, but the words in the reason line are what says it
    // (colour alone is not enough for everyone).
    <article
      className={`flex flex-col gap-3 rounded-lg border p-4 text-start ${loss ? 'border-destructive' : ''}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        {/* One heading per card: the type. The product and the reason are lines under it. */}
        <h3 className="text-lg font-semibold">{t(`decisions.type.${decision.type}`)}</h3>
        <div className="flex gap-2 text-sm">
          <span className="rounded bg-muted px-2 py-0.5">
            {t('decisions.confidenceLine', {
              level: t(`decisions.confidence.${decision.confidence}`),
            })}
          </span>
          <span className="rounded bg-muted px-2 py-0.5">
            {t(`decisions.status.${decision.status}`)}
          </span>
        </div>
      </div>

      {(decision.product_title || decision.reason) && (
        <div className="flex flex-wrap items-center gap-2">
          {decision.product_title && <p className="font-medium">{decision.product_title}</p>}
          {variant && (
            <span className="text-sm text-muted-foreground">{t('decisions.variantLine', { variant })}</span>
          )}
          {decision.related_product_title && (
            <span className="text-sm">
              {t('decisions.bundleWith', { product: decision.related_product_title })}
            </span>
          )}
          {decision.reason && (
            // Unknown reason (newer API): show the raw code instead of crashing.
            <span
              className={`rounded px-2 py-0.5 text-sm ${loss ? 'bg-destructive/10 font-semibold text-destructive' : 'bg-muted'}`}
            >
              {t(`decisions.reason.${decision.reason}`, { defaultValue: decision.reason })}
            </span>
          )}
        </div>
      )}

      <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1">
        {decision.numbers.map((n) => (
          <div key={n.name} className="contents">
            {/* No translation for this name: show the raw name instead of crashing */}
            <dt className="text-muted-foreground">
              {t(`decisions.numbers.${n.name}`, { defaultValue: n.name })}
            </dt>
            <dd className="font-medium">{formatNumber(n, i18n.language)}</dd>
          </div>
        ))}
      </dl>

      {decision.season_unknown && (
        // Words, not colour only: the order was not checked against a season.
        <p role="note" className="rounded bg-muted px-2 py-1 text-sm">
          {t('decisions.notes.season_unknown')}
        </p>
      )}

      {decision.explanation && <p>{decision.explanation}</p>}
      {decision.explanation && draftWriter && (
        <p role="note" className="text-xs text-muted-foreground">
          {t('decisions.notes.draft_writer')}
        </p>
      )}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}

      {decision.action && (
        <ActionStatus
          action={decision.action}
          busy={busy}
          onUndo={onUndo}
          onDone={onDone}
          onCheck={onCheck}
        />
      )}

      {decision.status === 'pending' && (
        <div className="flex gap-2">
          <Button type="button" disabled={busy} onClick={onApprove}>
            {t('decisions.approve')}
          </Button>
          <Button type="button" variant="outline" disabled={busy} onClick={onReject}>
            {t('decisions.reject')}
          </Button>
        </div>
      )}
    </article>
  )
}
