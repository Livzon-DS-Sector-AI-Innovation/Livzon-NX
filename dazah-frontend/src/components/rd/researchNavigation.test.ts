import { describe, expect, it } from 'vitest'
import { getAuthorizedPageMenus, getPageKeyByPath, moduleMenus } from '@/lib/menu-config'
import RdPage from '@/app/(dashboard)/rd/page'

describe('research navigation after optimization retirement', () => {
  it('keeps research tools without advertising the retired route', () => {
    const research = moduleMenus.find((menu) => menu.key === 'rd')
    const paths = research?.children.map((menu) => menu.path)

    expect(paths).not.toContain('/rd/bayesian')
    expect(paths).toEqual(expect.arrayContaining([
      '/rd/projects', '/rd/ich-analysis', '/rd/pilot-workflow',
    ]))
  })

  it('keeps implemented research menus and pilot child routes independently grantable', () => {
    const research = moduleMenus.find((menu) => menu.key === 'rd')
    expect(research?.children.filter((item) => !item.disabled).map((item) => item.key)).toEqual([
      'route-development', 'process-optimization', 'pilot-workflow', 'projects', 'ich-analysis',
    ])
    expect(getPageKeyByPath('/rd/pilot-workflow/new')).toBe('rd:pilot-workflow')
    expect(getPageKeyByPath('/rd/pilot-workflow/example')).toBe('rd:pilot-workflow')
    const menus = getAuthorizedPageMenus([], [
      { page_key: 'rd:projects', module_code: 'research', permissions: ['access', 'query'] },
    ])
    expect(menus.find((menu) => menu.key === 'rd')?.children.map((item) => item.key)).toEqual(['projects'])
  })

  it('lands on the first active research page', () => {
    expect(() => RdPage()).toThrow(
      expect.objectContaining({ digest: 'NEXT_REDIRECT;replace;/rd/route-development;307;' }),
    )
  })
})
