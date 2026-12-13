import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { LanguageSwitcher } from '@/components/LanguageSwitcher'

function App() {
  const { t } = useTranslation()

  return (
    <main className="flex min-h-screen flex-col items-center gap-8 p-6">
      {/* Logical classes (ms-, text-start...) so the layout mirrors in RTL */}
      <div className="flex w-full max-w-2xl justify-end">
        <LanguageSwitcher />
      </div>
      <section className="flex w-full max-w-2xl flex-col items-start gap-4 text-start">
        <p className="text-sm font-medium text-muted-foreground">{t('app.name')}</p>
        <h1 className="text-3xl font-semibold">{t('app.title')}</h1>
        <p className="text-muted-foreground">{t('app.description')}</p>
        <Button>{t('actions.getStarted')}</Button>
      </section>
    </main>
  )
}

export default App
