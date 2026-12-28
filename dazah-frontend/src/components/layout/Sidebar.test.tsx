import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
/* @vitest-environment happy-dom */

import { act, createElement, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { moduleMenus, type ModuleMenu, type SubMenuItem } from '@/lib/menu-config'
import { interceptSidebarNavigation } from '@/lib/sidebar-navigation'
import type { User } from '@/types/user'

import SettingsSegmentedNav, { SettingsSectionsProvider } from '../settings/SettingsSegmentedNav'
import { SystemSettings } from './SystemSettings'
import { FeedbackTrigger } from './feedbackTrigger'

const navigation = vi.hoisted(() => ({
  pathname: '/purchasing',
  push: vi.fn(),
  prefetch: vi.fn(),
  searchParams: new URLSearchParams(),
}))

vi.mock('next/navigation', () => ({
  usePathname: () => navigation.pathname,
  useRouter: () => ({ push: navigation.push, prefetch: navigation.prefetch }),
  useSearchParams: () => navigation.searchParams,
}))

vi.mock('./AppearanceMenu', () => ({ AppearanceMenu: () => createElement('div', null, '外观选择') }))
vi.mock('@ant-design/icons', async (importOriginal) => ({
  ...await importOriginal<typeof import('@ant-design/icons')>(),
  LoadingOutlined: () => createElement('span', { 'data-testid': 'loading-icon' }),
  MenuFoldOutlined: () => null,
  MenuUnfoldOutlined: () => null,
  SettingOutlined: () => null,
}))

vi.mock('antd', () => ({
  Avatar: () => null,
  Modal: ({ centered, title, children }: { centered: boolean; title: ReactNode; children: ReactNode }) =>
    createElement('div', { role: 'dialog', 'data-centered': centered }, title, children),
  Menu: ({ items = [], onClick, onOpenChange, openKeys = [], selectedKeys = [], mode, triggerSubMenuAction }: {
    items?: Array<{
      type?: string
      key?: string | number
      className?: string
      label?: ReactNode
      children?: Array<{ key: string; label: ReactNode }>
      popupClassName?: string
      onTitleClick?: () => void
    } | null>
    onClick?: (info: { key: string }) => void
    onOpenChange?: (keys: string[]) => void
    openKeys?: string[]
    selectedKeys?: string[]
    mode?: string
    triggerSubMenuAction?: string
  }) => createElement(
    'div',
    { 'data-menu-mode': mode, 'data-menu-trigger': triggerSubMenuAction, 'data-selected-keys': selectedKeys.join(',') },
    items.flatMap((item): typeof items => item?.type === 'group' ? item.children ?? [] : [item]).filter(item => item?.key).flatMap((item) => {
      const key = String(item?.key)
      const isOpen = openKeys.includes(key)
      return [
        createElement('button', {
          key,
          'data-menu-key': key,
          className: item?.className,
          'data-popup-class': item?.popupClassName,
          'aria-expanded': item?.children ? isOpen : undefined,
          onMouseEnter: () => triggerSubMenuAction === 'hover' && item?.children && onOpenChange?.([...openKeys, key]),
          onClick: () => item?.children ? onOpenChange?.(isOpen ? openKeys.filter(k => k !== key) : [...openKeys, key]) : onClick?.({ key }),
        }, item?.label),
        ...(isOpen ? item?.children?.map((child) => createElement('button', {
          key: child.key,
          'data-menu-key': child.key,
          onClick: () => onClick?.({ key: child.key }),
        }, child.label)) ?? [] : []),
      ]
    }),
  ),
}))

import { filterMenuItemsByRole, Sidebar } from './Sidebar'
const menuItems: SubMenuItem[] = [
  { key: 'requests', label: '采购申请', path: '/purchasing/request' },
  {
    key: 'settings',
    label: '采购设置',
    path: '/purchasing/settings',
    placement: 'bottom',
    adminOnly: true,
  },
]

const user: User = {
  id: 'test-user',
  name: '测试用户',
  role: 'user',
  status: 'active',
  auth_source: 'local',
  grant_version: 1,
  module_codes: ['procurement'],
  page_permissions: [],
  page_permission_rollouts: {},
}

afterEach(() => {
  navigation.pathname = '/purchasing'
  navigation.searchParams = new URLSearchParams()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  document.body.replaceChildren()
  window.localStorage.clear()
})

describe('Sidebar width control', () => {
  it('shares a transparent native scrollbar across sidebar menus, work folders and the assistant', () => {
    const styles = readFileSync(resolve(process.cwd(), 'src/components/layout/Glass.module.css'), 'utf8')
    expect(styles).toMatch(/\.side :is\(\.routes, \[data-folder-list\]\)\s*\{[^}]*scrollbar-color: var\(--scroll-thumb\) transparent/)
    expect(styles).toContain('::-webkit-scrollbar-button { display: none; }')
    for (const suffix of ['', '-button', '-track', '-thumb', '-thumb:hover']) {
      const selectors = styles.split('}').find(rule => rule.includes(`.assistantScroll::-webkit-scrollbar${suffix},`))
      expect(selectors).toContain(`.side :is(.routes, [data-folder-list])::-webkit-scrollbar${suffix}`)
    }
    expect(styles).toMatch(/::-webkit-scrollbar-thumb\s*\{[^}]*background: var\(--scroll-thumb\) padding-box/)
  })

  it('highlights the reports menu while the filling drawer is open', async () => {
    navigation.pathname = '/energy/reports'
    navigation.searchParams = new URLSearchParams('reading_date=2026-07-02')
    const host = document.createElement('div'); document.body.append(host)
    const root = createRoot(host)
    const modules: ModuleMenu[] = [{ key: 'energy', moduleCode: 'energy', label: '能源管理', icon: 'bolt', path: '/energy', children: [
      { key: 'reports', label: '能源报表', path: '/energy/reports' },
    ] }]
    try {
      await act(async () => root.render(createElement(Sidebar, { user: { ...user, role: 'admin' }, modules })))
      expect(host.querySelector('[data-selected-keys="reports"]')).not.toBeNull()
      expect(host.querySelectorAll('[data-menu-key="reports"]')).toHaveLength(1)
    } finally { await act(async () => root.unmount()) }
  })
  const modules: ModuleMenu[] = [{
    key: 'purchasing', moduleCode: 'procurement', label: '采购管理',
    icon: 'shopping', path: '/purchasing', children: menuItems,
  }]

  it('collapses to a narrow rail and restores the menu', async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(Sidebar, { user, modules })))
      expect(host.querySelector('aside')?.querySelector('h2')).not.toBeNull()
      expect(host.querySelector('aside')?.querySelector('[aria-label="收起侧边栏"]')).not.toBeNull()
      await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="收起侧边栏"]')?.click())
      expect(host.querySelector('aside')?.classList.contains('w-11')).toBe(true)
      expect(host.querySelector('aside')?.querySelector('h2')).toBeNull()
      expect(host.querySelector('[data-menu-key="requests"]')).toBeNull()
      expect(host.querySelector('[aria-label="返回平台首页"]')).toBeNull()
      expect(window.localStorage.getItem(`dazah-sidebar-collapsed:${user.id}`)).toBe('true')
      await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="展开侧边栏"]')?.click())
      expect(host.querySelector('[data-menu-key="requests"]')).not.toBeNull()
    } finally {
      await act(async () => root.unmount())
    }
  })
})

describe('Sidebar role filtering', () => {
  it('exposes delegated purchasing imports only while the action is granted', () => {
    const grants: User['page_permissions'] = [{
      page_key: 'purchasing:settings', module_code: 'procurement', source: 'role',
      permissions: ['access', 'query', 'operate'], sensitive_actions: ['sync_config'],
      data_scope: { scope_type: 'all' },
    }]
    expect(filterMenuItemsByRole(menuItems, false, grants)).toEqual(menuItems)
    grants[0].sensitive_actions = []
    expect(filterMenuItemsByRole(menuItems, false, grants)).toEqual([menuItems[0]])
  })
  it('hides procurement settings from non-admin users', () => {
    expect(filterMenuItemsByRole(menuItems, false)).toEqual([menuItems[0]])
  })

  it('keeps procurement settings visible for administrators', () => {
    expect(filterMenuItemsByRole(menuItems, true)).toEqual(menuItems)
  })
})

it('closes the mobile sidebar before opening the shared feedback dialog', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const actions: string[] = []
  const current = () => actions.push('feedback')
  try {
    await act(async () => root.render(
      <FeedbackTrigger.Provider value={{ current }}>
        <SystemSettings closeDrawer={() => actions.push('close')} />
      </FeedbackTrigger.Provider>,
    ))
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="系统设置"]')?.click())
    const feedback = Array.from(host.querySelectorAll('button')).find(button => button.textContent === '反馈')
    expect(feedback?.previousElementSibling?.textContent).toBe('操作说明')
    await act(async () => feedback?.click())
    expect(actions).toEqual(['close', 'feedback'])
    expect(host.querySelector('[role="dialog"]')).toBeNull()
  } finally {
    await act(async () => root.unmount())
  }
})

describe('system settings entry', () => {
  const modules: ModuleMenu[] = [{
    key: 'purchasing', moduleCode: 'procurement', label: '采购管理',
    icon: 'shopping', path: '/purchasing', children: menuItems,
  }]

  it('switches drawer sections and navigates to a child of an inactive parent', async () => {
    navigation.pathname = '/settings'
    navigation.searchParams = new URLSearchParams('tab=permissions')
    const closeDrawer = vi.fn()
    const change = vi.fn()
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      const render = (tab: string) => root.render(
        <SettingsSectionsProvider>
          <Sidebar user={{ ...user, role: 'admin', roles: ['super_admin'] }} modules={modules} closeDrawer={closeDrawer} />
          <SettingsSegmentedNav tab={tab} ariaLabel="分类" panelId="test-panel" activeKey="roles"
            items={[{ key: 'roles', label: '角色与授权' }, { key: 'checks', label: '权限检查' }]} onChange={change} />
        </SettingsSectionsProvider>
      )
      await act(async () => render('permissions'))
      const checks = host.querySelector<HTMLButtonElement>('aside [data-menu-key="permissions:checks"]')
      expect(checks?.textContent).toBe('权限检查')
      await act(async () => checks?.click())
      expect(change).toHaveBeenCalledWith('checks')
      expect(closeDrawer).toHaveBeenCalledOnce()
      const audit = host.querySelector<HTMLButtonElement>('[data-menu-key="audit"]')
      expect(audit?.getAttribute('aria-expanded')).toBe('false')
      await act(async () => audit?.click())
      expect(navigation.push).not.toHaveBeenCalled()
      expect(host.querySelector('[data-menu-key="permissions:checks"]')).toBeNull()
      const business = host.querySelector<HTMLButtonElement>('[data-menu-key="audit:business"]')
      await act(async () => business?.click())
      expect(navigation.push).toHaveBeenCalledWith('/settings?tab=audit&section=business')
    } finally {
      await act(async () => root.unmount())
      host.remove()
    }
  })

  it.each([
    { account: { ...user, role: 'admin' as const, roles: ['super_admin'] }, canManage: true },
    { account: { ...user, role: 'admin' as const, roles: ['ordinary_admin'] }, canManage: false },
    { account: user, canManage: false },
  ])('opens settings for $account.role with roles $account.roles, management access $canManage', async ({ account, canManage }) => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(Sidebar, {
        user: account, modules,
      })))
      const settings = host.querySelector<HTMLButtonElement>('[aria-label="系统设置"]')
      expect(settings).not.toBeNull()
      expect(host.textContent).not.toContain('v0.1.1')
      expect(host.querySelector('[aria-label="返回平台首页"]')).not.toBeNull()
      if (settings) {
        expect(settings.textContent).toBe('')
        expect(settings.closest('aside')).toBe(host.querySelector('aside'))
        await act(async () => settings.click())
        expect(navigation.push).not.toHaveBeenCalled()
        const dialog = host.querySelector('[role="dialog"][data-centered="true"]')
        expect(dialog?.textContent).toContain('外观模式')
        expect(dialog?.textContent).toContain('主题配色')
        expect(dialog?.textContent).not.toMatch(/顶部模块数|对照/)
        const help = Array.from(dialog?.querySelectorAll('button') ?? []).find(button => button.textContent === '操作说明')
        await act(async () => help?.click())
        expect(dialog?.textContent).toContain('跨模块收藏')
        await act(async () => dialog?.querySelector<HTMLButtonElement>('[aria-label="返回上一级"]')?.click())
        expect(dialog?.textContent).toContain('主题配色')
        expect(dialog?.querySelector('[aria-label="返回上一级"]')).toBeNull()
        const admin = Array.from(dialog?.querySelectorAll('button') ?? []).find(button => button.textContent === '系统管理')
        expect(Boolean(admin)).toBe(canManage)
        if (canManage) {
          await act(async () => admin?.click())
          expect(navigation.push).toHaveBeenCalledWith('/settings')
        } else {
          await act(async () => dialog?.querySelector<HTMLButtonElement>('[aria-label="关闭"]')?.click())
          expect(navigation.push).not.toHaveBeenCalled()
        }
        expect(host.querySelector('[role="dialog"]')).toBeNull()
        await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="收起侧边栏"]')?.click())
        expect(host.querySelector('[aria-label="系统设置"]')).not.toBeNull()
      }
    } finally {
      await act(async () => root.unmount())
    }
  })
})

describe('Sidebar navigation feedback', () => {
  it.each([
    { key: 'purchasing', label: '采购管理', path: '/purchasing', detailPath: '/purchasing/request' },
    { key: 'safety', label: '安全管理', path: '/safety', detailPath: '/safety/scheduled-tasks' },
  ])('returns from a $label page to its module entry via the title', async ({ key, label, path, detailPath }) => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    navigation.pathname = detailPath
    const modules: ModuleMenu[] = [{
      key, moduleCode: key, label, icon: 'module', path,
      children: [{ key: 'detail', label: '详情', path: detailPath }],
    }]
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(Sidebar, { user, modules })))
      const heading = host.querySelector('h2')
      const title = heading?.querySelector<HTMLAnchorElement>('a')
      expect(heading?.className).toContain('text-[18px]')
      expect(heading?.className).toContain('font-semibold')
      expect(title?.textContent).toBe(label)
      expect(title?.getAttribute('aria-label')).toBe(`返回${label}首页`)
      expect(title?.getAttribute('title')).toBe(`点击返回${label}首页`)
      expect(title?.getAttribute('href')).toBe(path)
      expect(title?.classList.contains('sidebar-module-title')).toBe(true)
      expect(title?.className).toContain('hover:bg-[var(--color-surface)]')
      expect(title?.className).toContain('cursor-pointer')
      expect(title?.tabIndex).toBe(0)
      expect(title?.querySelector('[aria-hidden="true"]')).not.toBeNull()
      expect(heading?.parentElement?.className).toContain('border-b')
      expect(heading?.parentElement?.querySelector('[aria-label="收起侧边栏"]')).not.toBeNull()

      await act(async () => title?.focus())
      expect(document.activeElement).toBe(title)
      expect(navigation.prefetch).toHaveBeenCalledWith(path)

      await act(async () => title?.click())
      expect(navigation.push).toHaveBeenCalledWith(path)
      expect(host.querySelector('[role="status"]')?.textContent).toContain('正在打开页面')

      navigation.pathname = path
      await act(async () => root.render(createElement(Sidebar, { user, modules })))
      expect(host.querySelector('[role="status"]')).toBeNull()
      await act(async () => title?.click())
      expect(navigation.push).toHaveBeenCalledTimes(1)
    } finally {
      await act(async () => root.unmount())
    }
  })

  it('keeps module headings black across link states', () => {
    const styles = readFileSync(resolve(process.cwd(), 'src/app/globals.css'), 'utf8')
    expect(styles).toMatch(/\.sidebar-module-title,\s*\.sidebar-module-title:hover,\s*\.sidebar-module-title:focus-visible\s*\{\s*color:\s*var\(--color-ink-deep\)/)
  })

  it('shows a live pending message after navigation is approved and until the route changes', async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    navigation.searchParams = new URLSearchParams('auth_token=preview')
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    const modules: ModuleMenu[] = [{
      key: 'purchasing',
      moduleCode: 'procurement',
      label: '采购管理',
      icon: 'shopping',
      path: '/purchasing',
      children: menuItems,
    }]
    const confirm = vi.fn<(proceed: () => void) => void>()
    const stopIntercepting = interceptSidebarNavigation(confirm)

    try {
      await act(async () => {
        root.render(createElement(Sidebar, { user, modules }))
      })

      const requestMenu = host.querySelector<HTMLButtonElement>('[data-menu-key="requests"]')
      expect(requestMenu).not.toBeNull()

      await act(async () => requestMenu?.click())

      expect(confirm).toHaveBeenCalledOnce()
      expect(navigation.push).not.toHaveBeenCalled()
      expect(host.querySelector('[role="status"]')).toBeNull()
      expect(host.querySelector('.glass-target')).toBeNull()
      await act(async () => confirm.mock.calls[0][0]())
      expect(host.querySelector('.glass-target')?.textContent).toBe('采购申请')
      expect(navigation.push).toHaveBeenCalledWith('/purchasing/request')
      const status = host.querySelector<HTMLElement>('[role="status"]')
      expect(status?.textContent).toContain('正在打开页面')
      expect(status?.closest('aside')).toBeNull()
      expect(status?.classList.contains('fixed')).toBe(true)
      expect(host.querySelector('[data-testid="loading-icon"]')).not.toBeNull()

      navigation.pathname = '/purchasing/request'
      await act(async () => {
        root.render(createElement(Sidebar, { user, modules }))
      })
      expect(host.querySelector('[role="status"]')).toBeNull()
    } finally {
      stopIntercepting()
      await act(async () => root.unmount())
    }
  })
})

describe('Sidebar inline menu', () => {
  const modules: ModuleMenu[] = [{
    key: 'purchasing', moduleCode: 'procurement', label: '采购管理',
    icon: 'shopping', path: '/purchasing', children: [{
      key: 'orders', label: '订单管理', path: '/purchasing/orders', children: [
        { key: 'order-list', label: '订单列表', path: '/purchasing/orders' },
      ],
    }],
  }]

  it('opens in place on click and expands the selected branch after navigation', async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(Sidebar, { user, modules })))
      expect(host.querySelector('[data-menu-mode="inline"][data-menu-trigger="click"]')).not.toBeNull()
      const parent = host.querySelector<HTMLButtonElement>('[data-menu-key="orders"]')
      expect(parent?.dataset.popupClass).toBeUndefined()
      expect(parent?.getAttribute('aria-expanded')).toBe('false')

      await act(async () => parent?.dispatchEvent(new MouseEvent('mouseover', { bubbles: true })))
      expect(parent?.getAttribute('aria-expanded')).toBe('false')
      await act(async () => parent?.click())
      expect(parent?.getAttribute('aria-expanded')).toBe('true')
      await act(async () => parent?.click())
      expect(parent?.getAttribute('aria-expanded')).toBe('false')
      await act(async () => parent?.click())
      expect(parent?.getAttribute('aria-expanded')).toBe('true')

      await act(async () => host.querySelector<HTMLButtonElement>('[data-menu-key="order-list"]')?.click())
      expect(navigation.push).toHaveBeenCalledWith('/purchasing/orders')
      expect(parent?.getAttribute('aria-expanded')).toBe('true')
      navigation.pathname = '/purchasing/orders'
      await act(async () => root.render(createElement(Sidebar, { user, modules })))
      expect(parent?.getAttribute('aria-expanded')).toBe('true')
      expect(host.querySelector('[data-menu-key="order-list"]')).not.toBeNull()
    } finally {
      await act(async () => root.unmount())
    }
  })
})

describe('Sidebar parent navigation contract', () => {
  const source = readFileSync(
    resolve(process.cwd(), 'src/components/layout/Sidebar.tsx'),
    'utf8',
  )

  it('routes parent labels with a path without toggling collapse', () => {
    // 带 path 的父级（如仓储三个仪表盘入口）点击标签导航到落地页，
    // 且必须阻止事件冒泡以免同时触发展开/收起
    expect(source).toContain('onParentNavigate')
    expect(source).toContain('event.stopPropagation()')
    expect(source).toContain('onParentNavigate?.(item.path)')
  })
})

describe('Sidebar dashboard entries', () => {
  const modules: ModuleMenu[] = [{
    key: 'quality', moduleCode: 'quality', label: '质量管理', icon: 'quality', path: '/quality',
    children: [
      { key: 'deviations', label: '偏差管理', path: '/quality/deviations', dashboard: true, children: [
        { key: 'deviation-ledger', label: '偏差台账', path: '/quality/deviations/ledger' },
      ] },
      { key: 'inspection', label: '质量检验', path: '/quality/inspection', children: [
        { key: 'items', label: '物品管理', path: '/quality/inspection/items' },
      ] },
    ],
  }]

  it('keeps dashboard labels plain while preserving direct navigation and group expansion', async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    navigation.pathname = '/quality'
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(Sidebar, { user, modules })))
      const dashboard = host.querySelector<HTMLElement>('[aria-label="打开偏差管理仪表盘"]')
      expect(dashboard?.textContent).toBe('偏差管理')
      await act(async () => dashboard?.click())
      expect(navigation.push).toHaveBeenCalledWith('/quality/deviations')

      const inspection = host.querySelector<HTMLButtonElement>('[data-menu-key="inspection"]')
      expect(inspection?.textContent).not.toContain('仪表盘')
      await act(async () => inspection?.click())
      expect(inspection?.getAttribute('aria-expanded')).toBe('true')
      expect(navigation.push).not.toHaveBeenCalledWith('/quality/inspection')
    } finally {
      await act(async () => root.unmount())
    }
  })
})

describe('Sidebar equipment console entries', () => {
  const equipment = moduleMenus.find((menu) => menu.key === 'equipment')!
  const renderSidebar = async (modules = [equipment]) => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    await act(async () => root.render(createElement(Sidebar, { user: { ...user, role: 'admin' }, modules })))
    return { host, unmount: () => act(async () => root.unmount()) }
  }
  const menuKeys = (host: HTMLElement) =>
    Array.from(host.querySelectorAll('[data-menu-key]')).map((node) => node.getAttribute('data-menu-key'))

  it('lists summary, inspection, repair and ledger in order and highlights the active module', async () => {
    navigation.pathname = '/equipment'
    navigation.searchParams = new URLSearchParams('workshop=101-1&module=maintenance')
    const { host, unmount } = await renderSidebar()
    try {
      expect(menuKeys(host)).toEqual(['summary', 'inspection', 'maintenance', 'assets', 'feishu-sync'])
      expect(Array.from(host.querySelectorAll('[data-menu-key]')).map((node) => node.textContent))
        .toEqual(['检修汇总', '设备巡检', '设备检修', '设备台账', '飞书同步管理'])
      expect(host.querySelector('[data-selected-keys="maintenance"]')).not.toBeNull()
    } finally {
      await unmount()
    }
  })

  it('opens the equipment sync overview for all visible workshops', async () => {
    navigation.pathname = '/equipment'
    navigation.searchParams = new URLSearchParams('workshop=103&module=maintenance')
    const { host, unmount } = await renderSidebar()
    try {
      await act(async () => host.querySelector<HTMLButtonElement>('[data-menu-key="feishu-sync"]')?.click())
      expect(navigation.push).toHaveBeenCalledWith('/equipment/feishu-sync')
    } finally {
      await unmount()
    }
  })

  it('keeps the current workshop when switching to another equipment module', async () => {
    navigation.pathname = '/equipment'
    navigation.searchParams = new URLSearchParams('workshop=101-1&module=inspection')
    const { host, unmount } = await renderSidebar()
    try {
      await act(async () => host.querySelector<HTMLButtonElement>('[data-menu-key="assets"]')?.click())
      expect(navigation.push).toHaveBeenCalledWith('/equipment?module=assets&workshop=101-1')
    } finally {
      await unmount()
    }
  })

  it('enters a module without inventing a workshop when the current URL has none', async () => {
    navigation.pathname = '/equipment'
    navigation.searchParams = new URLSearchParams('module=inspection')
    const { host, unmount } = await renderSidebar()
    try {
      await act(async () => host.querySelector<HTMLButtonElement>('[data-menu-key="maintenance"]')?.click())
      expect(navigation.push).toHaveBeenCalledWith('/equipment?module=maintenance')
    } finally {
      await unmount()
    }
  })

  it('links the module title to the summary entry without carrying the workshop', async () => {
    navigation.pathname = '/equipment'
    navigation.searchParams = new URLSearchParams('workshop=103&module=assets')
    const { host, unmount } = await renderSidebar()
    try {
      // 检修汇总是跨车间视角，也是工作台的默认落地：回到模块首页时不携带车间
      const title = host.querySelector<HTMLAnchorElement>('a[aria-label="返回设备管理首页"]')
      expect(title?.getAttribute('href')).toBe('/equipment?module=summary')
      await act(async () => title?.click())
      expect(navigation.push).toHaveBeenCalledWith('/equipment?module=summary')
    } finally {
      await unmount()
    }
  })

  it('links the module title to the first visible entry and keeps the workshop when the summary is hidden', async () => {
    navigation.pathname = '/equipment'
    navigation.searchParams = new URLSearchParams('workshop=103&module=assets')
    const withoutSummary = { ...equipment, children: equipment.children.filter((item) => item.key !== 'summary') }
    const { host, unmount } = await renderSidebar([withoutSummary])
    try {
      const title = host.querySelector<HTMLAnchorElement>('a[aria-label="返回设备管理首页"]')
      expect(title?.getAttribute('href')).toBe('/equipment?module=inspection&workshop=103')
      await act(async () => title?.click())
      expect(navigation.push).toHaveBeenCalledWith('/equipment?module=inspection&workshop=103')
    } finally {
      await unmount()
    }
  })
})
