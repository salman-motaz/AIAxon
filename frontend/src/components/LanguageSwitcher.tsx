import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { LANGUAGES } from '@/i18n'

export function LanguageSwitcher() {
  const { t, i18n } = useTranslation()

  return (
    <div role="group" aria-label={t('language.label')} className="flex gap-2">
      {LANGUAGES.map((lang) => (
        <Button
          key={lang}
          lang={lang}
          type="button"
          size="sm"
          variant={i18n.language === lang ? 'default' : 'outline'}
          aria-pressed={i18n.language === lang}
          onClick={() => i18n.changeLanguage(lang)}
        >
          {t(`language.${lang}`)}
        </Button>
      ))}
    </div>
  )
}
