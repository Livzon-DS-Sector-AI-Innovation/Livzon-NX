import { describe, expect, it } from 'vitest'
import {
  hasProductionPagePermission,
  hasProductionOverviewSection,
  hasProductionSchedulingProduct,
  PRODUCTION_PAGE_KEYS,
} from './useProductionPermissions'

const baseUser = {
  id: 'user-1',
  name: '生产用户',
  role: 'user' as const,
  page_permissions: [],
}

describe('production page permissions', () => {
  it('requires the explicit scheduling history action and operate permission', () => {
    const grant = { page_key: PRODUCTION_PAGE_KEYS.scheduling,
      permissions: ['access', 'query', 'operate'] as const, sensitive_actions: ['bulk_import'] }
    const allowed = (value: typeof grant | Omit<typeof grant, 'permissions'> & { permissions: readonly ['access', 'query'] }) =>
      hasProductionPagePermission({ ...baseUser, page_permissions: [value] }, PRODUCTION_PAGE_KEYS.scheduling, 'operate', 'schedule-archive')
    expect(allowed(grant)).toBe(false)
    expect(allowed({ ...grant, sensitive_actions: ['schedule-archive'] })).toBe(true)
    expect(allowed({ ...grant, permissions: ['access', 'query'], sensitive_actions: ['schedule-archive'] })).toBe(false)
    expect(allowed({ ...grant, sensitive_actions: [] })).toBe(false)
    expect(hasProductionPagePermission({ ...baseUser, role: 'admin' }, PRODUCTION_PAGE_KEYS.scheduling, 'operate', 'schedule-archive')).toBe(true)
  })
  it('uses scheduling visibility independently of overview permissions', () => {
    const grant = { page_key: PRODUCTION_PAGE_KEYS.scheduling,
      permissions: ['access', 'query'] as const, visible_sections: ['LN'] }
    const user = { ...baseUser, page_permissions: [grant] }
    expect(hasProductionSchedulingProduct(user, 'LN')).toBe(true)
    expect(hasProductionSchedulingProduct(user, 'MC')).toBe(false)
    expect(hasProductionSchedulingProduct({ ...user, page_permissions: [{ ...grant, visible_sections: [] }] }, 'LN')).toBe(false)
    expect(hasProductionSchedulingProduct({ ...user, page_permissions: [{ ...grant, visible_sections: null }] }, 'MC')).toBe(true)
    expect(hasProductionSchedulingProduct({ ...user, page_permissions: [{ ...grant, permissions: ['access'] }] }, 'LN')).toBe(false)
    expect(hasProductionSchedulingProduct({ ...baseUser, role: 'admin' }, 'TY')).toBe(true)
    expect(hasProductionSchedulingProduct({ ...baseUser, role: 'admin' }, 'FL')).toBe(false)
    expect(hasProductionSchedulingProduct(null, 'LN')).toBe(false)
  })
  it('keeps the complete production page key set stable', () => {
    expect(PRODUCTION_PAGE_KEYS.insights).toBe('production:insights')
    expect(Object.values(PRODUCTION_PAGE_KEYS)).toHaveLength(24)
    expect(new Set(Object.values(PRODUCTION_PAGE_KEYS)).size).toBe(24)
  })

  it('denies every level when no authenticated user is available', () => {
    expect(hasProductionPagePermission(null, PRODUCTION_PAGE_KEYS.overview, 'access')).toBe(false)
    expect(hasProductionPagePermission(undefined, PRODUCTION_PAGE_KEYS.overview, 'query')).toBe(false)
    expect(hasProductionPagePermission(null, PRODUCTION_PAGE_KEYS.overview, 'operate', 'delete')).toBe(false)
  })

  it('requires the requested page level', () => {
    const user = {
      ...baseUser,
      page_permissions: [{
        page_key: PRODUCTION_PAGE_KEYS.overview,
        module_code: 'production',
        permissions: ['access', 'query'] as const,
      }],
    }

    expect(hasProductionPagePermission(user, PRODUCTION_PAGE_KEYS.overview, 'access')).toBe(true)
    expect(hasProductionPagePermission(user, PRODUCTION_PAGE_KEYS.overview, 'query')).toBe(true)
    expect(hasProductionPagePermission(user, PRODUCTION_PAGE_KEYS.overview, 'operate')).toBe(false)
  })

  it('requires operate plus the matching sensitive action', () => {
    const user = {
      ...baseUser,
      page_permissions: [{
        page_key: PRODUCTION_PAGE_KEYS.pressure,
        module_code: 'production',
        permissions: ['access', 'query', 'operate'] as const,
        sensitive_actions: ['approve', 'sensitive_export'],
      }],
    }

    expect(hasProductionPagePermission(user, PRODUCTION_PAGE_KEYS.pressure, 'operate', 'approve')).toBe(true)
    expect(hasProductionPagePermission(user, PRODUCTION_PAGE_KEYS.pressure, 'operate', 'delete')).toBe(false)
    expect(hasProductionPagePermission(user, PRODUCTION_PAGE_KEYS.pressure, 'operate', 'sensitive_export')).toBe(true)
  })

  it('grants every production page to an administrator', () => {
    const admin = { ...baseUser, role: 'admin' as const }
    for (const pageKey of Object.values(PRODUCTION_PAGE_KEYS)) {
      expect(hasProductionPagePermission(admin, pageKey, 'access')).toBe(true)
      expect(hasProductionPagePermission(admin, pageKey, 'operate', 'delete')).toBe(true)
    }
  })

  it('uses individual overview visibility after query permission', () => {
    const grant = { page_key: PRODUCTION_PAGE_KEYS.overview,
      permissions: ['access', 'query'] as const, visible_sections: ['MC', 'sales_plan'] }
    const user = { ...baseUser, page_permissions: [grant] }
    expect(hasProductionOverviewSection(user, 'MC')).toBe(true)
    expect(hasProductionOverviewSection(user, 'FA')).toBe(false)
    expect(hasProductionOverviewSection(user, 'sales_plan')).toBe(true)
    expect(hasProductionOverviewSection({ ...baseUser, page_permissions: [{ ...grant, permissions: ['access'] as const }] }, 'MC')).toBe(false)
    expect(hasProductionOverviewSection({ ...baseUser, page_permissions: [{ ...grant, visible_sections: null }] }, 'FA')).toBe(true)
  })
})
