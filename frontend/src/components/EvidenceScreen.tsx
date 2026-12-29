import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, chooseStore, listStores } from '@/api/decisions'
import { getDecisionUsage, getWeeklyUsage, type Counts, type DecisionUsage, type WeekUsage } from '@/api/usage'
import { Button } from '@/components/ui/button'

type Load =
  | { state: 'loading' }
  | { state: 'error'; code: string }
  | { state: 'no-store' }
  | { state: 'ready'; usage: DecisionUsage; weeks: WeekUsage[] }

type Props = {
  onOpenDecisions?: () => void // the empty state's button: open the Decisions tab
}

// Narrow cells so four numbers and a name fit a phone; numbers line up (tabular-nums).
const HEAD = 'px-1.5 py-2 text-end align-bottom font-medium sm:px-3'
const CELL = 'px-1.5 py-2 text-end tabular-nums sm:px-3'
const NAME = 'py-2 pe-1.5 text-start'

// The owner-review numbers (S-4.3, M-5.4): what was answered to the decisions, per type and
// per week. Every number comes from the API; clicks are not proof the decisions were right.
export function EvidenceScreen({ onOpenDecisions }: Props = {}) {
  const { t, i18n } = useTranslation()
  const [load, setLoad] = useState<Load>({ state: 'loading' })

  useEffect(() => {
    let cancelled = false
    async function run() {
      try {
        const store = chooseStore(await listStores())
        if (!store) {
          if (!cancelled) setLoad({ state: 'no-store' })
          return
        }
        const [usage, weekly] = await Promise.all([getDecisionUsage(store.id), getWeeklyUsage(store.id)])
        if (!cancelled) setLoad({ state: 'ready', usage, weeks: weekly.weeks })
      } catch (e) {
        if (!cancelled) setLoad({ state: 'error', code: e instanceof ApiError ? e.code : 'unknown' })
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [])

  if (load.state === 'loading') return <p>{t('evidence.loading')}</p>
  if (load.state === 'error')
    return <p role="alert">{t(`evidence.errors.${load.code}`, { defaultValue: t('evidence.errors.unknown') })}</p>
  if (load.state === 'no-store') return <p>{t('evidence.noStore')}</p>

  const { usage, weeks } = load
  const nothing = usage.total.approved + usage.total.rejected + usage.total.pending === 0 && weeks.length === 0

  const number = new Intl.NumberFormat(i18n.language)
  const percent = (value: string | null) =>
    value === null
      ? '—'
      : new Intl.NumberFormat(i18n.language, { style: 'percent', maximumFractionDigits: 1 }).format(Number(value) / 100)
  // starts_on is a date, not a moment: shown in UTC so the day never shifts.
  const day = (iso: string) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date(iso))

  const countCells = (c: Counts) => (
    <>
      <td className={CELL}>{number.format(c.approved)}</td>
      <td className={CELL}>{number.format(c.rejected)}</td>
      <td className={CELL}>{number.format(c.pending)}</td>
      <td className={`${CELL} font-semibold`}>{percent(c.accepted_percent)}</td>
    </>
  )

  return (
    <div className="flex w-full flex-col gap-4">
      <h2 className="text-2xl font-semibold">{t('evidence.title')}</h2>
      <p className="text-sm text-muted-foreground">{t('evidence.intro')}</p>
      {usage.demo && <p className="rounded-md border p-3 text-sm">{t('evidence.demo')}</p>}

      {nothing ? (
        <div className="flex flex-col items-start gap-2">
          <p>{t('evidence.empty')}</p>
          {onOpenDecisions && (
            <Button type="button" variant="outline" onClick={onOpenDecisions}>
              {t('evidence.openDecisions')}
            </Button>
          )}
        </div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <caption className="pb-1 text-start text-base font-semibold">{t('evidence.byType')}</caption>
              <thead className="border-b">
                <tr>
                  <th scope="col" className={`${NAME} align-bottom font-medium`}>
                    {t('evidence.type')}
                  </th>
                  {(['approved', 'rejected', 'pending', 'accepted'] as const).map((key) => (
                    <th key={key} scope="col" className={HEAD}>
                      {t(`evidence.${key}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y">
                {usage.types.map((row) => (
                  <tr key={row.type}>
                    <th scope="row" className={`${NAME} font-normal`}>
                      {t(`decisions.type.${row.type}`)}
                    </th>
                    {countCells(row)}
                  </tr>
                ))}
              </tbody>
              <tfoot className="border-t-2">
                <tr>
                  <th scope="row" className={`${NAME} font-semibold`}>
                    {t('evidence.total')}
                  </th>
                  {countCells(usage.total)}
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="text-sm text-muted-foreground">{t('evidence.acceptedNote')}</p>

          {weeks.length === 0 ? (
            <p>{t('evidence.noWeeks')}</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <caption className="pb-1 text-start text-base font-semibold">{t('evidence.byWeek')}</caption>
                <thead className="border-b">
                  <tr>
                    <th scope="col" className={`${NAME} align-bottom font-medium`}>
                      {t('evidence.week')}
                    </th>
                    {(['owners', 'approved', 'rejected'] as const).map((key) => (
                      <th key={key} scope="col" className={HEAD}>
                        {t(`evidence.${key}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {weeks.map((w) => (
                    <tr key={w.week}>
                      <th scope="row" className={`${NAME} font-normal`}>
                        {day(w.starts_on)}
                      </th>
                      <td className={CELL}>{number.format(w.owners_approved)}</td>
                      <td className={CELL}>{number.format(w.approved)}</td>
                      <td className={CELL}>{number.format(w.rejected)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  )
}
