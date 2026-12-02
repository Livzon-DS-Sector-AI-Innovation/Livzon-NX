import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('同一次服务端渲染共享身份结果，且每次导航重新验证', async ({ context, baseURL }) => {
  const token = `session-check-admin:${randomUUID()}`
  await context.addCookies([{ name: 'auth_token', value: token, url: baseURL! }])
  const readsUrl = `/api/v1/__test/identity-reads?token=${encodeURIComponent(token)}`

  for (const count of [1, 2]) {
    const response = await context.request.get('/settings?tab=users', { maxRedirects: 0, timeout: 30_000 })
    expect(response.status()).toBe(200)
    expect(await response.text()).not.toContain('暂时无法验证登录状态，请重试。')
    const reads = await context.request.get(readsUrl)
    expect(await reads.json()).toEqual(Array.from({ length: count }, () => [null, '/settings']).flat())
  }
})

for (const colorScheme of ['light', 'dark'] as const) {
  test(`${colorScheme} 外观下身份服务故障保留路径与会话，刷新后恢复原页面`, async ({ page, context, baseURL }) => {
    const token = `session-check-restricted:${randomUUID()}`
    const destination = '/no-access?source=identity-retry'
    await page.emulateMedia({ colorScheme })
    await page.setViewportSize({ width: 375, height: 812 })
    await context.addCookies([{ name: 'auth_token', value: token, url: baseURL! }])
    await page.goto(destination)

    await expect(page.getByRole('alert').filter({ hasText: '暂时无法验证登录状态，请重试。' })).toBeVisible()
    await expect(page).toHaveURL((url) => url.pathname + url.search === destination)
    expect((await context.cookies()).find((cookie) => cookie.name === 'auth_token')?.value).toBe(token)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)

    const retry = page.getByRole('button', { name: '重新验证' })
    await retry.focus()
    await expect(retry).toBeFocused()
    await retry.press('Enter')
    await expect(page.getByRole('heading', { name: '账号已登录，暂未分配可访问的业务页面' })).toBeVisible()
    await expect(page).toHaveURL((url) => url.pathname + url.search === destination)
  })
}
