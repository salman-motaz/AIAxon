import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { chooseStore, listStores } from '@/api/decisions'

// Shown above every screen when the chosen store is the demo store (platform 'demo'):
// its numbers are made up and must never be taken for a real store's (final review I-6).
export function DemoStoreBanner() {
  const { t } = useTranslation()
  const [demo, setDemo] = useState(false)

  useEffect(() => {
    let cancelled = false
    listStores()
      .then((stores) => {
        if (!cancelled) setDemo(chooseStore(stores)?.platform === 'demo')
      })
      .catch(() => {
        // The banner is a label only: without it the screens still work.
      })
    return () => {
      cancelled = true
    }
  }, [])

  if (!demo) return null
  return (
    <p
      role="note"
      className="w-full rounded-md border border-amber-400 bg-amber-50 px-3 py-2 text-sm font-medium text-amber-950"
    >
      {t('app.demoBanner')}
    </p>
  )
}
