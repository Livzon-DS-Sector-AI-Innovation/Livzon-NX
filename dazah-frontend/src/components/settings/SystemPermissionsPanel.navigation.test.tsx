/* @vitest-environment happy-dom */

import { SettingsNavigation } from './SettingsNavigation'
import { SettingsSectionsProvider } from './SettingsSegmentedNav'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'

vi.mock('@/components/system', () => ({
  RoleManager: () => <div>角色设置内容</div>,
  UserRoleManager: () => <div>用户角色内容</div>,
    DeptRoleMapper: () => <div>角色映射内容</div>,
  PermissionVerification: () => <div>权限检查内容</div>,
}))
vi.mock('./ImpersonationPanel', () => ({ default: () => <div>模拟登录内容</div> }))

import SystemPermissionsPanel from './SystemPermissionsPanel'

it('shows all four disclosure arrows before loading any settings panel', async () => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const navigate = vi.fn()
  try {
    await act(async () => root.render(<SettingsNavigation tab="users" navigate={navigate} />))
    const titles = Array.from(host.querySelectorAll<HTMLElement>('.ant-menu-submenu-title'))
    expect(titles.map(title => title.querySelector('a')?.textContent)).toEqual([
      '权限管理', 'Livzon Agent管理', 'Livzon Agent Task', '审计日志',
    ])
    expect(host.querySelectorAll('.ant-menu-submenu-arrow')).toHaveLength(4)
    expect(host.querySelector('.ant-menu-submenu-open')).toBeNull()
    for (const [index, href] of [
      '/settings?tab=permissions&view=impersonation',
      '/settings?tab=feishu&section=identity',
      '/settings?tab=livzon-task&section=requests',
      '/settings?tab=audit&section=permissions',
    ].entries()) {
      await act(async () => titles[index].click())
      expect(navigate).not.toHaveBeenCalled()
      expect(host.querySelector('.glass-target')?.textContent).toBe('用户管理')
      const children = host.querySelectorAll<HTMLElement>('.ant-menu-submenu-open .ant-menu-item')
      await act(async () => children[1].click())
      expect(navigate).toHaveBeenCalledWith(href)
      navigate.mockClear()
    }
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})

it('switches between authorization and checks without exposing menu management', async () => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    const closeDrawer = vi.fn()
    await act(async () => root.render(
      <SettingsSectionsProvider>
        <SettingsNavigation tab="permissions" navigate={vi.fn()} closeDrawer={closeDrawer} />
        <main><SystemPermissionsPanel roles={[]} departments={[]} deptRules={[]} /></main>
      </SettingsSectionsProvider>
    ))
    const parent = host.querySelector<HTMLElement>('[data-settings-tab="permissions"]')?.closest('.ant-menu-submenu')
    expect(parent?.closest('.sidebar-menu.ant-menu-inline')).toBeTruthy()
    expect(parent?.classList.contains('ant-menu-submenu-open')).toBe(true)
    expect(host.querySelector('main [role="tablist"]')).toBeNull()
    expect(host.querySelector('nav[aria-label="权限管理子导航"]')?.textContent).toContain('角色管理')
    expect(host.textContent).toContain('角色设置内容')
    expect(host.textContent).not.toContain('菜单管理')
    const tabs = Array.from(host.querySelectorAll<HTMLElement>('.ant-menu-sub .ant-menu-item'))
    expect(tabs.map((tab) => tab.textContent)).toEqual(['角色与授权', '权限检查'])
    await act(async () => tabs[0].focus())
    await act(async () => tabs[0].dispatchEvent(new MouseEvent('mouseout', { bubbles: true })))
    await act(async () => tabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true })))
    expect(document.activeElement).toBe(tabs[1])
    await act(async () => tabs[1].click())
    expect(closeDrawer).toHaveBeenCalledOnce()
    expect(tabs[1].classList.contains('glass-target')).toBe(true)
    const checks = host.querySelector('nav[aria-label="权限管理子导航"]')
    const checkButtons = Array.from(checks?.querySelectorAll('button') ?? [])
    expect(checkButtons.map((button) => button.textContent?.trim())).toEqual(['模拟登录', '权限接入检查'])
    expect(checkButtons[0].getAttribute('aria-current')).toBe('page')
    expect(host.textContent).toContain('模拟登录内容')
    expect(host.textContent).not.toContain('权限检查内容')
    expect(host.textContent).not.toContain('角色设置内容')
    expect(host.textContent).not.toContain('菜单管理')
    await act(async () => checkButtons[1].click())
    expect(checkButtons[1].getAttribute('aria-current')).toBe('page')
    expect(host.textContent).toContain('权限检查内容')
    expect(host.textContent).toContain('检查各模块的页面、接口和 Livzon 工具是否完整接入权限体系。')
    expect(host.textContent).not.toContain('模拟登录内容')

    const title = parent?.querySelector<HTMLElement>('.ant-menu-submenu-title')
    await act(async () => title?.click())
    expect(parent?.classList.contains('glass-target')).toBe(true)
    await act(async () => title?.click())
    expect(tabs[1].classList.contains('glass-target')).toBe(true)
    await act(async () => tabs[0].click())
    expect(tabs[0].classList.contains('glass-target')).toBe(true)
    const nav = host.querySelector('nav[aria-label="权限管理子导航"]')
    expect(nav?.textContent).toContain('角色管理')
    expect(nav?.textContent).toContain('用户角色')
    const roleMapping = Array.from(nav!.querySelectorAll('button')).find((button) => button.textContent?.trim() === '角色映射')!
    await act(async () => roleMapping.click())
    expect(roleMapping.getAttribute('aria-current')).toBe('page')
    expect(host.textContent).toContain('角色映射内容')
    const userRoles = Array.from(nav!.querySelectorAll<HTMLButtonElement>('button')).find((button) => button.textContent?.includes('用户角色'))!
    await act(async () => userRoles.click())
    expect(userRoles.getAttribute('aria-current')).toBe('page')
    expect(host.textContent).toContain('用户角色内容')
    expect(host.textContent).not.toContain('权限检查内容')
    await act(async () => tabs[1].click())
    expect(host.textContent).toContain('模拟登录内容')
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})
