import { describe, expect, it } from 'vitest'
import {
  expandEquipmentPagePermissions,
  getAuthorizedDirectoryEntryPath,
  getFirstAuthorizedModulePath,
  getPostLoginPath,
  getAuthorizedPageMenus,
  getPageKeyByPath,
  getPermissionModuleName,
  moduleMenus,
  type PageAccessSummary,
} from './menu-config'
import { EQUIPMENT_MODULES } from './equipment-page-permissions'

describe('page permission menu boundary', () => {
  it('shows the 103 product entries independently while preserving the workshop permission key', () => {
    const workshopKey = 'production:batches:workshop-103:ws103-lovastatin'
    const workshop = { page_key: workshopKey, module_code: 'production', permissions: ['access', 'query'] } satisfies PageAccessSummary
    const overview = { page_key: 'production:overview', module_code: 'production', permissions: ['access', 'query'],
      data_scope: { scope_type: 'production_fermentation' }, visible_sections: ['MV'] } satisfies PageAccessSummary
    const workshopMenus = getAuthorizedPageMenus([], [workshop, overview])[0]?.children
      .find(item => item.key === 'batches')?.children?.find(item => item.key === 'workshop-103')?.children ?? []
    expect(workshopMenus.map(item => item.label)).toEqual(['美伐他汀'])
    expect(workshopMenus[0]?.path).toBe('/production/batches/workshop/103/lovastatin?product=MV')
    expect(getPageKeyByPath('/production/batches/workshop/103/lovastatin')).toBe(workshopKey)
  })

  it.each([
    ['/hr/employee-fill', 'hr:employee-management:profile'],
    ['/hr/recruitment/candidate-1', 'hr:recruitment'],
    ['/quality/capas/new', 'quality:capas:capa-ledger'],
    ['/quality/deviations/record-1/ai', 'quality:deviations:deviation-ledger'],
    ['/registration/review/domestic-completed', 'registration:project:declaration-progress:domestic-completed'],
    ['/registration/review/unknown', undefined],
    ['/registration/validation-audit/task-1/extra', undefined],
    ['/registration/dossier-writer/item-1', 'registration:dossier-writer'],
    ['/warehouse/raw-material', 'warehouse:materials:raw-summary'],
    ['/production/batches', 'production:overview'],
    ['/production/batches/workshop/201-3/scheduling', 'production:batches:workshop-201-3'],
    ['/production/pressure/audit', 'production:pressure'],
  ])('resolves %s to its owning page', (path, pageKey) => {
    expect(getPageKeyByPath(path)).toBe(pageKey)
  })

  it('requires a dedicated dossier grant for the menu and deep link', () => {
    const declarationGrant: PageAccessSummary = {
      page_key: 'registration:project:declaration-progress:international-planned-in-progress',
      module_code: 'registration',
      permissions: ['access', 'query'],
    }
    const path = '/registration/dossier-writer'
    expect(getPostLoginPath({ page_permissions: [declarationGrant] }, path)).not.toBe(path)
    const dossierGrant = { ...declarationGrant, page_key: 'registration:dossier-writer' }
    expect(getPostLoginPath({ page_permissions: [dossierGrant] }, path)).toBe(path)
    expect(getAuthorizedPageMenus(undefined, [dossierGrant])[0]?.children.map((item) => item.path)).toEqual([path])
  })

  it('resolves safety details and legacy links to their reviewed page grants', () => {
    expect(getPageKeyByPath('/safety/hazard/record-1')).toBe(
      'safety:risk-hazard:hazard-inspection:hazard-inspection-ledger',
    )
    expect(getPageKeyByPath('/safety/fire-inspection/scan/equipment-1')).toBe(
      'safety:emergency-accident:fire-equipment-inspection',
    )
    const ledger: PageAccessSummary = {
      page_key: 'safety:risk-hazard:risk-grading:hazard-ledger',
      module_code: 'safety',
      permissions: ['access', 'query'],
    }
    const path = '/safety/hazard-identification/ledger/record-1'
    expect(getPostLoginPath({ page_permissions: [ledger] }, path)).toBe(path)
    const workflow = '/safety/hazard-identification/record-1'
    expect(getPostLoginPath({ page_permissions: [ledger] }, workflow)).not.toBe(workflow)
  })

  it('names the energy landing page consistently without changing its permission key', () => {
    expect(moduleMenus.find(menu => menu.moduleCode === 'energy')?.children.find(item => item.path === '/energy')?.label).toBe('能源仪表盘')
    expect(getPageKeyByPath('/energy')).toBe('energy:ledger-overview')
  })
  it('shows production history at the existing authorized route', () => {
    const path = '/production/anomalies'
    const page = moduleMenus.find(menu => menu.moduleCode === 'production')?.children.find(item => item.path === path)
    expect(page?.label).toBe('历史记录')
    const report = moduleMenus.find(menu => menu.moduleCode === 'production')?.children.find(item => item.path === '/production/daily-report')
    expect(report?.label).toBe('生产日报')
    expect(getPageKeyByPath('/production/daily-report')).toBe('production:anomalies')
    expect(getPageKeyByPath(path)).toBe('production:anomalies')
  })
  it('removes energy historical pages even when a user still has their old grants', () => {
    const paths = ['/energy/sources', '/energy/data', '/energy/sync-runs', '/energy/feishu-config', '/energy/sources/sheet-1']
    const grants = ['sources', 'data', 'sync-runs', 'feishu-config'].map(key => ({
      page_key: `energy:history:${key}`, module_code: 'energy', permissions: ['access' as const, 'query' as const],
    }))
    expect(getAuthorizedPageMenus(['energy'], grants)).toEqual([])
    for (const path of paths) expect(getPageKeyByPath(path)).toBeUndefined()
  })
  it('does not expose retired energy screens in navigation or inherit another page grant', () => {
    const energy = moduleMenus.find(menu => menu.moduleCode === 'energy')
    expect(energy?.children.map(item => item.path)).toEqual(['/energy', '/energy/reports', '/energy/settings'])
    for (const path of ['/energy/entry', '/energy/analysis', '/energy/data-quality']) {
      expect(getPageKeyByPath(path)).toBeUndefined()
    }
  })
  it('resolves every enabled directory entry to a grantable leaf identity', () => {
    const leaves = new Set<string>()
    const directories: string[] = []
    function walk(items: typeof moduleMenus[number]['children'], parent: string) {
      for (const item of items) {
        if (item.disabled || item.adminOnly) continue
        const key = `${parent}:${item.key}`
        if (item.children?.length) {
          if (item.path) directories.push(item.path)
          walk(item.children, key)
        } else if (item.path) leaves.add(key)
      }
    }
    for (const entry of moduleMenus) walk(entry.children, entry.key)
    for (const path of directories) {
      expect(leaves.has(getPageKeyByPath(path) ?? ''), path).toBe(true)
    }
  })
  it('opens every enabled directory with its queryable descendant grants', () => {
    function walk(items: typeof moduleMenus[number]['children'], moduleCode: string) {
      for (const item of items) {
        if (item.disabled || item.adminOnly) continue
        if (item.children?.length) {
          if (item.path) {
            const primary = getPageKeyByPath(item.path)!
            const grants = [{ page_key: primary, module_code: moduleCode, permissions: ['access', 'query'] as Array<'access' | 'query'> }]
            expect(getAuthorizedDirectoryEntryPath(item.path, grants), item.path).toBe(item.path)
            expect(getAuthorizedDirectoryEntryPath(item.path, []), item.path).toBeUndefined()
            function check(children: typeof items) {
              for (const child of children) {
                if (child.disabled || child.adminOnly) continue
                if (child.children?.length) check(child.children)
                else if (child.path) {
                  const key = getPageKeyByPath(child.path.split('?')[0])!
                  const leafGrant = [{ ...grants[0], page_key: key }]
                  expect(getAuthorizedDirectoryEntryPath(item.path, leafGrant), child.path)
                    .toBe(key === primary ? item.path : child.path)
                }
              }
            }
            check(item.children)
          }
          walk(item.children, moduleCode)
        }
      }
    }
    for (const entry of moduleMenus) walk(entry.children, entry.moduleCode)
    expect(getAuthorizedDirectoryEntryPath('/quality/deviations/not-a-page', [{
      page_key: 'quality:deviations:deviation-records', module_code: 'quality', permissions: ['access', 'query'],
    }])).toBeUndefined()
  })
  it('uses the deviation ledger permission for the deviation dashboard, preserving sibling identities', () => {
    expect(getPageKeyByPath('/quality/deviations')).toBe('quality:deviations:deviation-ledger')
    expect(getPageKeyByPath('/quality/deviations/records')).toBe('quality:deviations:deviation-records')
  })
  it('resolves the HR contract landing URL to its grantable leaf', () => {
    expect(getPageKeyByPath('/hr/contracts')).toBe('hr:contracts:contracts-ledger')
  })
  it('uses Chinese navigation names for every permission module, never raw module codes', () => {
    for (const item of moduleMenus) {
      expect(getPermissionModuleName(item.moduleCode)).toBe(item.label)
      expect(getPermissionModuleName(item.moduleCode)).toMatch(/[\u4e00-\u9fff]/)
    }
    expect(getPermissionModuleName('production')).toBe('生产管理')
    expect(getPermissionModuleName('equipment')).toBe('设备管理')
    expect(getPermissionModuleName('energy')).toBe('能源管理')
    expect(getPermissionModuleName('safety')).toBe('安全管理')
    expect(getPermissionModuleName('research')).toBe('研发管理')
    expect(getPermissionModuleName('registration')).toBe('注册管理')
    expect(getPermissionModuleName('administration')).toBe('行政管理')
    expect(getPermissionModuleName('unknown')).toBe('未命名模块')
  })
  it('filters a module down to authorized leaf pages and ancestors immediately', () => {
    const menus = getAuthorizedPageMenus(
      ['hr'],
      [
        {
          page_key: 'hr:employee-management:profile',
          module_code: 'hr',
          permissions: ['access'],
        },
      ],
    )
    expect(menus).toHaveLength(1)
    expect(menus[0].children.map((item) => item.key)).toEqual([
      'employee-management',
    ])
  })

  it('does not let verification status bypass saved page grants', () => {
    const menus = getAuthorizedPageMenus(['hr'], [])
    expect(menus).toEqual([])
  })

  it.each([undefined, [], ['quality']])('opens a module from pages regardless of legacy module grants: %j', (moduleCodes) => {
    const grant = { page_key: 'hr:employee-management:profile', module_code: 'hr', permissions: ['access' as const] }
    expect(getAuthorizedPageMenus(moduleCodes, [grant]).map((module) => module.moduleCode)).toEqual(['hr'])
    expect(getFirstAuthorizedModulePath({ role: 'user', module_codes: moduleCodes, page_permissions: [grant] })).toBe('/hr/employee-management')
    expect(getAuthorizedPageMenus(moduleCodes, [{ ...grant, permissions: [] }])).toEqual([])
  })

  it('uses navigation order for the post-login module landing page', () => {
    expect(getFirstAuthorizedModulePath({
      role: 'user',
      module_codes: ['quality', 'administration', 'research'],
      page_permissions: [{
        page_key: 'rd:projects',
        module_code: 'research',
        permissions: ['access'],
      }],
      page_permission_rollouts: {},
    })).toBe('/rd/projects')
  })

  it('keeps the first platform module as the administrator landing page', () => {
    expect(getFirstAuthorizedModulePath({ role: 'admin' })).toBe('/production')
  })

  it('preserves permitted task links and rejects unauthorized post-login targets', () => {
    const user = { role: 'user', page_permissions: [{ page_key: 'energy:reports', module_code: 'energy', permissions: ['access' as const, 'query' as const] }] }
    const target = '/energy/reports?year=2026&month=7&reading_date=2026-07-01&dataset=%E7%94%B5%E9%87%8F'
    expect(getPostLoginPath(user, target)).toBe(target)
    expect(getPostLoginPath(user, '/energy/settings')).toBe('/energy/reports')
    expect(getPostLoginPath({ role: 'admin' }, target)).toBe(target)
  })

  it.each(['https://other.test', '//other.test', '/\\other.test', '/energy/../auth/logout', '/login?next=/energy/entry', '/api/v1/identity/auth/logout', '/energy/entry\n'])('rejects unsafe or authentication post-login target %j', target => {
    expect(getPostLoginPath({ role: 'admin' }, target)).toBe('/production')
  })

  it.each(['/.//reports', '/%6Cogin', '/%61pi/v1', '/reports/%FF'])(
    'keeps the administrator fallback for an invalid normalized target %j',
    target => {
      expect(getPostLoginPath({ role: 'admin' }, target)).toBe('/production')
    },
  )

  it('keeps retired CPV routes out of the quality permission menu', () => {
    const quality = moduleMenus.find((menu) => menu.key === 'quality')
    expect(JSON.stringify(quality)).not.toContain('/quality/cpv')
    expect(getPageKeyByPath('/quality/cpv')).toBeUndefined()
  })

  it('lands directly on an authorized nested page when the module overview is denied', () => {
    expect(getFirstAuthorizedModulePath({ role: 'user', module_codes: ['production'],
      page_permissions: [{ page_key: 'production:batches:workshop-101-1', module_code: 'production', permissions: ['access', 'query'] }],
    })).toBe('/production/batches/workshop/101-1')
  })

  it.each([
    {},
    { module_codes: ['production'] },
    { module_codes: ['procurement'], page_permissions: [{ page_key: 'purchasing:settings', module_code: 'procurement', permissions: ['access' as const] }] },
    { module_codes: ['production'], page_permissions: [{ page_key: 'unknown', module_code: 'production', permissions: ['access' as const] }] },
    // 公告通知已启用（access 即可落地）；改用仍处开发中的会议管理占位页
    { module_codes: ['administration'], page_permissions: [{ page_key: 'admin:meeting', module_code: 'administration', permissions: ['access' as const] }] },
  ])('uses the neutral landing page when no usable page is authorized: %j', (user) => {
    expect(getFirstAuthorizedModulePath({ role: 'user', ...user })).toBe('/no-access')
  })

  it('resolves dynamic detail URLs to the longest stable page key', () => {
    expect(getPageKeyByPath('/hr/profile')).toBe(
      'hr:employee-management:profile'
    )
  })

  it('resolves reviewed module landing routes to active leaf page keys', () => {
    expect(getPageKeyByPath('/hr/employee-management')).toBe(
      'hr:employee-management:profile'
    )
    expect(getPageKeyByPath('/warehouse/materials/dashboard')).toBe(
      'warehouse:materials:raw-summary'
    )
    expect(getPageKeyByPath('/registration/project')).toBe(
      'registration:project:project-ledger:international-associated-review'
    )
    expect(getPageKeyByPath('/registration/validation-audit/task-1')).toBe(
      'registration:project:declaration-progress:international-planned-in-progress'
    )
  })

  it.each([
    ['/production', 'production:overview'],
    ['/production/batches/workshop/101-1', 'production:batches:workshop-101-1'],
    ['/production/batches/workshop/101-2', 'production:batches:workshop-101-2'],
    ['/production/batches/workshop/102-1', 'production:batches:workshop-102-1'],
    ['/production/batches/workshop/102-2', 'production:batches:workshop-102-2'],
    ['/production/batches/workshop/103/phenylalanine', 'production:batches:workshop-103:ws103-phenylalanine'],
    ['/production/batches/workshop/103/lovastatin', 'production:batches:workshop-103:ws103-lovastatin'],
    ['/production/batches/workshop/201-1', 'production:batches:workshop-201-1'],
    ['/production/batches/workshop/201-2', 'production:batches:workshop-201-2'],
    ['/production/batches/workshop/201-3', 'production:batches:workshop-201-3'],
    ['/production/batches/workshop/202', 'production:batches:workshop-202'],
    ['/production/batches/workshop/203', 'production:batches:workshop-203'],
    ['/production/batches/workshop/203-3', 'production:batches:workshop-203-3'],
    ['/production/plan', 'production:plan:sales-plan'],
    ['/production/scheduling', 'production:plan:scheduling'],
    ['/production/shift-log/deviation', 'production:shift-log:shift-log-deviation'],
    ['/production/shift-log/quality', 'production:shift-log:shift-log-quality'],
    ['/production/shift-log/summary', 'production:shift-log:shift-log-summary'],
    ['/production/shift-log/handover', 'production:shift-log:shift-log-handover'],
    ['/production/label-verification', 'production:label-verification'],
    ['/production/pressure', 'production:pressure'],
  ])('maps every production menu page to its stable permission key: %s', (path, pageKey) => {
    expect(getPageKeyByPath(path)).toBe(pageKey)
  })

  it.each([
    '/production/process',
    '/production/process/parameters',
    '/production/records',
    '/production/balance',
  ])('does not register a removed production page: %s', (path) => {
    expect(getPageKeyByPath(path)).toBeUndefined()
  })

  it.each([
    ['/production/batches/workshop/201-2/extraction', 'production:batches:workshop-201-2'],
    ['/production/batches/workshop/201-3/scheduling', 'production:batches:workshop-201-3'],
    ['/production/batches/workshop/203/traceability', 'production:batches:workshop-203'],
    ['/production/pressure/audit', 'production:pressure'],
    ['/production/shift-log/deviation/event-1', 'production:shift-log:shift-log-deviation'],
  ])('inherits the workshop or feature page key for internal production routes: %s', (path, pageKey) => {
    expect(getPageKeyByPath(path)).toBe(pageKey)
  })
})

describe('procurement menu structure', () => {
  it('adds the new request categories and nests labor categories', () => {
    const purchasing = moduleMenus.find((menu) => menu.key === 'purchasing')
    const request = purchasing?.children.find((item) => item.key === 'request')

    expect(request?.children?.map((item) => item.key)).toEqual(
      expect.arrayContaining([
        'request-advertising-printing',
        'request-fire',
        'request-packaging',
        'request-labor',
        'request-urgent',
      ])
    )

    const labor = request?.children?.find((item) => item.key === 'request-labor')
    expect(labor?.children?.map((item) => item.key)).toEqual([
      'request-labor-special',
      'request-labor-miscellaneous',
    ])
    expect(request?.children?.some((item) => item.key === 'request-labor-protection')).toBe(false)
  })

  it('keeps approval labor categories under a collapsible labor parent', () => {
    const purchasing = moduleMenus.find((menu) => menu.key === 'purchasing')
    const approval = purchasing?.children.find((item) => item.key === 'approval')
    const labor = approval?.children?.find((item) => item.key === 'approval-labor')
    const advertisingPrinting = approval?.children?.find(
      (item) => item.key === 'approval-advertising-printing'
    )
    const urgent = approval?.children?.find((item) => item.key === 'approval-urgent')
    const hardware = approval?.children?.find((item) => item.key === 'approval-hardware')
    const electrical = approval?.children?.find((item) => item.key === 'approval-electrical')

    expect(advertisingPrinting?.children?.map((item) => item.path)).toEqual([
      '/purchasing/approval/advertising-printing/department-head',
      '/purchasing/approval/advertising-printing/responsible-leader',
      '/purchasing/approval/advertising-printing/supervising-leader',
    ])
    expect(urgent?.children?.map((item) => item.path)).toEqual([
      '/purchasing/approval/urgent/hardware-warehouse',
      '/purchasing/approval/urgent/department-head',
      '/purchasing/approval/urgent/responsible-leader',
      '/purchasing/approval/urgent/supervising-leader',
      '/purchasing/approval/urgent/finance-director',
      '/purchasing/approval/urgent/general-manager',
    ])
    expect(hardware?.children?.map((item) => item.path)).toEqual([
      '/purchasing/approval/hardware/hardware-warehouse',
      '/purchasing/approval/hardware/department-head',
      '/purchasing/approval/hardware/responsible-leader',
      '/purchasing/approval/hardware/supervising-leader',
      '/purchasing/approval/hardware/general-manager',
    ])
    expect(electrical?.children?.map((item) => item.path)).toEqual([
      '/purchasing/approval/electrical/hardware-warehouse',
      '/purchasing/approval/electrical/equipment-power',
      '/purchasing/approval/electrical/department-head',
      '/purchasing/approval/electrical/responsible-leader',
      '/purchasing/approval/electrical/supervising-leader',
    ])
    expect(labor?.children?.map((item) => item.key)).toEqual([
      'approval-labor-special',
      'approval-labor-miscellaneous',
    ])
    expect(labor?.children?.[0]?.children?.[0]?.path).toBe(
      '/purchasing/approval/labor-special/safety-officer'
    )
  })

  it('exposes procurement settings only as an admin menu item', () => {
    const settings = moduleMenus
      .find((menu) => menu.key === 'purchasing')
      ?.children.find((item) => item.key === 'settings')

    expect(settings).toMatchObject({
      label: '采购设置',
      path: '/purchasing/settings',
      adminOnly: true,
    })
  })

  it('lands on delegated purchasing imports with an explicit grant', () => {
    expect(getFirstAuthorizedModulePath({
      role: 'user', module_codes: ['procurement'],
      page_permissions: [{ page_key: 'purchasing:settings', module_code: 'procurement', permissions: ['access', 'query', 'operate'], sensitive_actions: ['sync_config'] }],
    })).toBe('/purchasing/settings')
  })

  it('exposes the material code library to procurement users', () => {
    const materialLibrary = moduleMenus
      .find((menu) => menu.key === 'purchasing')
      ?.children.find((item) => item.key === 'material-library')

    expect(materialLibrary).toMatchObject({
      label: '物料编码库',
      path: '/purchasing/material-library',
    })
    expect(materialLibrary?.adminOnly).toBeUndefined()
  })
})

describe('production menu structure', () => {
  it('exposes the production overview as the first production menu entry', () => {
    const production = moduleMenus.find((menu) => menu.key === 'production')
    expect(production?.children[0]).toMatchObject({
      key: 'overview',
      label: '生产管理概览',
      path: '/production',
    })
  })
})

describe('equipment menu structure', () => {
  it('exposes each equipment console module as its own sidebar entry', () => {
    const equipment = moduleMenus.find((menu) => menu.key === 'equipment')

    // 左侧菜单：检修汇总 / 设备巡检 / 设备检修 / 设备台账，各自直达对应功能模块
    expect(equipment?.children.map((item) => [item.key, item.label, item.path])).toEqual([
      ['summary', '检修汇总', '/equipment?module=summary'],
      ['inspection', '设备巡检', '/equipment?module=inspection'],
      ['maintenance', '设备检修', '/equipment?module=maintenance'],
      ['assets', '设备台账', '/equipment?module=assets'],
      ['feishu-sync', '飞书同步管理', '/equipment/feishu-sync'],
    ])
    // 汇总页是跨车间视角，不携带车间；其余功能入口切换时沿用当前车间
    expect(equipment?.children[0].carryQuery).toBeUndefined()
    expect(equipment?.children.slice(1, 4).every((item) => item.carryQuery?.includes('workshop'))).toBe(true)
    // 与工作台功能模块定义保持同一顺序与文案（汇总复用设备检修授权 key）
    expect(equipment?.children.filter(item => !item.anyOfPageKeys).map((item) => item.label)).toEqual(EQUIPMENT_MODULES.map((item) => item.label))
  })

  it.each([
    // 工作台根路径不是权限页：按任一功能模块授权放行，具体模块按 ?module= 解析
    ['/equipment', 'equipment:console'],
    ['/equipment?module=inspection', 'equipment:inspection'],
    ['/equipment?module=maintenance', 'equipment:maintenance'],
    ['/equipment?module=summary', 'equipment:summary'],
    ['/equipment?module=assets', 'equipment:assets'],
    // 旧功能页与旧车间子路径仍按原功能页 key 解析（路由层重定向到工作台）
    ['/equipment/assets', 'equipment:assets'],
    ['/equipment/assets/101-1', 'equipment:assets'],
    ['/equipment/assets/201-1', 'equipment:assets'],
    ['/equipment/maintenance/101-1', 'equipment:maintenance'],
    ['/equipment/inspection/101-1', 'equipment:inspection'],
    ['/equipment/inspection/201-3', 'equipment:inspection'],
    ['/equipment/spare-parts/101-1', 'equipment:spare-parts'],
    ['/equipment/personnel/101-1', 'equipment:personnel'],
  ])('maps the equipment pages to functional permission keys: %s', (path, pageKey) => {
    expect(getPageKeyByPath(path)).toBe(pageKey)
  })

  it('projects legacy workshop-leaf grants onto functional pages with visible sections', () => {
    const grants = expandEquipmentPagePermissions([
      { page_key: 'equipment:workshop-101-1:inspection-101-1', module_code: 'equipment', permissions: ['access', 'query'] },
      { page_key: 'equipment:workshop-203:inspection-203', module_code: 'equipment', permissions: ['access', 'operate'] },
    ])
    const projected = grants.find((grant) => grant.page_key === 'equipment:inspection')
    expect(projected).toMatchObject({
      page_key: 'equipment:inspection',
      permissions: expect.arrayContaining(['access', 'query', 'operate']),
      visible_sections: ['101-1', '203'],
    })
  })

  it('keeps legacy full functional grants unlimited (no visible sections)', () => {
    const grants = expandEquipmentPagePermissions<PageAccessSummary>([
      { page_key: 'equipment:inspection', module_code: 'equipment', permissions: ['access', 'query'] },
      { page_key: 'equipment:workshop-101-1:inspection-101-1', module_code: 'equipment', permissions: ['access'] },
    ])
    const projected = grants.find((grant) => grant.page_key === 'equipment:inspection')
    // 全量授权已存在：车间叶授权不再额外投影，保持全部车间可见
    expect(projected?.visible_sections).toBeUndefined()
    expect(grants.filter((grant) => grant.page_key === 'equipment:inspection')).toHaveLength(1)
  })

  it('authorizes the console menu item from a legacy workshop grant', () => {
    const menus = getAuthorizedPageMenus([], [
      { page_key: 'equipment:workshop-201-1:inspection-201-1', module_code: 'equipment', permissions: ['access', 'query', 'operate'] },
    ])
    const equipment = menus.find((menu) => menu.key === 'equipment')
    // 巡检叶授权投影到 equipment:inspection，仅出现巡检和同步管理入口
    expect(equipment?.children?.map((item) => item.key)).toEqual(['inspection', 'feishu-sync'])
    expect(getFirstAuthorizedModulePath({
      role: 'user',
      page_permissions: [
        { page_key: 'equipment:workshop-201-1:inspection-201-1', module_code: 'equipment', permissions: ['access', 'query'] },
      ],
    })).toBe('/equipment?module=inspection')
  })

  it('prioritizes the summary only when the user holds its page grant', () => {
    const user: Parameters<typeof getFirstAuthorizedModulePath>[0] = {
      role: 'user',
      page_permissions: [
        { page_key: 'equipment:maintenance', module_code: 'equipment', permissions: ['access', 'query'] },
        { page_key: 'equipment:inspection', module_code: 'equipment', permissions: ['access', 'query'] },
      ],
    }
    expect(getFirstAuthorizedModulePath(user)).toBe('/equipment?module=inspection')
    expect(getFirstAuthorizedModulePath({
      ...user,
      page_permissions: [
        ...(user.page_permissions ?? []),
        { page_key: 'equipment:summary', module_code: 'equipment', permissions: ['access', 'query'] },
      ],
    })).toBe('/equipment?module=summary')
  })

  it('lets a user who only holds the ledger grant see and enter the ledger module', () => {
    const user: Parameters<typeof getFirstAuthorizedModulePath>[0] = {
      role: 'user',
      page_permissions: [
        { page_key: 'equipment:assets', module_code: 'equipment', permissions: ['access', 'query'] },
      ],
    }
    const equipment = getAuthorizedPageMenus([], user.page_permissions).find((menu) => menu.key === 'equipment')
    // 三个入口各看各的授权：没有巡检/检修授权就不出现
    expect(equipment?.children.map((item) => item.key)).toEqual(['assets'])
    expect(getFirstAuthorizedModulePath(user)).toBe('/equipment?module=assets')
    // 深链：工作台根路径按任一模块授权放行，具体模块按 ?module= 对应的授权校验
    expect(getPageKeyByPath('/equipment')).toBe('equipment:console')
    expect(getPostLoginPath(user, '/equipment?workshop=101-1&module=assets')).toBe('/equipment?workshop=101-1&module=assets')
    expect(getPostLoginPath(user, '/equipment?workshop=101-1&module=inspection')).toBe('/equipment?module=assets')
    expect(getPostLoginPath(user, '/equipment?workshop=101-1')).toBe('/equipment?workshop=101-1')
  })

  it('lists and restores the repair summary only for its own grant', () => {
    const target = '/equipment?module=summary'
    const summaryUser: Parameters<typeof getFirstAuthorizedModulePath>[0] = {
      role: 'user',
      page_permissions: [
        { page_key: 'equipment:summary', module_code: 'equipment', permissions: ['access', 'query'] },
      ],
    }
    const equipment = getAuthorizedPageMenus([], summaryUser.page_permissions).find((menu) => menu.key === 'equipment')
    expect(equipment?.children.map((item) => item.key)).toEqual(['summary'])
    expect(getPostLoginPath(summaryUser, target)).toBe(target)
    expect(getPostLoginPath({ role: 'user', page_permissions: [
      { page_key: 'equipment:summary', module_code: 'equipment', permissions: [] },
      { page_key: 'equipment:maintenance', module_code: 'equipment', permissions: ['access', 'query'] },
    ] }, '/equipment?workshop=101-1')).toBe('/equipment?workshop=101-1')
  })
})


describe('legacy equipment grant boundaries', () => {
  it('preserves an explicit denial and never grants unauthorized workshops', () => {
    // 车间叶授权 permissions 为空（显式拒绝）：不投影出功能页授权
    const grants = [
      { page_key: 'equipment:workshop-201-1:inspection-201-1', module_code: 'equipment', permissions: [] },
    ]
    expect(getAuthorizedPageMenus([], grants)).toEqual([])
    expect(getFirstAuthorizedModulePath({ role: 'user', page_permissions: grants })).toBe('/no-access')
  })
})

it.each([
  ['equipment', 'equipment:maintenance'],
  ['production', 'production:plan:scheduling'],
])('resolves the %s sync page using an authorized business permission', (module, page) => {
  const path = '/' + module + '/feishu-sync'
  expect(moduleMenus.find(menu => menu.moduleCode === module)?.children.at(-1)?.path).toBe(path)
  const grants: PageAccessSummary[] = [{ module_code: module, page_key: page, permissions: ['access', 'query'] }]
  expect(getPageKeyByPath(path, grants)).toBe(page)
  expect(getPostLoginPath({ role: 'user', page_permissions: grants }, path)).toBe(path)
  expect(getPageKeyByPath(path, [])).toBeUndefined()
  expect(getAuthorizedPageMenus([], grants).flatMap(menu => menu.children.map(item => item.path))
    .filter(route => route.endsWith('/feishu-sync'))).toEqual([path])
})

it('only shows FA insights when the product, stage, workshop and independent menu are all authorized', () => {
  const base: PageAccessSummary = { page_key: 'production:insights', module_code: 'production', permissions: ['access', 'query'] }
  const fa = { ...base, page_key: 'production:batches:workshop-103:ws103-phenylalanine' }
  const overview = { ...base, page_key: 'production:overview', data_scope: { scope_type: 'production_fermentation' }, visible_sections: ['FA'] }
  const extraction = { ...overview, data_scope: { scope_type: 'production_extraction' } }
  const statin = { ...overview, visible_sections: ['MV'] }
  const visible = (...grants: PageAccessSummary[]) => getAuthorizedPageMenus([], grants)
    .some(module => module.children.some(item => item.path === '/production/insights'))
  expect(getPageKeyByPath('/production/insights')).toBe(base.page_key)
  expect(visible(base, fa, overview)).toBe(true)
  expect(getPostLoginPath({ page_permissions: [base, fa, overview] }, '/production/insights')).toBe('/production/insights')
  expect(getPostLoginPath({ page_permissions: [base, fa, statin] }, '/production/insights')).not.toBe('/production/insights')
  expect(visible(base, fa, extraction)).toBe(false)
  expect(visible(base, fa, statin)).toBe(false)
  expect(visible(fa, overview)).toBe(false)
  expect(visible(base, { ...fa, page_key: 'production:batches:workshop-203' }, overview)).toBe(false)
  expect(visible(base, fa, { ...overview, source: 'role', role_sources: [extraction, statin] })).toBe(false)
  expect(visible(base, fa, { ...statin, source: 'role', role_sources: [overview] })).toBe(false)
})
