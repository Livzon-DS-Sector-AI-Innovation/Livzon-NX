import { IDENTITY_ME_PATH, readIdentitySession, type IdentitySession } from './identity-session'
import { serverApiUrl } from './server-api'

export async function readServerIdentitySession(headers: Record<string, string>): Promise<IdentitySession> {
  if (!headers.Authorization) return { status: 'anonymous', user: null }
  try {
    return await readIdentitySession(serverApiUrl(IDENTITY_ME_PATH), { headers })
  } catch {
    return { status: 'unavailable', user: null }
  }
}
