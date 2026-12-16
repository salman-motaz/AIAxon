import { useTranslation } from 'react-i18next'
import { LanguageSwitcher } from '@/components/LanguageSwitcher'
import { DecisionsList } from '@/components/DecisionsList'

function App() {
  const { t } = useTranslation()

  return (
    <main className="flex min-h-screen flex-col items-center gap-8 p-6">
      {/* Logical classes (ms-, text-start...) so the layout mirrors in RTL */}
      <header className="flex w-full max-w-2xl items-center justify-between">
        <h1 className="text-xl font-semibold">{t('app.name')}</h1>
        <LanguageSwitcher />
      </header>
      <section className="flex w-full max-w-2xl flex-col gap-4 text-start">
        <h2 className="text-2xl font-semibold">{t('decisions.title')}</h2>
        <DecisionsList />
      </section>
    </main>
  )
}

export default App
