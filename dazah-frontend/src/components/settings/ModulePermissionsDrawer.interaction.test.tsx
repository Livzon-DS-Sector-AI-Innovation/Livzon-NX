/* @vitest-environment happy-dom */
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { UserManagementItem, UserPagePermissionsOut } from '@/actions/users'

const mocks = vi.hoisted(() => ({
  get: vi.fn(), departments: vi.fn(), replace: vi.fn(), confirm: vi.fn(),
  message: { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() },
}))
vi.mock('@/actions/users', () => ({ getUserPagePermissions: mocks.get,
  getPermissionDepartments: mocks.departments, replaceUserPagePermissions: mocks.replace }))
vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  return { ...actual, App: { useApp: () => ({ message: mocks.message, modal: { confirm: mocks.confirm } }) } }
})
import ModulePermissionsDrawer from './ModulePermissionsDrawer'

const user = (id: string): UserManagementItem => ({
  id, name: `用户${id}`, role: 'user', status: 'active', auth_source: 'local', grant_version: 3,
  module_codes: ['hr'],
})
const result = (id: string): UserPagePermissionsOut => ({
  user_id: id, grant_version: 3, grants: [], custom_page_keys: [], module_checks: { hr: 'incomplete' },
  definitions: [{ page_key: 'hr:employee-management:profile', module_code: 'hr',
    page_name: `员工档案${id}`, route_path: '/hr/employee-management',
    supported_scope_types: ['department_tree', 'departments', 'all'] }],
})
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

it.each([false, true])('derives page status without requiring legacy module grants (legacy=%s)', async (allowed) => {
  mocks.get.mockResolvedValue(result('A'))
  await act(async () => root.render(createElement(ModulePermissionsDrawer, {
    user: { ...user('A'), module_codes: allowed ? ['hr'] : [] }, open: true, onClose: vi.fn(),
  })))
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
  expect(document.body.textContent).toContain('模块入口随有效页面访问权限自动生效')
  expect(document.body.textContent).not.toContain('模块入口未开通')
  expect(document.querySelector('[data-platform-notice="warning"]')).toBeNull()
  await act(async () => button('可查看').click())
  await act(async () => mocks.confirm.mock.lastCall![0].onOk())
  expect(document.querySelector('.ant-table-tbody')?.textContent).toContain('可查看')
  expect(mocks.replace).not.toHaveBeenCalled()
})

it('exempts the system administrator from the module prerequisite', async () => {
  mocks.get.mockResolvedValue(result('A'))
  await act(async () => root.render(createElement(ModulePermissionsDrawer, {
    user: { ...user('A'), role: 'admin', module_codes: [] }, open: true, onClose: vi.fn(),
  })))
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
  expect(document.body.textContent).toContain('系统管理员拥有全部权限，无需逐页配置')
  expect(document.body.textContent).not.toContain('请先开通相应模块')
  expect(document.querySelector('[data-platform-notice="warning"]')).toBeNull()
  expect(mocks.replace).not.toHaveBeenCalled()
})

it('auto-expands high risk pages without granting actions and displays editable scope', async () => {
  const data = result('A')
  data.definitions![0].sensitive_actions = [{ key: 'delete', name: '删除员工档案', category: 'destructive', description: '删除员工记录' }]
  data.custom_page_keys = ['hr:employee-management:profile']
  data.grants = [{ page_key: 'hr:employee-management:profile', module_code: 'hr', source: 'user',
    permissions: ['access'], sensitive_actions: [], data_scope: { scope_type: 'departments', department_ids: ['stable-dept'] } }]
  mocks.get.mockResolvedValue(data)
  mocks.departments.mockResolvedValue([{ feishu_department_id: 'stable-dept', name: '质量部' }])
  mocks.replace.mockResolvedValue({ ok: true, data })
  await show('A')
  expect(document.body.textContent).toContain('删除员工档案')
  expect(document.body.textContent).toContain('数据范围')
  expect(document.body.textContent).toContain('指定部门及下级')
  expect(document.body.textContent).toContain('质量部')
  expect(mocks.departments).toHaveBeenCalledTimes(1)
  expect(document.querySelector<HTMLInputElement>('input[value="delete"]')!.checked).toBe(false)
  const confirmation = await preview()
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledWith('A', expect.objectContaining({ grants: [expect.objectContaining({
    data_scope: { scope_type: 'departments', department_ids: ['stable-dept'] }, sensitive_actions: [],
  })] }))
})

it('requires an explicit product selection for the photo ledger and saves all selected products', async () => {
  const pageKey = 'production:shift-log:shift-log-quality'
  const data = result('A')
  data.definitions = [{ page_key: pageKey, module_code: 'production', page_name: '中间体质控数据台账',
    route_path: '/production/shift-log/quality', supported_scope_types: ['all'],
    sensitive_actions: [{ key: 'sync_config', name: '同步配置', category: 'integration_admin', description: '维护飞书来源' }] }]
  data.grants = [{ page_key: pageKey, module_code: 'production', source: 'user',
    permissions: ['access', 'query'], visible_sections: null, data_scope: { scope_type: 'all' } }]
  data.custom_page_keys = [pageKey]
  mocks.get.mockResolvedValue(data)
  mocks.replace.mockResolvedValue({ ok: true, data })
  await show('A')
  expect(document.body.textContent).toContain('可见产品')
  const products = ['MC', 'LN', 'DR', 'FA', 'LV', 'MV', 'TY', 'FL']
  const inputs = products.map(code => document.querySelector<HTMLInputElement>(`input[value="${code}"]`))
  expect(inputs.every(input => input?.checked === false)).toBe(true)
  for (const input of inputs) await act(async () => input!.click())
  const confirmation = await preview()
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledWith('A', expect.objectContaining({
    grants: [expect.objectContaining({ page_key: pageKey, visible_sections: products })],
  }))
})

it('edits and saves the seven scheduling products independently', async () => {
  const pageKey = 'production:plan:scheduling'
  const data: UserPagePermissionsOut = { ...result('A'),
    definitions: [{ page_key: pageKey, module_code: 'production', page_name: '排产计划',
      route_path: '/production/scheduling', supported_scope_types: ['all'],
      sensitive_actions: [{ key: 'delete', name: '删除存档', category: 'destructive', description: '删除存档' }] }],
    custom_page_keys: [pageKey],
    grants: [{ page_key: pageKey, module_code: 'production', source: 'user',
      permissions: ['access', 'query'], data_scope: { scope_type: 'all' }, visible_sections: null }],
  }
  mocks.get.mockResolvedValue(data)
  mocks.replace.mockResolvedValue({ ok: true, data })
  await show('A')
  expect(document.body.textContent).toContain('页面内可见项')
  const codes = ['MC', 'LN', 'DR', 'FA', 'LV', 'MV', 'TY']
  for (const code of codes) expect(document.querySelector<HTMLInputElement>(`input[value="${code}"]`)?.checked).toBe(true)
  expect(document.querySelector('input[value="FL"]')).toBeNull()
  expect(document.querySelector('input[value="sales_plan"]')).toBeNull()
  await act(async () => document.querySelector<HTMLInputElement>('input[value="LN"]')!.click())
  const confirmation = await preview()
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledWith('A', expect.objectContaining({
    grants: [expect.objectContaining({ page_key: pageKey, visible_sections: codes.filter((code) => code !== 'LN') })],
  }))
})

it('saves an explicit workshop list independently of the permission tier', async () => {
  const pageKey = 'equipment:assets'
  const data: UserPagePermissionsOut = { ...result('A'),
    definitions: [{ page_key: pageKey, module_code: 'equipment', page_name: '设备台账',
      route_path: '/equipment/assets', supported_scope_types: ['not_applicable'],
      workshop_scope_options: { '201-1': '201一车间', '201-2': '201二车间' } }],
    custom_page_keys: [pageKey],
    grants: [{ page_key: pageKey, module_code: 'equipment', source: 'user',
      permissions: ['access', 'query'], data_scope: { scope_type: 'not_applicable' }, visible_sections: ['201-1'] }],
  }
  mocks.get.mockResolvedValue(data)
  mocks.replace.mockResolvedValue({ ok: true, data })
  await show('A')
  expect(document.body.textContent).toContain('201一车间')
  const all = [...document.querySelectorAll('label')].find((label) => label.textContent === '全部车间')!
  const checkbox = all.querySelector<HTMLInputElement>('input[type="checkbox"]')!
  expect(checkbox.checked).toBe(false)
  await act(async () => checkbox.click())
  const confirmation = await preview()
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledWith('A', expect.objectContaining({
    grants: [expect.objectContaining({ page_key: pageKey, visible_sections: null, permissions: ['access', 'query'] })],
  }))
})

it.each([false, true])('independently toggles scheduling history correction for a user (existing=%s)', async (existing) => {
  const pageKey = 'production:plan:scheduling'
  const data: UserPagePermissionsOut = { ...result('A'),
    definitions: [{ page_key: pageKey, module_code: 'production', page_name: '排产计划',
      route_path: '/production/scheduling', supported_scope_types: ['all'], sensitive_actions: [
        { key: 'bulk_import', name: '批量导入或覆盖', category: 'bulk_change', description: '上传排产表' },
        { key: 'schedule-archive', name: '排产历史修正', category: 'bulk_change', description: '修正历史列并记录原因' },
      ] }], custom_page_keys: [pageKey],
    grants: [{ page_key: pageKey, module_code: 'production', source: 'user',
      permissions: ['access', 'query', 'operate'], sensitive_actions: existing ? ['bulk_import', 'schedule-archive'] : ['bulk_import'],
      data_scope: { scope_type: 'all' } }],
  }
  mocks.get.mockResolvedValue(data)
  mocks.replace.mockResolvedValue({ ok: true, data })
  await show('A')
  const checkbox = document.querySelector<HTMLInputElement>('input[value="schedule-archive"]')!
  expect(checkbox.checked).toBe(existing)
  await act(async () => checkbox.click())
  expect(checkbox.checked).toBe(!existing)
  expect(document.querySelector<HTMLInputElement>('input[value="bulk_import"]')!.checked).toBe(true)
  const confirmation = await preview(false)
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledWith('A', expect.objectContaining({ grants: [expect.objectContaining({
    page_key: pageKey, sensitive_actions: existing ? ['bulk_import'] : ['bulk_import', 'schedule-archive'],
  })] }))
})

it('saves a high risk user override without an expiry', async () => {
  const data = result('A')
  data.definitions![0].sensitive_actions = [{ key: 'delete', name: '删除员工档案', category: 'destructive', description: '删除员工记录' }]
  data.custom_page_keys = ['hr:employee-management:profile']
  data.grants = [{ page_key: 'hr:employee-management:profile', module_code: 'hr', source: 'user',
    permissions: ['operate'], sensitive_actions: [], data_scope: { scope_type: 'department_tree' } }]
  mocks.get.mockResolvedValue(data)
  mocks.replace.mockResolvedValue({ ok: true, data })
  await show('A')
  await act(async () => document.querySelector<HTMLInputElement>('input[value="delete"]')!.click())
  expect(document.body.textContent).not.toContain('高风险权限需要有效期限')
  expect(button('撤销高风险权限')).toBeTruthy()
  expect([...document.querySelectorAll('button')].some((item) => item.textContent?.includes('续期'))).toBe(false)
  const input = document.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '职责调整')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => button('预览并保存授权').click())
  const confirmation = mocks.confirm.mock.lastCall![0] as { onOk: () => Promise<void> | void }
  await act(async () => { await confirmation.onOk() })
  const grant = mocks.replace.mock.lastCall![1].grants[0]
  expect(grant.sensitive_actions).toEqual(['delete'])
  expect(grant).not.toHaveProperty('sensitive_actions_expires_at')
})

it('limits batch changes to the current search result', async () => {
  const data = result('A')
  data.definitions!.push({ ...data.definitions![0], page_key: 'hr:other', page_name: '其他页面' })
  mocks.get.mockResolvedValue(data)
  await show('A')
  const search = document.querySelector<HTMLInputElement>('input[placeholder="搜索页面名称或权限键"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(search, '其他页面')
    search.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => button('可查看').click())
  const confirmation = mocks.confirm.mock.lastCall![0] as { content: string; onOk: () => Promise<void> | void }
  expect(confirmation.content).toContain('1 个页面')
  await act(async () => { await confirmation.onOk() })
  expect(document.body.textContent).toContain('未保存调整 1 个页面')
})

it('shows the role source and whether a user override expands or restricts it', async () => {
  const data = result('A')
  data.custom_page_keys = ['hr:employee-management:profile']
  data.grants = [{ page_key: 'hr:employee-management:profile', module_code: 'hr', source: 'user',
    permissions: ['access'], sensitive_actions: [], data_scope: { scope_type: 'department_tree', department_ids: [] } }]
  data.role_grants = [{ page_key: 'hr:employee-management:profile', module_code: 'hr', source: 'role',
    source_role_names: ['人事只读', '人事经办'], permissions: ['access', 'query'], sensitive_actions: [],
    role_sources: [
      { role_id: 'role-read', role_name: '人事只读', permissions: ['access', 'query'], sensitive_actions: [],
        data_scope: { scope_type: 'department_tree', department_ids: [] } },
      { role_id: 'role-operate', role_name: '人事经办', permissions: ['access'], sensitive_actions: [],
        data_scope: { scope_type: 'all', department_ids: [] } },
    ],
    data_scope: { scope_type: 'department_tree', department_ids: [] } }]
  mocks.get.mockResolvedValue(data)
  await show('A')
  expect(document.body.textContent).toContain('用户覆盖')
  expect(document.body.textContent).toContain('覆盖收紧')
  expect(document.body.textContent).toContain('角色基线：可查看（人事只读、人事经办）')
  expect(document.body.textContent).toContain('用户覆盖完整替换该页角色基线')
})

it('filters pages that declare independent high risk actions', async () => {
  const data = result('A')
  data.definitions![0].sensitive_actions = [{ key: 'delete', name: '删除员工档案', category: 'destructive', description: '删除员工记录' }]
  data.definitions!.push({ ...data.definitions![0], page_key: 'hr:other', page_name: '普通页面', sensitive_actions: [] })
  mocks.get.mockResolvedValue(data)
  await show('A')
  const filter = [...document.querySelectorAll<HTMLElement>('.ant-segmented-item')]
    .find((item) => item.textContent?.replace(/\s/g, '') === '只看含高风险操作')!
  expect(filter).toBeTruthy()
  await act(async () => filter.click())
  expect(document.body.textContent).toContain('员工档案A')
  expect(document.body.textContent).not.toContain('普通页面')
})
let root: Root
let host: HTMLDivElement
beforeEach(() => {
  vi.clearAllMocks()
  mocks.departments.mockResolvedValue([])
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
async function show(id: string, open = true) {
  await act(async () => {
    root.render(createElement(ModulePermissionsDrawer, { user: user(id), open, onClose: vi.fn() }))
  })
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)) })
}
function button(label: string) {
  const found = [...document.querySelectorAll('button')].find((node) => node.textContent?.replace(/\s/g, '') === label)
  expect(found, label).toBeTruthy()
  return found!
}
async function preview(changeTier = true) {
  if (changeTier) {
    await act(async () => button('可查看').click())
    const batchConfirmation = mocks.confirm.mock.lastCall![0] as { onOk: () => Promise<void> | void }
    await act(async () => { await batchConfirmation.onOk() })
  }
  const input = document.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '职责调整')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => button('预览并保存授权').click())
  expect(mocks.confirm).toHaveBeenCalled()
  return mocks.confirm.mock.lastCall![0] as { onOk: () => Promise<void> | void }
}

it('rejects a confirmation from the previous user', async () => {
  mocks.get.mockImplementation(async (id: string) => result(id))
  await show('A')
  const confirmation = await preview()
  await show('B')
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).not.toHaveBeenCalled()
  expect(document.body.textContent).toContain('员工档案B')
})

it.each([true, false])('ignores a previous user save result (success=%s)', async (ok) => {
  mocks.get.mockImplementation(async (id: string) => result(id))
  const pending = deferred<{ ok: true; data: UserPagePermissionsOut } | { ok: false; message: string }>()
  mocks.replace.mockReturnValue(pending.promise)
  await show('A')
  const confirmation = await preview()
  let save: Promise<void> | void
  await act(async () => { save = confirmation.onOk() })
  expect(button('可查看').disabled).toBe(true)
  expect(document.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!.disabled).toBe(true)
  expect(document.querySelector<HTMLButtonElement>('button[aria-label="快捷授权调整原因"]')?.disabled).toBe(true)
  await act(async () => { void confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledTimes(1)
  await show('B')
  await act(async () => {
    pending.resolve(ok ? { ok: true, data: result('A') } : { ok: false, message: '旧用户版本冲突' })
    await save
  })
  expect(document.body.textContent).toContain('员工档案B')
  expect(document.body.textContent).not.toContain('旧用户版本冲突')
  expect(button('预览并保存授权').disabled).toBe(false)
  expect(mocks.message.success).not.toHaveBeenCalled()
})

it('preserves edits on conflict and invalidates confirmation after closing', async () => {
  mocks.get.mockResolvedValue(result('A'))
  mocks.replace.mockResolvedValue({ ok: false, message: '授权版本冲突', status: 409 })
  await show('A')
  const confirmation = await preview()
  await act(async () => { await confirmation.onOk() })
  expect(document.body.textContent).toContain('本地修改已保留')
  expect(document.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!.value).toBe('职责调整')
  await show('A', false)
  await act(async () => { await confirmation.onOk() })
  expect(mocks.replace).toHaveBeenCalledTimes(1)
})

it('does not reset edits when the parent passes a new object for the same user', async () => {
  mocks.get.mockResolvedValue(result('A'))
  await show('A')
  await preview()
  await show('A')
  expect(mocks.get).toHaveBeenCalledTimes(1)
  expect(document.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!.value).toBe('职责调整')
})

it('ignores a late load from a previous user', async () => {
  const pending = deferred<UserPagePermissionsOut>()
  mocks.get.mockImplementation((id: string) => id === 'A' ? pending.promise : Promise.resolve(result(id)))
  await show('A')
  expect(button('预览并保存授权').disabled).toBe(true)
  await show('B')
  await act(async () => pending.resolve(result('A')))
  expect(document.body.textContent).toContain('员工档案B')
  expect(document.body.textContent).not.toContain('员工档案A')
})

it('saves a selected reason and refreshes the authoritative version', async () => {
  mocks.get.mockResolvedValue(result('A'))
  mocks.replace.mockResolvedValue({ ok: true, data: { ...result('A'), grant_version: 4 } })
  await show('A')
  const footer = document.querySelector('.ant-drawer-footer')!
  const input = footer.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!
  const shortcuts = footer.querySelector<HTMLButtonElement>('button[aria-label="快捷授权调整原因"]')!
  expect(input.maxLength).toBe(20)
  expect(footer.textContent).toContain('0 / 20')
  await act(async () => shortcuts.click())
  const options = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
  expect(options.map((item) => item.textContent)).toEqual(['临时工作授权', '个别数据范围调整', '恢复角色基线'])
  await act(async () => options[0].click())
  expect(input.value).toBe('临时工作授权')
  expect(mocks.confirm).not.toHaveBeenCalled()

  await act(async () => button('可查看').click())
  await act(async () => mocks.confirm.mock.lastCall![0].onOk())
  await act(async () => button('预览并保存授权').click())
  await act(async () => mocks.confirm.mock.lastCall![0].onOk())
  expect(mocks.replace).toHaveBeenCalledWith('A', expect.objectContaining({
    expected_grant_version: 3, reason: '临时工作授权',
    grants: [expect.objectContaining({ mode: 'custom', permissions: ['access', 'query'] })],
  }))
  expect(document.body.textContent).toContain('授权版本 4')
  expect(document.querySelector<HTMLInputElement>('input[placeholder="填写授权调整原因"]')!.value).toBe('')
  expect(mocks.message.success).toHaveBeenCalledTimes(1)
})
