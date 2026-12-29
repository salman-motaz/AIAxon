import { useTranslation } from 'react-i18next'
import { canUndo, type ActionBrief } from '@/api/actions'
import { Button } from '@/components/ui/button'

type Props = {
  action: ActionBrief
  busy: boolean
  onUndo: () => void
  onDone: () => void
  onCheck: () => void // read the store again (needs_check)
}

// What happened in the store, in words, and the one thing the owner can do next:
// Undo a change we made, "I did it" for something only the owner can do, or "Check the
// store again" when we could not tell what the store has (needs_check).
export function ActionStatus({ action, busy, onUndo, onDone, onCheck }: Props) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-wrap items-center gap-2">
      <p role="status" className="text-sm">
        {t(`actions.status.${action.status}`, { defaultValue: action.status })}
        {action.error && (
          <span className="ms-1 text-destructive">
            {t(`actions.errors.${action.error}`, { defaultValue: t('actions.errors.unknown') })}
          </span>
        )}
      </p>
      {canUndo(action) && (
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={onUndo}>
          {t('actions.undo')}
        </Button>
      )}
      {action.status === 'needs_check' && (
        <Button type="button" size="sm" disabled={busy} onClick={onCheck}>
          {t('actions.check')}
        </Button>
      )}
      {action.status === 'waiting_owner' && (
        <Button type="button" size="sm" disabled={busy} onClick={onDone}>
          {t('actions.iDidIt')}
        </Button>
      )}
    </div>
  )
}
