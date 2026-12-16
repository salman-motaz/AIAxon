// Store members and invitations (M-1.2). Errors are ApiError codes such as
// "already_member"; the screens translate them.

import { request } from '@/api/decisions'

export type Member = {
  id: string
  email: string
  created_at: string
}

export type Invite = {
  id: string
  email: string
  created_at: string
  expires_at: string
}

// Only the answer to creating an invite has the link: the server keeps no copy of it.
export type NewInvite = {
  id: string
  email: string
  expires_at: string
  link: string
}

function postJson(body: object): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

export function listMembers(storeId: string): Promise<Member[]> {
  return request<Member[]>(`/api/stores/${storeId}/members`)
}

export function listInvites(storeId: string): Promise<Invite[]> {
  return request<Invite[]>(`/api/stores/${storeId}/invites`)
}

export function createInvite(storeId: string, email: string): Promise<NewInvite> {
  return request<NewInvite>(`/api/stores/${storeId}/invites`, postJson({ email }))
}

export function cancelInvite(storeId: string, id: string): Promise<void> {
  return request<void>(`/api/stores/${storeId}/invites/${id}`, { method: 'DELETE' })
}

// `invite` is the "<store id>.<token>" value from the link's ?invite=. It goes in a POST
// body, never in a URL, so it does not end up in server logs or browser history.

// Which store the invite is for, to ask "Join store X?" first. Changes nothing.
export function previewInvite(invite: string): Promise<{ store_id: string; name: string }> {
  return request('/api/invites/preview', postJson({ invite }))
}

export function acceptInvite(invite: string): Promise<{ store_id: string; name: string }> {
  return request('/api/invites/accept', postJson({ invite }))
}
