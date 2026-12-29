import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { listAlerts, type Alert } from '@/api/alerts'

// The alerts emailed to the store's members (S-3.5), newest first. On the Settings
// screen, under the switch that turns them on.
export function AlertsSent({ storeId }: { storeId: string }) {
  const { t, i18n } = useTranslation()
  const [alerts, setAlerts] = useState<Alert[] | 'error' | null>(null)

  useEffect(() => {
    let cancelled = false
    listAlerts(storeId)
      .then((list) => !cancelled && setAlerts(list))
      .catch(() => !cancelled && setAlerts('error'))
    return () => {
      cancelled = true
    }
  }, [storeId])

  const when = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium', timeStyle: 'short' })

  return (
    <section aria-labelledby="alerts-sent" className="flex flex-col gap-2 border-t pt-4">
      <h3 id="alerts-sent" className="text-lg font-semibold">
        {t('settings.alertsSent.title')}
      </h3>
      {alerts === 'error' && (
        <p role="alert" className="text-sm text-destructive">
          {t('settings.alertsSent.error')}
        </p>
      )}
      {Array.isArray(alerts) && alerts.length === 0 && (
        <p className="text-sm text-muted-foreground">{t('settings.alertsSent.empty')}</p>
      )}
      {Array.isArray(alerts) && alerts.length > 0 && (
        <ul className="flex flex-col gap-2 text-sm">
          {alerts.map((alert, index) => (
            <li key={index} className="flex flex-wrap justify-between gap-x-4">
              <span>
                {t(`settings.alertsSent.kinds.${alert.kind}`)}
                {': '}
                {/* bdi: a title may be in another direction than the page */}
                <bdi>{alert.product_title}</bdi>
                {alert.variant_title !== 'Default Title' && (
                  <>
                    {' ('}
                    <bdi>{alert.variant_title}</bdi>
                    {')'}
                  </>
                )}
              </span>
              <time dateTime={alert.created_at} className="text-muted-foreground">
                {when.format(new Date(alert.created_at))}
              </time>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
