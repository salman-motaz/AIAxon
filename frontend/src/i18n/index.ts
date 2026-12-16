import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import he from './locales/he.json'
import ar from './locales/ar.json'
import en from './locales/en.json'

export const LANGUAGES = ['he', 'ar', 'en'] as const
export type Language = (typeof LANGUAGES)[number]

export const DEFAULT_LANGUAGE: Language = 'he'
export const STORAGE_KEY = 'aiaxon.lang'

// Hebrew and Arabic are written right-to-left, English left-to-right.
export function directionOf(lang: string): 'rtl' | 'ltr' {
  return lang === 'he' || lang === 'ar' ? 'rtl' : 'ltr'
}

function isLanguage(value: unknown): value is Language {
  return LANGUAGES.includes(value as Language)
}

// The saved language, or Hebrew if nothing valid is saved.
function readSavedLanguage(): Language {
  // Some browsers block storage (private mode, blocked site data) and throw.
  // The app must still start, so fall back to Hebrew.
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    return isLanguage(saved) ? saved : DEFAULT_LANGUAGE
  } catch {
    return DEFAULT_LANGUAGE
  }
}

// Keep <html> in step with the language so the whole page mirrors in RTL.
function applyToDocument(lang: string) {
  document.documentElement.lang = lang
  document.documentElement.dir = directionOf(lang)
}

i18n.use(initReactI18next).init({
  resources: {
    he: { translation: he },
    ar: { translation: ar },
    en: { translation: en },
  },
  lng: readSavedLanguage(),
  fallbackLng: DEFAULT_LANGUAGE,
  supportedLngs: LANGUAGES,
  interpolation: { escapeValue: false }, // React already escapes
})

applyToDocument(i18n.language)

i18n.on('languageChanged', (lang) => {
  applyToDocument(lang)
  // Saving is a convenience only; if storage is blocked, just skip it.
  try {
    localStorage.setItem(STORAGE_KEY, lang)
  } catch {
    // ignore
  }
})

export default i18n
