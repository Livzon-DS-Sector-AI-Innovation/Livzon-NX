/* @vitest-environment happy-dom */

import { act, createElement, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ModuleMenu } from '@/lib/menu-config'
import type { User } from '@/types/user'

const navigation = vi.hoisted(() => ({
  push: vi.fn(),
  pathname: '/production',
  searchParams: new URLSearchParams('auth_token=preview'),
}))

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: navigation.push }),
  usePathname: () => navigation.pathname,
  useSearchParams: () => navigation.searchParams,
}))

vi.mock('next/link', () => ({
  default: ({ href, children, onClick, prefetch: _prefetch, ...props }: {
    href: string
    children: ReactNode
    onClick?: (event: MouseEvent) => void
    prefetch?: boolean
  }) => {
    void _prefetch
    return createElement('a', {
      ...props,
      href,
      onClick: (event: MouseEvent) => { event.preventDefault(); onClick?.(event) },
    }, children)
  },
}))

vi.mock('antd', () => ({
  Modal: ({ centered, title, children }: { centered: boolean; title: ReactNode; children: ReactNode }) =>
    createElement('section', { role: 'dialog', 'data-centered': centered }, title, children),
  Avatar: ({ src, onError }: { src?: string; onError?: () => boolean }) =>
    createElement('span', { 'data-avatar': true }, '头像',
      src ? createElement('img', { src, alt: '用户头像', onError }) : null),
}))
vi.mock('@ant-design/icons', () => ({
  LoadingOutlined: () => createElement('span', { 'data-loading': 'true' }),
  UserOutlined: () => null,
}))
vi.mock('@/components/icons', () => ({
  ModuleIcon: () => createElement('span', { 'data-module-icon': 'true' }),
}))

import { TopNav } from './TopNav'

vi.mock('./ToolbarActions', () => ({ ToolbarActions: () => createElement('div', null,
  createElement('button', null, '智能助手'),
) }))

const user: User = {
  id: 'test-user', name: '测试用户', role: 'admin', status: 'active',
  auth_source: 'local', grant_version: 1, module_codes: [], page_permissions: [],
  page_permission_rollouts: {},
}
const modules: ModuleMenu[] = [
  { key: 'production', moduleCode: 'production', label: '生产管理', icon: 'factory', path: '/production', children: [] },
  { key: 'quality', moduleCode: 'quality', label: '质量管理', icon: 'quality', path: '/quality', children: [] },
]

afterEach(() => {
  navigation.push.mockClear()
  navigation.pathname = '/production'
  navigation.searchParams = new URLSearchParams('auth_token=preview')
  vi.unstubAllGlobals()
  window.localStorage.clear()
  document.body.replaceChildren()
})

it('renders module navigation and account actions without page search', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const getItem = vi.spyOn(Storage.prototype, 'getItem')
  const setItem = vi.spyOn(Storage.prototype, 'setItem')
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(createElement(TopNav, { user, modules })))
    expect(host.querySelector('input[type="search"]')).toBeNull()
    expect(host.querySelector('input[type="range"]')?.getAttribute('aria-label')).toBe('横向滚动业务模块')
    expect(host.querySelector('[aria-label="页面搜索结果"]')).toBeNull()
    expect(host.textContent).not.toContain('常搜索页面')
    expect([...host.querySelectorAll('nav[aria-label="业务模块"] a')].map((link) => link.getAttribute('href')))
      .toEqual(['/production', '/quality'])
    expect(host.textContent).toContain('测试用户')
    expect(host.textContent?.indexOf('智能助手')).toBeLessThan(host.textContent?.indexOf('头像') || 0)
    expect(host.textContent).not.toContain('反馈')
    expect(host.textContent).not.toContain('外观')
    expect(host.querySelector('[role="dialog"]')).toBeNull()
    expect(host.querySelector('button[aria-label="个人菜单"]')).toBeNull()
    const toggle = host.querySelector<HTMLButtonElement>('button[aria-label="账户操作"]')!
    expect(toggle.querySelector('svg[data-symbol="right"]')).not.toBeNull()
    const actions = document.getElementById(toggle.getAttribute('aria-controls')!)!
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(actions.hidden).toBe(true)
    await act(async () => toggle.querySelector<HTMLElement>('[data-avatar]')?.click())
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(actions.hidden).toBe(false)
    expect(host.querySelector('[role="dialog"]')).toBeNull()
    const back = host.querySelector<HTMLButtonElement>('button[aria-label="返回登录页"]')
    expect(back?.querySelector('svg')).not.toBeNull()
    expect(back?.title).toContain('保留本次登录')
    const logout = host.querySelector('form[action="/auth/logout/session"][method="post"] button[type="submit"]')
    expect(logout?.getAttribute('aria-label')).toBe('退出登录')
    expect(logout?.querySelector('svg')).not.toBeNull()
    await act(async () => {
      back?.focus()
      back?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    expect(actions.hidden).toBe(true)
    expect(document.activeElement).toBe(toggle)
    await act(async () => toggle.click())
    await act(async () => back?.click())
    expect(navigation.push).toHaveBeenCalledWith('/login?view=resume&next=%2Fproduction')
    expect(getItem).not.toHaveBeenCalled()
    expect(setItem).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    getItem.mockRestore()
    setItem.mockRestore()
  }
})

it('keeps links in order and scrolls the module rail without trapping wheel events at its ends', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const items = Array.from({ length: 12 }, (_, index) => ({
    ...modules[0], key: String(index), path: `/module-${index}`, label: `模块${index}`,
  }))
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(createElement(TopNav, { user, modules: items })))
    const nav = host.querySelector('nav')
    if (!nav) throw new Error('Missing module rail')
    expect(Array.from(nav.querySelectorAll('a'), link => link.textContent)).toEqual(items.map(item => item.label))
    let offset = 0
    Object.defineProperty(nav, 'scrollLeft', {
      get: () => offset,
      set: (value: number) => { offset = Math.min(320, Math.max(0, value)) },
    })
    const wheel = (deltaY: number, ctrlKey = false) => {
      const event = new WheelEvent('wheel', { deltaY, cancelable: true })
      // happy-dom's WheelEvent omits mouse modifiers.
      Object.defineProperty(event, 'ctrlKey', { value: ctrlKey })
      return nav.dispatchEvent(event)
    }
    expect(wheel(-100)).toBe(true)
    expect(wheel(100, true)).toBe(true)
    expect(offset).toBe(0)
    expect(wheel(100)).toBe(false)
    expect(offset).toBe(100)
    expect(wheel(400)).toBe(false)
    expect(wheel(100)).toBe(true)
    await act(async () => root.render(createElement(TopNav, { user, modules })))
    expect(nav.querySelectorAll('a')).toHaveLength(2)
    expect(nav.querySelector('[data-target]')?.textContent).toBe('生产管理')
  } finally {
    await act(async () => root.unmount())
  }
})

describe('TopNav module feedback', () => {
  it('keeps the latest target pending until its own timeout', async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(TopNav, { user, modules })))
      const quality = host.querySelector<HTMLAnchorElement>('a[href="/quality"]')
      await act(async () => quality?.click())
      await act(async () => { vi.advanceTimersByTime(10_000) })
      await act(async () => quality?.click())
      await act(async () => { vi.advanceTimersByTime(5_000) })
      expect(quality?.getAttribute('data-pending')).toBe('true')
      await act(async () => { vi.advanceTimersByTime(10_000) })
      expect(quality?.hasAttribute('data-pending')).toBe(false)
      expect(host.querySelector('[data-target]')?.textContent).toBe('生产管理')
    } finally {
      await act(async () => root.unmount())
      host.remove()
      vi.useRealTimers()
    }
  })

  it('keeps the simulation notice collapsed until requested and restores focus on Escape', async () => {
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(TopNav, {
        user: { ...user, impersonation: { expires_at: '2030-01-01T00:00:00Z' } }, modules,
        impersonationNotice: createElement('span', { 'data-simulation-notice': true }, '模拟视角 · 测试用户'),
      })))
      expect(host.querySelector('button[aria-label="账户操作"]')).toBeNull()
      expect(host.querySelector('[data-navigation-profile] [data-avatar]')).not.toBeNull()
      expect(host.querySelector('form[action="/auth/logout/session"]')).toBeNull()
      expect(host.querySelector('[aria-label="返回登录页"]')).toBeNull()
      expect(host.querySelector('header [data-simulation-notice]')?.textContent).toContain('测试用户')
      expect(host.querySelectorAll('header nav a')).toHaveLength(modules.length)
      const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="模拟身份信息"]')
      const panel = host.querySelector('[data-simulation-notice]')?.parentElement
      expect(trigger?.getAttribute('aria-expanded')).toBe('false')
      expect(panel?.hasAttribute('inert')).toBe(true)
      trigger?.focus()
      await act(async () => trigger?.click())
      expect(panel?.hasAttribute('inert')).toBe(false)
      await act(async () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })))
      expect(panel?.hasAttribute('inert')).toBe(true)
      expect(document.activeElement).toBe(trigger)
      await act(async () => trigger?.click())
      await act(async () => document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })))
      expect(panel?.hasAttribute('inert')).toBe(true)
      expect([...host.querySelectorAll('header button:not([aria-expanded])')].map((button) => button.textContent)).toEqual(['智能助手'])
    } finally {
      await act(async () => root.unmount())
    }
  })
  it('falls back after an avatar error and retries when the avatar URL changes', async () => {
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    const initialUser = { ...user, avatar_url: 'https://avatar.example/old.png' }
    try {
      await act(async () => root.render(createElement(TopNav, { user: initialUser, modules })))
      const image = host.querySelector('img')
      expect(image?.getAttribute('src')).toBe(initialUser.avatar_url)
      await act(async () => image?.dispatchEvent(new Event('error')))
      expect(host.querySelector('img')).toBeNull()
      expect(host.querySelector('[data-avatar]')?.textContent).toBe('头像')
      expect(host.textContent).toContain('测试用户')

      await act(async () => root.render(createElement(TopNav, { user: { ...initialUser }, modules })))
      expect(host.querySelector('img')).toBeNull()

      const updatedUser = { ...user, avatar_url: 'https://avatar.example/new.png' }
      await act(async () => root.render(createElement(TopNav, { user: updatedUser, modules })))
      expect(host.querySelector('img')?.getAttribute('src')).toBe(updatedUser.avatar_url)
      await act(async () => host.querySelector('img')?.dispatchEvent(new Event('error')))
      expect(host.querySelector('img')).toBeNull()

      await act(async () => root.render(createElement(TopNav, { user, modules })))
      expect(host.querySelector('img')).toBeNull()
      expect(host.querySelector('button[aria-label="账户操作"]')?.getAttribute('aria-expanded')).toBe('false')
    } finally {
      await act(async () => root.unmount())
    }
  })

  it('marks the current module and shows pending feedback until navigation completes', async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(createElement(TopNav, { user, modules })))
      const production = host.querySelector<HTMLAnchorElement>('a[href^="/production"]')
      const quality = host.querySelector<HTMLAnchorElement>('a[href^="/quality"]')
      expect(production?.getAttribute('aria-current')).toBe('location')
      expect(quality?.getAttribute('href')).toBe('/quality')
      expect(quality?.hasAttribute('data-pending')).toBe(false)

      await act(async () => quality?.dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true })))
      expect(quality?.hasAttribute('data-pending')).toBe(false)

      await act(async () => quality?.click())
      expect(quality?.getAttribute('data-pending')).toBe('true')
      expect(production?.getAttribute('aria-current')).toBe('location')
      expect(production?.hasAttribute('data-target')).toBe(false)
      expect(quality?.hasAttribute('data-target')).toBe(true)
      expect(quality?.querySelector('[data-loading]')).not.toBeNull()

      navigation.pathname = '/quality'
      await act(async () => root.render(createElement(TopNav, { user, modules })))
      expect(quality?.getAttribute('aria-current')).toBe('location')
      expect(quality?.hasAttribute('data-pending')).toBe(false)

      navigation.pathname = '/production'
      await act(async () => root.render(createElement(TopNav, { user, modules })))
      expect(quality?.hasAttribute('data-pending')).toBe(false)
      expect(production?.getAttribute('data-target')).toBe('true')
    } finally {
      await act(async () => root.unmount())
    }
  })
})
