export const base = (import.meta.env.VITE_API_URL?.trim() || '/api/v1').replace(/\/+$/, '')

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export class Upload {
  constructor(readonly file: File, readonly audience?: string, readonly effectiveDate?: string) {}
}

export async function request<T>(path: string, data?: unknown, signal?: AbortSignal, account?: string): Promise<T> {
  const post = data !== undefined
  const response = await fetch(base + path, {
    signal,
    method: post ? 'POST' : 'GET',
    credentials: 'include',
    cache: 'no-store',
    headers: {
      ...(post ? { 'X-Nova-Client': 'web' } : {}),
      ...(data instanceof Upload ? {
        'Content-Type': data.file.type || 'application/octet-stream',
        'X-File-Name': encodeURIComponent(data.file.name),
        ...(data.effectiveDate ? { 'X-Effective-Date': data.effectiveDate } : {}),
        ...(data.audience ? { 'X-Audience': data.audience } : {}),
      } : post ? { 'Content-Type': 'application/json' } : {}),
      ...(account ? { 'X-Nova-Account': account } : {}),
    },
    body: data instanceof Upload ? data.file : post ? JSON.stringify(data) : undefined,
  })
  if (response.status === 204) return undefined as T
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const message = response.status === 422 && !(data instanceof Upload) ? (path.startsWith('/auth/') ? 'Check the email address and password requirements.' : 'Check the information you entered.')
      : body?.error?.message || 'Could not connect to NovaKnowledge. Please try again.'
    throw new ApiError(response.status, message)
  }
  return body as T
}

export interface Profile {
  id: string
  email: string
  full_name: string | null
  created_at: string
}

export interface Quota {
  remaining: number
  limit: number
  resets_at: string
}

const unauthorized = (e: unknown) => e instanceof ApiError && e.status === 401

// Serialize refreshes across tabs. A second use of a rotated token revokes the login.
export async function withSessionLock<T>(work: () => Promise<T>): Promise<T> {
  if (!navigator.locks) return work()
  return await navigator.locks.request('nova-session', work)
}

let restoring: Promise<Profile | null> | undefined
export function restoreProfile() {
  restoring ??= withSessionLock(async () => {
    try {
      return await request<Profile>('/users/me')
    } catch (e) {
      if (!unauthorized(e)) throw e
      try {
        await request('/auth/refresh', {})
        return await request<Profile>('/users/me')
      } catch (error) {
        if (unauthorized(error)) return null
        throw error
      }
    }
  }).finally(() => { restoring = undefined })
  return restoring
}

export function messageFor(error: unknown) {
  return error instanceof ApiError ? error.message : 'Connection interrupted. Please try again.'
}
