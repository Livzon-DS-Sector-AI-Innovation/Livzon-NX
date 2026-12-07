import { cookies, headers } from 'next/headers'
import { cache } from 'react'
import { getEffectiveToken } from './impersonation'
import type { IdentitySession } from './identity-session'
import { readServerIdentitySession } from './server-identity-session'
import { EQUIPMENT_CONSOLE_MODULE_HEADER, equipmentConsolePageKey } from './equipment-page-permissions'

export async function getServerToken(): Promise<string | undefined> {
  const cookieStore = await cookies()
  return getEffectiveToken(cookieStore)
}

// Layouts and pages share the result only within the current server render.
export const getCurrentSession = cache(async (): Promise<IdentitySession> => {
  return readServerIdentitySession(await getAuthHeaders())
})

/** 返回带 Authorization 的 headers 对象，供 Server Actions 调用后端 API */
export async function getAuthHeaders(): Promise<Record<string, string>> {
  const authHeaders: Record<string, string> = {
    'Content-Type': 'application/json',
  }
  const [cookieStore, requestHeaders] = await Promise.all([cookies(), headers()])
  const token = getEffectiveToken(cookieStore)
  const rawCookie = requestHeaders.get('cookie')
  const pagePath = requestHeaders.get('X-Dazah-Page-Path')
  const operationId = requestHeaders.get('X-Dazah-Operation-ID')
  // Nginx replaces this header at the public edge; preserve its client IP
  // through Server Components and Actions instead of logging the Node host.
  const forwardedFor = requestHeaders.get('X-Forwarded-For')
  if (forwardedFor) authHeaders['X-Forwarded-For'] = forwardedFor
  if (operationId) authHeaders['X-Dazah-Operation-ID'] = operationId
  if (pagePath) authHeaders['X-Dazah-Page-Path'] = pagePath
  const equipmentPageKey = equipmentConsolePageKey(pagePath, requestHeaders.get(EQUIPMENT_CONSOLE_MODULE_HEADER))
  if (equipmentPageKey) authHeaders['X-Dazah-Page-Key'] = equipmentPageKey
  const rawToken = rawCookie?.match(/(?:^|;\s*)impersonation_token=([^;]*)/)?.[1]
    ?? rawCookie?.match(/(?:^|;\s*)auth_token=([^;]+)/)?.[1]

  // Prefer a standard Bearer header from Next.js' parsed cookie store. Raw
  // Cookie forwarding is only a fallback for request contexts where cookies()
  // is unavailable or empty.
  if (token) {
    authHeaders.Authorization = `Bearer ${token}`
  } else if (token === undefined && rawToken) {
    let fallbackToken = rawToken
    try {
      fallbackToken = decodeURIComponent(rawToken)
    } catch {
      // Keep the original value when the cookie is not percent-encoded.
    }
    authHeaders.Authorization = `Bearer ${fallbackToken}`
  }
  return authHeaders
}
