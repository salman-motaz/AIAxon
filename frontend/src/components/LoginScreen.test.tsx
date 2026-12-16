import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'
import { LoginScreen } from '@/components/LoginScreen'
import i18n from '@/i18n'
import he from '@/i18n/locales/he.json'
import ar from '@/i18n/locales/ar.json'

const ACCOUNT = { id: 'a1', email: 'owner@example.com', display_name: null }

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

// Fake fetch for the login calls. "answer" decides what login / signup return.
function mockAuth(
  opts: { google?: boolean; answer?: () => Promise<Response>; loggedIn?: boolean } = {},
) {
  let loggedIn = opts.loggedIn ?? false
  const fn = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/auth/providers') return json({ google: opts.google ?? false })
    if (url === '/api/auth/me') {
      return loggedIn ? json(ACCOUNT) : json({ detail: 'not_logged_in' }, 401)
    }
    if (url === '/api/auth/login' || url === '/api/auth/signup') {
      if (opts.answer) return opts.answer()
      loggedIn = true
      return json(ACCOUNT)
    }
    if (url === '/api/auth/logout' && init?.method === 'POST') {
      loggedIn = false
      return Promise.resolve(new Response(null, { status: 204 }))
    }
    if (url === '/api/stores/connect/finish') {
      return json({ connected: true, store_id: 's1', store: 'aiaxon-dev.myshopify.com' })
    }
    return json([]) // /api/stores: no store yet
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

function fillIn(email: string, password: string) {
  fireEvent.change(screen.getByLabelText(he.login.email), { target: { value: email } })
  fireEvent.change(screen.getByLabelText(he.login.password), { target: { value: password } })
}

beforeEach(async () => {
  localStorage.clear()
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

describe('login screen', () => {
  it('logs in with email and password and reports the account', async () => {
    const fn = mockAuth()
    const onLoggedIn = vi.fn()
    render(<LoginScreen onLoggedIn={onLoggedIn} />)

    fillIn('owner@example.com', 'secret password')
    fireEvent.click(screen.getByRole('button', { name: he.login.signIn }))

    await waitFor(() => expect(onLoggedIn).toHaveBeenCalledWith(ACCOUNT))
    const [, init] = fn.mock.calls.find(([url]) => url === '/api/auth/login')!
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({
      email: 'owner@example.com',
      password: 'secret password',
    })
  })

  it('shows the translated error code when the password is wrong', async () => {
    mockAuth({ answer: () => json({ detail: 'invalid_credentials' }, 401) })
    render(<LoginScreen onLoggedIn={vi.fn()} />)

    fillIn('owner@example.com', 'wrong password')
    fireEvent.click(screen.getByRole('button', { name: he.login.signIn }))

    expect(await screen.findByRole('alert')).toHaveTextContent(he.login.errors.invalid_credentials)
  })

  it('switches to "create account" and signs up', async () => {
    const fn = mockAuth({ answer: () => json({ detail: 'email_taken' }, 409) })
    render(<LoginScreen onLoggedIn={vi.fn()} />)

    fireEvent.click(screen.getByRole('button', { name: he.login.toSignUp }))
    expect(screen.getByRole('heading', { name: he.login.signUpTitle })).toBeInTheDocument()
    fillIn('owner@example.com', 'secret password')
    fireEvent.click(screen.getByRole('button', { name: he.login.signUp }))

    expect(await screen.findByRole('alert')).toHaveTextContent(he.login.errors.email_taken)
    expect(fn.mock.calls.map((c) => c[0])).toContain('/api/auth/signup')
  })

  it('hides the Google button when the server has no Google login', async () => {
    const fn = mockAuth({ google: false })
    render(<LoginScreen onLoggedIn={vi.fn()} />)
    await waitFor(() => expect(fn).toHaveBeenCalledWith('/api/auth/providers', undefined))
    expect(screen.queryByRole('link', { name: he.login.google })).not.toBeInTheDocument()
  })

  it('shows the Google button, which goes to the API start address', async () => {
    mockAuth({ google: true })
    render(<LoginScreen onLoggedIn={vi.fn()} />)
    const link = await screen.findByRole('link', { name: he.login.google })
    expect(link).toHaveAttribute('href', '/api/auth/google/start')
  })

  it('shows the error Google sign-in left in the address', () => {
    window.history.replaceState(null, '', '/?login_error=google_failed')
    mockAuth()
    render(<LoginScreen onLoggedIn={vi.fn()} />)
    expect(screen.getByRole('alert')).toHaveTextContent(he.login.errors.google_failed)
  })

  it('is translated: Arabic', async () => {
    mockAuth()
    await act(() => i18n.changeLanguage('ar'))
    render(<LoginScreen onLoggedIn={vi.fn()} />)
    expect(screen.getByRole('heading', { name: ar.login.signInTitle })).toBeInTheDocument()
    expect(screen.getByLabelText(ar.login.password)).toHaveAttribute('type', 'password')
  })
})

describe('App and login', () => {
  it('shows the login screen when nobody is logged in', async () => {
    mockAuth()
    render(<App />)
    expect(await screen.findByRole('heading', { name: he.login.signInTitle })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: he.decisions.title })).not.toBeInTheDocument()
  })

  it('shows the app, the email and a logout button when logged in', async () => {
    mockAuth({ loggedIn: true })
    render(<App />)
    expect(await screen.findByRole('heading', { name: he.decisions.title })).toBeInTheDocument()
    expect(screen.getByText(ACCOUNT.email)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: he.login.logout })).toBeInTheDocument()
  })

  it('goes to the app after login, and back to the login screen after logout', async () => {
    const fn = mockAuth()
    render(<App />)

    await screen.findByRole('heading', { name: he.login.signInTitle })
    fillIn('owner@example.com', 'secret password')
    fireEvent.click(screen.getByRole('button', { name: he.login.signIn }))
    expect(await screen.findByRole('heading', { name: he.decisions.title })).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: he.login.logout }))
    expect(await screen.findByRole('heading', { name: he.login.signInTitle })).toBeInTheDocument()
    expect(fn).toHaveBeenCalledWith('/api/auth/logout', { method: 'POST' })
  })

  it('finishes a store connection from ?connect=<id> once, then cleans the address', async () => {
    window.history.replaceState(null, '', '/?connect=pending-1')
    const fn = mockAuth({ loggedIn: true })

    render(<App />)

    expect(await screen.findByRole('status')).toHaveTextContent(he.connect.connected)
    const finishes = fn.mock.calls.filter(([url]) => url === '/api/stores/connect/finish')
    expect(finishes).toHaveLength(1)
    expect(finishes[0][1]?.method).toBe('POST')
    expect(JSON.parse(finishes[0][1]?.body as string)).toEqual({ id: 'pending-1' })
    expect(window.location.search).toBe('')
  })

  it('shows the translated error when finishing the connection is refused', async () => {
    window.history.replaceState(null, '', '/?connect=someone-elses')
    const fn = mockAuth({ loggedIn: true })
    const base = fn.getMockImplementation()!
    fn.mockImplementation((url: string, init?: RequestInit) =>
      url === '/api/stores/connect/finish' ? json({ detail: 'invalid_state' }, 400) : base(url, init),
    )

    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent(he.connect.errors.invalid_state)
    expect(window.location.search).toBe('')
  })

  it('shows ?connect_error= from the callback without calling the API', async () => {
    window.history.replaceState(null, '', '/?connect_error=invalid_callback')
    const fn = mockAuth({ loggedIn: true })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent(he.connect.errors.invalid_callback)
    expect(fn.mock.calls.map((c) => c[0])).not.toContain('/api/stores/connect/finish')
  })

  it('shows a message when the server cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('down'))))
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent(he.login.errors.network)
  })
})
