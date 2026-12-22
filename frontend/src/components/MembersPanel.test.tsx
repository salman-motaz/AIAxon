import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '@/App'
import { MembersPanel } from '@/components/MembersPanel'
import i18n from '@/i18n'
import he from '@/i18n/locales/he.json'

const STORE = { id: 's1', platform: 'shopify', platform_store_id: 'x', name: 'Demo store', created_at: '2026-01-01T00:00:00Z' }
const ACCOUNT = { id: 'a1', email: 'owner@example.com', display_name: null }
const MEMBER = { id: 'a1', email: 'owner@example.com', created_at: '2026-01-01T00:00:00Z' }
const PENDING = { id: 'i1', email: 'carol@example.com', created_at: '2026-12-16T00:00:00Z', expires_at: '2026-12-23T00:00:00Z' }
const LINK = 'http://localhost:5173/?invite=s1.secret-token'

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

type Fake = (url: string, init?: RequestInit) => Promise<Response> | undefined

// Fake API: `fake` answers first (undefined = not handled), then sensible defaults.
function mockApi(opts: { loggedIn?: boolean; stores?: unknown[]; fake?: Fake } = {}) {
  let loggedIn = opts.loggedIn ?? true
  let invites = [PENDING]
  const fn = vi.fn((url: string, init?: RequestInit) => {
    const answer = opts.fake?.(url, init)
    if (answer) return answer
    const method = init?.method ?? 'GET'
    if (url === '/api/auth/me') return loggedIn ? json(ACCOUNT) : json({ detail: 'not_logged_in' }, 401)
    if (url === '/api/auth/providers') return json({ google: false })
    if (url === '/api/auth/login') {
      loggedIn = true
      return json(ACCOUNT)
    }
    if (url === '/api/stores') return json(opts.stores ?? [STORE])
    if (url.startsWith('/api/stores/s1/stats')) return json({ detail: 'store_not_found' }, 404)
    if (url === '/api/stores/s1/members') return json([MEMBER])
    if (url === '/api/stores/s1/invites' && method === 'GET') return json(invites)
    if (url === '/api/stores/s1/invites' && method === 'POST') {
      invites = [...invites, { ...PENDING, id: 'i2', email: 'dan@example.com' }]
      return json({ id: 'i2', email: 'dan@example.com', expires_at: '2026-12-23T00:00:00Z', link: LINK })
    }
    if (url === '/api/stores/s1/invites/i1' && method === 'DELETE') {
      invites = invites.filter((i) => i.id !== 'i1')
      return Promise.resolve(new Response(null, { status: 204 }))
    }
    if (url === '/api/invites/preview') return json({ store_id: 's1', name: 'Demo store' })
    if (url === '/api/invites/accept') return json({ store_id: 's1', name: 'Demo store' })
    return json([]) // decisions
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

function calls(fn: ReturnType<typeof mockApi>, url: string, method = 'GET') {
  return fn.mock.calls.filter(([u, init]) => u === url && ((init as RequestInit)?.method ?? 'GET') === method)
}

beforeEach(async () => {
  localStorage.clear()
  sessionStorage.clear()
  window.history.replaceState(null, '', '/')
  await act(() => i18n.changeLanguage('he'))
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sessionStorage.clear()
  window.history.replaceState(null, '', '/')
})

describe('members panel', () => {
  it('shows the members and the waiting invites of the store', async () => {
    mockApi()
    render(<MembersPanel />)
    expect(await screen.findByRole('heading', { name: he.members.title })).toBeInTheDocument()
    expect(await screen.findByText('owner@example.com')).toBeInTheDocument()
    expect(screen.getByText('carol@example.com')).toBeInTheDocument()
  })

  // The team has its own tab, so the panel explains itself instead of staying empty.
  it('says "no store" when the account has no store', async () => {
    mockApi({ stores: [] })
    render(<MembersPanel />)
    expect(await screen.findByText(he.members.noStore)).toBeInTheDocument()
  })

  it('shows a translated error when the store list cannot be loaded', async () => {
    mockApi({ fake: (url) => (url === '/api/stores' ? json({ detail: 'something_new' }, 500) : undefined) })
    render(<MembersPanel />)
    expect(await screen.findByRole('alert')).toHaveTextContent(he.members.errors.unknown)
  })

  it('creates an invite, shows the link and copies it', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const fn = mockApi()
    render(<MembersPanel />)
    fireEvent.change(await screen.findByLabelText(he.members.email), {
      target: { value: 'dan@example.com' },
    })
    fireEvent.click(screen.getByRole('button', { name: he.members.invite }))

    const link = await screen.findByLabelText(he.members.link)
    expect(link).toHaveValue(LINK)
    expect(link).toHaveAttribute('readonly')
    expect(screen.getByText(he.members.sendNote)).toBeInTheDocument()
    const [, init] = calls(fn, '/api/stores/s1/invites', 'POST')[0]
    expect(JSON.parse((init as RequestInit).body as string)).toEqual({ email: 'dan@example.com' })
    expect(await screen.findByText('dan@example.com')).toBeInTheDocument() // list refreshed

    fireEvent.click(screen.getByRole('button', { name: he.members.copy }))
    expect(await screen.findByText(he.members.copied)).toBeInTheDocument()
    expect(writeText).toHaveBeenCalledWith(LINK)
  })

  it('says to copy by hand when the clipboard is not available', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined })
    mockApi()
    render(<MembersPanel />)
    fireEvent.change(await screen.findByLabelText(he.members.email), {
      target: { value: 'dan@example.com' },
    })
    fireEvent.click(screen.getByRole('button', { name: he.members.invite }))
    await screen.findByLabelText(he.members.link)
    fireEvent.click(screen.getByRole('button', { name: he.members.copy }))
    expect(await screen.findByText(he.members.copyFailed)).toBeInTheDocument()
  })

  it('translates an error from the API', async () => {
    mockApi({
      fake: (url, init) =>
        url === '/api/stores/s1/invites' && init?.method === 'POST'
          ? json({ detail: 'already_member' }, 409)
          : undefined,
    })
    render(<MembersPanel />)
    fireEvent.change(await screen.findByLabelText(he.members.email), {
      target: { value: 'owner@example.com' },
    })
    fireEvent.click(screen.getByRole('button', { name: he.members.invite }))
    expect(await screen.findByRole('alert')).toHaveTextContent(he.members.errors.already_member)
    expect(screen.queryByLabelText(he.members.link)).not.toBeInTheDocument()
  })

  it('cancels a waiting invite', async () => {
    const fn = mockApi()
    render(<MembersPanel />)
    const cancel = await screen.findByRole('button', {
      name: he.members.cancelLabel.replace('{{email}}', 'carol@example.com'),
    })
    fireEvent.click(cancel)
    await waitFor(() => expect(screen.queryByText('carol@example.com')).not.toBeInTheDocument())
    expect(calls(fn, '/api/stores/s1/invites/i1', 'DELETE')).toHaveLength(1)
  })
})

describe('opening an invite link', () => {
  const QUESTION = he.invite.confirm.replace('{{name}}', 'Demo store')
  const JOINED = he.invite.joined.replace('{{name}}', 'Demo store')

  function body(init: unknown) {
    return JSON.parse((init as RequestInit).body as string)
  }

  it('asks first, and joins only after Join', async () => {
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    const fn = mockApi()
    render(<App />)

    expect(await screen.findByText(QUESTION)).toBeInTheDocument()
    expect(window.location.search).not.toContain('invite')
    const previewed = calls(fn, '/api/invites/preview', 'POST')
    expect(previewed).toHaveLength(1)
    expect(body(previewed[0][1])).toEqual({ invite: 's1.secret-token' })
    expect(calls(fn, '/api/invites/accept', 'POST')).toHaveLength(0) // nothing joined yet

    fireEvent.click(screen.getByRole('button', { name: he.invite.join }))

    expect(await screen.findByText(JOINED)).toBeInTheDocument()
    const accepted = calls(fn, '/api/invites/accept', 'POST')
    expect(accepted).toHaveLength(1)
    expect(body(accepted[0][1])).toEqual({ invite: 's1.secret-token' })
    expect(screen.queryByText(QUESTION)).not.toBeInTheDocument()
    await waitFor(() => expect(calls(fn, '/api/stores').length).toBeGreaterThan(1)) // reloaded (one screen open at a time)
    expect(sessionStorage.length).toBe(0)
  })

  it('"Not now" does not join and forgets the invite', async () => {
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    const fn = mockApi()
    render(<App />)
    await screen.findByText(QUESTION)

    fireEvent.click(screen.getByRole('button', { name: he.invite.notNow }))

    await waitFor(() => expect(screen.queryByText(QUESTION)).not.toBeInTheDocument())
    expect(calls(fn, '/api/invites/accept', 'POST')).toHaveLength(0)
    expect(sessionStorage.length).toBe(0)
  })

  it('shows why the invite cannot be used, without asking', async () => {
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    const fn = mockApi({
      fake: (url) =>
        url === '/api/invites/preview' ? json({ detail: 'invite_for_other_email' }, 403) : undefined,
    })
    render(<App />)
    expect(await screen.findByText(he.invite.errors.invite_for_other_email)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: he.invite.join })).not.toBeInTheDocument()
    expect(calls(fn, '/api/invites/accept', 'POST')).toHaveLength(0)
    expect(sessionStorage.length).toBe(0)
  })

  it('shows an error when joining fails', async () => {
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    mockApi({
      fake: (url) =>
        url === '/api/invites/accept' ? json({ detail: 'invalid_invite' }, 400) : undefined,
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: he.invite.join }))
    expect(await screen.findByText(he.invite.errors.invalid_invite)).toBeInTheDocument()
  })

  it('keeps the invite through login and asks right after', async () => {
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    const fn = mockApi({ loggedIn: false })
    render(<App />)

    expect(await screen.findByText(he.invite.signInToJoin)).toBeInTheDocument()
    expect(window.location.search).not.toContain('invite')
    expect(calls(fn, '/api/invites/preview', 'POST')).toHaveLength(0)

    fireEvent.change(screen.getByLabelText(he.login.email), { target: { value: 'owner@example.com' } })
    fireEvent.change(screen.getByLabelText(he.login.password), { target: { value: 'long enough' } })
    fireEvent.click(screen.getByRole('button', { name: he.login.signIn }))

    fireEvent.click(await screen.findByRole('button', { name: he.invite.join }))
    expect(await screen.findByText(JOINED)).toBeInTheDocument()
    expect(calls(fn, '/api/invites/accept', 'POST')).toHaveLength(1)
  })

  it('keeps the invite for after a page change (Google sign-in) in sessionStorage', async () => {
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    mockApi({ loggedIn: false })
    const { unmount } = render(<App />)
    await screen.findByText(he.invite.signInToJoin)
    unmount() // the browser leaves for Google ...

    mockApi({ loggedIn: true }) // ... and comes back logged in, without ?invite=
    render(<App />)
    expect(await screen.findByText(QUESTION)).toBeInTheDocument()
  })

  it('still works when the browser blocks sessionStorage', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    window.history.replaceState(null, '', '/?invite=s1.secret-token')
    const fn = mockApi()
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: he.invite.join }))
    expect(await screen.findByText(JOINED)).toBeInTheDocument()
    expect(calls(fn, '/api/invites/accept', 'POST')).toHaveLength(1)
  })
})
