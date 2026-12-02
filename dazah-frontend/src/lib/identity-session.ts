import type { User } from '@/types/user'

export const IDENTITY_ME_PATH = '/api/v1/identity/me'

export type IdentitySession =
  | { status: 'authenticated'; user: User }
  | { status: 'anonymous'; user: null }
  | { status: 'unavailable'; user: null; upstreamStatus?: number }

export async function readIdentitySession(url: string, options: RequestInit = {}): Promise<IdentitySession> {
  try {
    const response = await fetch(url, {
      ...options,
      cache: 'no-store',
      redirect: 'error',
      signal: options.signal ?? AbortSignal.timeout(10_000),
    })
    if (!response.ok) {
      void response.body?.cancel().catch(() => undefined)
      return response.status === 401
        ? { status: 'anonymous', user: null }
        : { status: 'unavailable', user: null, upstreamStatus: response.status }
    }

    const payload = await response.json() as { data?: User } | null
    const user = payload?.data
    if (!user || typeof user.role !== 'string'
      || (user.page_permissions != null && !Array.isArray(user.page_permissions))
      || (user.roles != null && !Array.isArray(user.roles))) {
      return { status: 'unavailable', user: null, upstreamStatus: response.status }
    }
    return { status: 'authenticated', user }
  } catch {
    return { status: 'unavailable', user: null }
  }
}
