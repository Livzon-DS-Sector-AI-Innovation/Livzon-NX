import { expect, it, vi } from 'vitest'
import { authorizePageExport } from './page-export'

const session = vi.hoisted(() => vi.fn())
vi.mock('@/lib/server-identity-session', () => ({ readServerIdentitySession: session }))
vi.mock('@/lib/auth', () => ({
  getAuthHeaders: async () => ({ 'X-Dazah-Page-Path': '/production/batches/workshop/102-2' }),
}))

it('rechecks the exact workshop, operation level and export grant on each download', async () => {
  const page = 'production:batches:workshop-102-2'
  const grant = { page_key: page, permissions: ['query'], sensitive_actions: ['sensitive_export'] }
  session.mockResolvedValue({ status: 'authenticated', user: { role: 'user', page_permissions: [grant] } })
  expect(await authorizePageExport(page)).toBe(false)
  grant.permissions.push('operate')
  expect(await authorizePageExport(page)).toBe(true)
  expect(await authorizePageExport('production:batches:workshop-201-1')).toBe(false)
  grant.sensitive_actions = []
  expect(await authorizePageExport(page)).toBe(false)
  session.mockResolvedValue({ status: 'unavailable' })
  expect(await authorizePageExport(page)).toBe(false)
})
