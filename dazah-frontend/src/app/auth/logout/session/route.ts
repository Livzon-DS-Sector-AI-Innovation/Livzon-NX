import { NextRequest, NextResponse } from 'next/server'

import { IMPERSONATION_COOKIE, IMPERSONATION_RECOVERY_PATH } from '@/lib/impersonation'
import { getPublicOrigin, isSecurePublicRequest, isTrustedBrowserWriteRequest } from '@/lib/public-origin'
import { serverApiUrl } from '@/lib/server-api'

function redirectAfterLogout(request: NextRequest, path: string) {
  const response = NextResponse.redirect(new URL(path, getPublicOrigin(request)), 303)
  response.headers.set('Cache-Control', 'no-store')
  return response
}

export async function POST(request: NextRequest) {
  if (!isTrustedBrowserWriteRequest(request)) {
    return new NextResponse('请求来源未经授权', { status: 403, headers: { 'Cache-Control': 'no-store' } })
  }
  if (request.cookies.get(IMPERSONATION_COOKIE)) {
    return redirectAfterLogout(request, IMPERSONATION_RECOVERY_PATH)
  }

  const token = request.cookies.get('auth_token')?.value
  if (token) {
    const headers = new Headers({ Authorization: `Bearer ${token}` })
    for (const name of ['x-forwarded-for', 'user-agent']) {
      const value = request.headers.get(name)
      if (value) headers.set(name, value)
    }

    try {
      const result = await fetch(serverApiUrl('/identity/auth/session/logout'), {
        method: 'POST',
        headers,
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(10_000),
      })
      void result.body?.cancel().catch(() => undefined)
      if (!result.ok && result.status !== 401) {
        return redirectAfterLogout(request, '/auth/logout?error=unconfirmed')
      }
    } catch {
      return redirectAfterLogout(request, '/auth/logout?error=unconfirmed')
    }
  }

  const response = redirectAfterLogout(request, '/login')
  response.cookies.set('auth_token', '', {
    path: '/',
    maxAge: 0,
    httpOnly: true,
    sameSite: 'lax',
    secure: isSecurePublicRequest(request),
  })
  return response
}
