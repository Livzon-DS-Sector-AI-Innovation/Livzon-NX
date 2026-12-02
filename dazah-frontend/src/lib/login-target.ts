const LOGIN_PATH_ORIGIN = 'https://dazah.invalid'
const DEFAULT_LOGIN_TARGET = '/production'
const LOGIN_COMPLETION_PATH = '/login/complete'
const INVALID_PATH_CHARACTERS = /[\\\p{Cc}]/u
const RESERVED_PATH = /^\/(?:api|auth|login)(?:\/|$)/

function parseRelativeLoginPath(value: unknown): URL | null {
  const path: unknown = Array.isArray(value) ? value[0] : value
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')
    || INVALID_PATH_CHARACTERS.test(path)) return null

  const target = new URL(path, LOGIN_PATH_ORIGIN)
  if (target.origin !== LOGIN_PATH_ORIGIN || target.pathname.startsWith('//')) return null
  return target
}

function businessLoginTarget(target: URL | null): URL | null {
  if (!target) return null

  // Inspect the decoded pathname for reserved routes. Preserve the original
  // encoding when handing off queries, fragments and business identifiers.
  try {
    const decoded = decodeURIComponent(target.pathname)
    if (decoded.startsWith('//') || INVALID_PATH_CHARACTERS.test(decoded)) return null
    const { pathname } = new URL(decoded, LOGIN_PATH_ORIGIN)
    if (pathname.startsWith('//') || RESERVED_PATH.test(pathname)) return null
  } catch {
    return null
  }
  return target
}

export function parseBusinessLoginTarget(value: unknown): URL | null {
  return businessLoginTarget(parseRelativeLoginPath(value))
}

export function formatLoginTarget(target: URL): string {
  return target.pathname + target.search + target.hash
}

export function normalizeLoginTarget(value: unknown): string {
  const target = parseBusinessLoginTarget(value)
  return target ? formatLoginTarget(target) : DEFAULT_LOGIN_TARGET
}

export function buildLoginCompletionPath(nextPath: string): string {
  return `${LOGIN_COMPLETION_PATH}?next=${encodeURIComponent(nextPath)}`
}

export function getFeishuLoginTarget(value: unknown): { oauthNext: string; retryNext: string } {
  const target = parseRelativeLoginPath(value)
  if (target?.pathname === LOGIN_COMPLETION_PATH) {
    const retryNext = normalizeLoginTarget(target.searchParams.get('next'))
    return { oauthNext: buildLoginCompletionPath(retryNext), retryNext }
  }
  const destination = businessLoginTarget(target)
  const retryNext = destination ? formatLoginTarget(destination) : DEFAULT_LOGIN_TARGET
  return { oauthNext: retryNext, retryNext }
}
