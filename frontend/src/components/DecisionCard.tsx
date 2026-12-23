import { useTranslation } from 'react-i18next'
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
}

export function DecisionCard({ decision, busy, error, onApprove, onReject }: Props) {
  const { t, i18n } = useTranslation()
  const loss = decision.reason === 'loss'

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

      {decision.explanation && <p>{decision.explanation}</p>}

      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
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
