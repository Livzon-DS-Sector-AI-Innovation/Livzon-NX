'use server'

import { getAuthHeaders } from '@/lib/auth'
import { getPageKeyByPath } from '@/lib/menu-config'
import { readServerIdentitySession } from '@/lib/server-identity-session'

/** Recheck local downloads against the current backend grants, even on a stale tab. */
export async function authorizePageExport(pageKey: string | undefined): Promise<boolean> {
  const headers = await getAuthHeaders()
  const path = headers['X-Dazah-Page-Path']
  if (!pageKey || !path || getPageKeyByPath(path) !== pageKey) return false
  const session = await readServerIdentitySession(headers)
  if (session.status !== 'authenticated') return false
  if (session.user.role === 'admin') return true
  return Boolean(session.user.page_permissions?.some(grant =>
    grant.page_key === pageKey && grant.permissions?.includes('operate')
    && grant.sensitive_actions?.includes('sensitive_export'),
  ))
}
