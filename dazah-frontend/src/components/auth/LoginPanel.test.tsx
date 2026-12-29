/* @vitest-environment happy-dom */

import { act, Activity } from 'react'
import { createRoot } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { buildFeishuLoginHref, getLoginErrorMessage, LoginPanel } from './LoginPanel'
import * as loginFeedback from './loginFeedback'
import { rememberAccount, takeRedirectAccount } from './recentAccounts'

vi.mock('next/navigation', () => ({ useRouter: () => ({ replace: vi.fn() }) }))

describe('LoginPanel', () => {
  beforeEach(() => {
    vi.spyOn(window, 'open').mockReturnValue(null)
  })
  afterEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    vi.restoreAllMocks()
  })

  it('preserves one-time logout feedback when login effects reconnect and clears it on a fresh mount', async () => {
    const consume = vi.spyOn(loginFeedback, 'consumeSessionFeedback')
      .mockReturnValueOnce('signedOut')
      .mockReturnValue(undefined)
    const container = document.createElement('div')
    const root = createRoot(container)
    const render = (mode: 'hidden' | 'visible') => act(async () => {
      root.render(
        <Activity mode={mode}>
          <LoginPanel nextPath="/quality" localLoginMode="disabled" />
        </Activity>,
      )
    })
    try {
      await render('visible')
      expect(container.querySelector('h2')?.textContent).toBe('已退出登录')
      await render('hidden')
      await render('visible')
      expect(container.querySelector('h2')?.textContent).toBe('已退出登录')
      expect(consume).toHaveBeenCalledTimes(1)
      await act(async () => root.render(null))
      await render('visible')
      expect(container.querySelector('h2')?.textContent).toBe('欢迎登录')
    } finally {
      act(() => root.unmount())
    }
  })

  it('selects and removes remembered accounts without granting a session', () => {
    vi.useFakeTimers()
    const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => {})
    const container = document.createElement('div')
    const root = createRoot(container)
    const click = (name: string) => act(() => {
      const button = Array.from(container.querySelectorAll('button')).find(item =>
        item.getAttribute('aria-label') === name || item.textContent?.includes(name))
      expect(button).toBeDefined()
      button?.click()
    })
    try {
      rememberAccount('a', '成员甲')
      rememberAccount('b', '成员乙')
      act(() => root.render(<LoginPanel nextPath="/quality" localLoginMode="disabled" />))
      expect(container.textContent).toContain('成员乙')
      expect(container.textContent).not.toContain('继续进入工作台')
      click('切换飞书账号')
      click('成员甲')
      expect(container.textContent).toContain('历史登录账号')
      click('重新授权登录')
      act(() => vi.advanceTimersByTime(450))
      expect(assign).toHaveBeenCalledWith(buildFeishuLoginHref('/quality'))
      expect(takeRedirectAccount()).toBe('a')
      expect(takeRedirectAccount()).toBeUndefined()
      act(() => window.dispatchEvent(new Event('pageshow')))
      click('切换飞书账号')
      click('移除历史账号 成员甲')
      expect(container.textContent).not.toContain('成员甲')
      click('移除历史账号 成员乙')
      expect(container.textContent).toContain('使用飞书登录')
      expect(localStorage.getItem('dazah.feishu.accounts.v1')).toBeNull()
    } finally {
      act(() => root.unmount())
      vi.useRealTimers()
    }
  })

  it('offers a return to work without resubmitting credentials for an active session', () => {
    const markup = renderToStaticMarkup(
      <LoginPanel resume nextPath="/production/scheduling" localLoginMode="disabled" />,
    )
    expect(markup).toContain('欢迎回来')
    expect(markup).toContain('切换飞书账号')
    expect(markup).toContain('继续进入工作台')
    expect(markup).toContain('href="/production/scheduling"')
    expect(markup).not.toContain('/auth/login')
    expect(markup).toContain('/auth/logout')
  })

  it('builds the Feishu login URL with an encoded completion destination', () => {
    expect(buildFeishuLoginHref('/quality?tab=todo')).toBe(
      '/auth/login?next=%2Flogin%2Fcomplete%3Fnext%3D%252Fquality%253Ftab%253Dtodo',
    )
  })

  it('keeps local access hidden when local login is disabled', () => {
    const markup = renderToStaticMarkup(<LoginPanel nextPath="/production" localLoginMode="disabled" />)

    expect(markup).toContain('使用飞书登录')
    expect(markup).not.toContain('外观模式')
    expect(markup).toContain('data-cycle="true"')
    expect(markup).not.toContain('推荐')
    expect(markup).not.toContain('本地账号登录')
    expect(markup).not.toContain('管理员应急登录')
    expect(markup).not.toContain('name="username"')
  })

  it('shows a collapsed local login entry when local login is enabled', () => {
    const markup = renderToStaticMarkup(<LoginPanel nextPath="/production" localLoginMode="enabled" />)

    expect(markup).toContain('本地账号登录')
    expect(markup).toContain('仅限已获授权的企业成员访问')
    expect(markup).toContain('aria-controls="local-login-form"')
    expect(markup).toContain('aria-expanded="false"')
    expect(markup).not.toContain('name="username"')
  })

  it('expands administrator recovery access for a local login error', () => {
    const markup = renderToStaticMarkup(
      <LoginPanel error="local_login_failed" nextPath="/quality" localLoginMode="admin_only" />,
    )

    expect(markup).toContain('管理员应急登录')
    expect(markup).toContain('aria-expanded="true"')
    expect(markup).toContain('账号或密码不正确，请重新输入。')
    expect(markup).toContain('普通本地账号无法登录')
    expect(markup).toContain('name="next" value="/quality"')
    expect(markup).toContain('name="username"')
    expect(markup).toContain('name="password"')
  })

  it('falls back to a generic message for an unknown error', () => {
    expect(getLoginErrorMessage('unexpected_error')).toBe('登录失败，请重新尝试。')
    expect(getLoginErrorMessage('constructor')).toBe('登录失败，请重新尝试。')
    expect(getLoginErrorMessage()).toBeNull()
  })

  it('shows the offline card with retry and recovery actions', () => {
    const markup = renderToStaticMarkup(
      <LoginPanel error="feishu_service_unavailable" nextPath="/quality" localLoginMode="disabled" />,
    )

    expect(markup).toContain('data-emblem="info"')
    expect(markup).toContain('暂时无法连接飞书')
    expect(markup).toContain('重试')
    expect(markup).toContain('返回登录页')
  })

  it.each([
    ['local_login_unavailable', '本地登录服务暂时不可用，请稍后重试。'],
    ['local_login_rate_limited', '登录尝试过于频繁，请稍后重试。'],
    ['local_login_invalid', '账号或密码格式不正确，请检查后重试。'],
  ])('shows %s and keeps the local form ready to retry', (error, message) => {
    const markup = renderToStaticMarkup(
      <LoginPanel error={error} nextPath="/quality/capas?task=a%2Fb#details" localLoginMode="enabled" />,
    )

    expect(markup).toContain('role="alert"')
    expect(markup).toContain(message)
    expect(markup).toContain('aria-expanded="true"')
    expect(markup).toContain('name="next" value="/quality/capas?task=a%2Fb#details"')
    expect(markup).toContain('name="password"')
  })

  it('starts Feishu authentication and expands local login on demand', () => {
    vi.useFakeTimers()
    const container = document.createElement('div')
    document.body.append(container)
    const root = createRoot(container)

    try {
      act(() => {
        root.render(<LoginPanel nextPath="/production" localLoginMode="enabled" />)
      })

      const buttons = Array.from(container.querySelectorAll('button'))
      const feishuButton = buttons.find((button) => button.textContent?.includes('使用飞书登录'))
      const localLoginButton = buttons.find((button) => button.textContent?.includes('本地账号登录'))

      expect(feishuButton).toBeDefined()
      expect(localLoginButton).toBeDefined()

      act(() => localLoginButton?.click())
      expect(localLoginButton?.getAttribute('aria-expanded')).toBe('true')
      expect(container.querySelector('input[name="username"]')).not.toBeNull()

      act(() => localLoginButton?.click())
      const click = (text: string) =>
        act(() =>
          Array.from(container.querySelectorAll('button'))
            .find((b) => b.textContent === text)
            ?.click(),
        )
      click('登录遇到问题？')
      expect(container.querySelector('details')?.open).toBe(true)
      click('返回')
      click('使用飞书登录')
      expect(localLoginButton?.disabled).toBe(true)
      expect(container.querySelector('[role="status"]')?.textContent).toContain('正在连接飞书')
      click('取消')
      expect(container.textContent).toContain('已取消授权')
      click('重新授权')
      act(() => window.dispatchEvent(new Event('pageshow')))
      expect(localLoginButton?.disabled).toBe(false)
      act(() => vi.advanceTimersByTime(12000))
      expect(container.querySelector('[role="alert"]')).toBeNull()
    } finally {
      act(() => root.unmount())
      container.remove()
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  it('navigates once, recovers after timeout and allows retry', () => {
    vi.useFakeTimers()
    const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => {})
    const container = document.createElement('div')
    const root = createRoot(container)
    try {
      act(() =>
        root.render(<LoginPanel nextPath="/quality" localLoginMode="disabled" error="access_denied" />),
      )
      const button = () =>
        Array.from(container.querySelectorAll('button')).find((button) =>
          button.textContent?.includes('重新授权'),
        )!
      act(() => {
        button().click()
        button().click()
      })
      expect(container.querySelector('[role="alert"]')).toBeNull()
      act(() => vi.advanceTimersByTime(420))
      expect(assign).toHaveBeenCalledExactlyOnceWith(buildFeishuLoginHref('/quality'))
      act(() => vi.advanceTimersByTime(12000))
      expect(button().disabled).toBe(false)
      expect(container.querySelector('[role="alert"]')?.textContent).toContain('检查网络后重试')
      act(() => button().click())
      expect(container.querySelector('[role="alert"]')).toBeNull()
      act(() => root.unmount())
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      assign.mockRestore()
      vi.clearAllTimers()
      vi.useRealTimers()
    }
  })

  it('keeps the local POST and fields intact while preventing duplicate submissions', () => {
    const container = document.createElement('div')
    const root = createRoot(container)
    try {
      act(() =>
        root.render(
          <LoginPanel nextPath="/quality" localLoginMode="enabled" error="local_login_failed" />,
        ),
      )
      const form = container.querySelector('form')!
      expect(form.getAttribute('action')).toBe('/auth/local-login')
      expect(form.getAttribute('method')).toBe('post')
      const first = new Event('submit', { bubbles: true, cancelable: true })
      const second = new Event('submit', { bubbles: true, cancelable: true })
      act(() => {
        form.dispatchEvent(first)
        form.dispatchEvent(second)
      })
      expect(first.defaultPrevented).toBe(false)
      expect(second.defaultPrevented).toBe(true)
      expect(container.querySelector('button[type="submit"]')?.textContent).toContain('正在验证账号')
      expect(container.querySelector<HTMLInputElement>('input[name="username"]')?.disabled).toBe(false)
      act(() => window.dispatchEvent(new Event('pageshow')))
      expect(container.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled).toBe(false)
    } finally {
      act(() => root.unmount())
    }
  })
})
