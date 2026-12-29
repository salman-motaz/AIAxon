import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import i18n, { directionOf, STORAGE_KEY } from './i18n'
import he from './i18n/locales/he.json'
import ar from './i18n/locales/ar.json'
import en from './i18n/locales/en.json'

const html = document.documentElement

// Reset language and storage so tests do not affect each other.
beforeEach(async () => {
  // These tests are about language: someone is logged in, and the decisions screen
  // just gets an empty store list.
  const account = JSON.stringify({ id: 'a1', email: 'owner@example.com', display_name: null })
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => Promise.resolve(new Response(url === '/api/auth/me' ? account : '[]'))),
  )
  localStorage.clear()
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  localStorage.clear()
  vi.unstubAllGlobals()
})

function pressed(name: string) {
  return screen.getByRole('button', { name }).getAttribute('aria-pressed')
}

describe('language switcher', () => {
  it('renders Hebrew and RTL by default', async () => {
    render(<App />)
    expect(html).toHaveAttribute('lang', 'he')
    expect(html).toHaveAttribute('dir', 'rtl')
    expect(await screen.findByRole('heading', { name: he.stats.title })).toBeInTheDocument()
    expect(pressed('עברית')).toBe('true')
  })

  it('switches to Arabic (RTL)', async () => {
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'العربية' }))
    expect(await screen.findByRole('heading', { name: ar.stats.title })).toBeInTheDocument()
    expect(html).toHaveAttribute('dir', 'rtl')
    expect(html).toHaveAttribute('lang', 'ar')
    expect(pressed('العربية')).toBe('true')
    expect(pressed('עברית')).toBe('false')
  })

  it('switches to English (LTR)', async () => {
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'English' }))
    expect(await screen.findByRole('heading', { name: en.stats.title })).toBeInTheDocument()
    expect(html).toHaveAttribute('dir', 'ltr')
    expect(html).toHaveAttribute('lang', 'en')
    expect(pressed('English')).toBe('true')
  })

  it('switches back to Hebrew (RTL)', async () => {
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'English' }))
    fireEvent.click(screen.getByRole('button', { name: 'עברית' }))
    expect(html).toHaveAttribute('dir', 'rtl')
    expect(html).toHaveAttribute('lang', 'he')
    expect(await screen.findByRole('heading', { name: he.stats.title })).toBeInTheDocument()
  })

  it('saves the chosen language', () => {
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'العربية' }))
    expect(localStorage.getItem(STORAGE_KEY)).toBe('ar')
  })
})

describe('tab in the address', () => {
  afterEach(() => window.history.replaceState(null, '', '/'))

  it('opens the decisions tab from the link in an alert email', async () => {
    window.history.replaceState(null, '', '/?tab=decisions')
    render(<App />)
    expect(await screen.findByRole('heading', { name: he.decisions.title })).toBeInTheDocument()
    expect(pressed(he.nav.decisions)).toBe('true')
  })

  it('opens statistics for an unknown tab', async () => {
    window.history.replaceState(null, '', '/?tab=nope')
    render(<App />)
    expect(await screen.findByRole('heading', { name: he.stats.title })).toBeInTheDocument()
  })
})

describe('saved language on start', () => {
  // The i18n module reads localStorage when it loads, so load it again fresh.
  async function loadFresh() {
    // Re-imports our i18n module (re-runs init and reads localStorage). i18next itself is likely the same
    // instance, so an extra languageChanged listener is added; that is harmless.
    vi.resetModules()
    return (await import('./i18n')).default
  }

  it('restores a valid saved language', async () => {
    localStorage.setItem(STORAGE_KEY, 'en')
    const fresh = await loadFresh()
    expect(fresh.language).toBe('en')
    expect(html).toHaveAttribute('dir', 'ltr')
    expect(html).toHaveAttribute('lang', 'en')
  })

  it('falls back to Hebrew for an invalid saved value', async () => {
    localStorage.setItem(STORAGE_KEY, 'fr')
    const fresh = await loadFresh()
    expect(fresh.language).toBe('he')
    expect(html).toHaveAttribute('dir', 'rtl')
  })
})

describe('blocked storage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('still starts in Hebrew when reading storage throws', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    // Re-imports our i18n module (re-runs init and reads localStorage). i18next itself is likely the same
    // instance, so an extra languageChanged listener is added; that is harmless.
    vi.resetModules()
    const fresh = (await import('./i18n')).default
    expect(fresh.language).toBe('he')
    expect(html).toHaveAttribute('dir', 'rtl')
  })

  it('still switches language when saving to storage throws', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'English' }))
    expect(html).toHaveAttribute('lang', 'en')
    expect(await screen.findByRole('heading', { name: en.stats.title })).toBeInTheDocument()
  })
})

describe('directionOf', () => {
  it('maps each language to its direction', () => {
    expect(directionOf('he')).toBe('rtl')
    expect(directionOf('ar')).toBe('rtl')
    expect(directionOf('en')).toBe('ltr')
  })
})

describe('locale files', () => {
  // Lists every key path, e.g. "app.title", so files can be compared.
  // Plural forms ("x_one", "x_few"...) count as the key "x": each language has its own
  // set of forms (Arabic has six, English two), so only the base key is compared.
  function keysOf(obj: object, prefix = ''): string[] {
    const keys = Object.entries(obj).flatMap(([k, v]) =>
      typeof v === 'object' ? keysOf(v, `${prefix}${k}.`) : [`${prefix}${k.replace(/_(zero|one|two|few|many|other)$/, '')}`],
    )
    return [...new Set(keys)]
  }

  it('have exactly the same keys in he, ar and en', () => {
    const heKeys = keysOf(he).sort()
    expect(keysOf(ar).sort()).toEqual(heKeys)
    expect(keysOf(en).sort()).toEqual(heKeys)
  })

  it('use the same native name for each language in every file', () => {
    for (const lang of ['he', 'ar', 'en'] as const) {
      expect(ar.language[lang]).toBe(he.language[lang])
      expect(en.language[lang]).toBe(he.language[lang])
    }
  })
})
