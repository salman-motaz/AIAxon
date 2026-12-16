// Login calls. Same origin (/api/...), so the browser sends and keeps the session
// cookie by itself; page scripts never see it (it is HttpOnly).
// Errors are ApiError codes such as "invalid_credentials"; the screen translates them.

import { ApiError, request } from '@/api/decisions'

export type Account = {
  id: string
  email: string
  display_name: string | null
}

export type Providers = {
  google: boolean // show "Continue with Google" only when the server has it set up
}

function postJson(body: object): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

// The logged-in account, or null when nobody is logged in.
export async function me(): Promise<Account | null> {
  try {
    return await request<Account>('/api/auth/me')
  } catch (e) {
    if (e instanceof ApiError && e.code === 'not_logged_in') return null
    throw e
  }
}

export function providers(): Promise<Providers> {
  return request<Providers>('/api/auth/providers')
}

export function signup(email: string, password: string): Promise<Account> {
  return request<Account>('/api/auth/signup', postJson({ email, password }))
}

export function login(email: string, password: string): Promise<Account> {
  return request<Account>('/api/auth/login', postJson({ email, password }))
}

export function logout(): Promise<void> {
  return request<void>('/api/auth/logout', { method: 'POST' })
}
