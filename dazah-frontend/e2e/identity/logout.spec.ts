import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

const inputs = [
  { token: 'logout-from-nav', path: '/purchasing/supplier', label: '退出', colorScheme: 'light', width: 1280 },
  { token: 'logout-from-no-access', path: '/no-access', label: '退出登录', colorScheme: 'dark', width: 375 },
] as const

for (const { token: fixture, path, label, colorScheme, width } of inputs) {
  test(`${colorScheme} 外观下从 ${path} 退出并清除会话`, async ({ context, page, baseURL }) => {
    const token = `${fixture}:${randomUUID()}`
    await context.addCookies([{ name: 'auth_token', value: token, url: baseURL! }])
    await page.setViewportSize({ width, height: 812 })
    await page.emulateMedia({ colorScheme })
    await page.goto(path)
    await expect(page).toHaveURL((url) => url.pathname === path)
    const logout = page.getByRole('button', { name: label, exact: true })
    await logout.focus()
    await expect(logout).toBeFocused()
    const submitted = page.waitForRequest((request) => new URL(request.url()).pathname === '/auth/logout/session')
    await logout.press('Enter')
    expect((await submitted).method()).toBe('POST')
    await expect(page).toHaveURL(/\/login$/)
    expect((await context.cookies()).some((cookie) => cookie.name === 'auth_token')).toBe(false)
    const revoked = await context.request.get('/api/v1/identity/me', { headers: { Authorization: `Bearer ${token}` } })
    expect(revoked.status()).toBe(401)
  })
}

test('旧登出链接只读取确认页，第一次撤销失败后可以安全重试', async ({ context, page, baseURL }) => {
  const token = `logout-legacy:${randomUUID()}`
  await context.addCookies([{ name: 'auth_token', value: token, url: baseURL! }])
  const oldLink = await context.request.head('/auth/logout', { maxRedirects: 0 })
  expect(oldLink.status()).toBe(200)
  expect(oldLink.headers()['set-cookie']).toBeUndefined()

  await page.goto('/api/v1/identity/auth/logout')
  await expect(page).toHaveURL(/\/auth\/logout$/)
  await expect(page.getByRole('heading', { name: '确认退出登录' })).toBeVisible()
  expect((await context.cookies()).some((cookie) => cookie.name === 'auth_token')).toBe(true)
  expect((await context.request.get('/api/v1/identity/me')).status()).toBe(200)

  await page.getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/auth\/logout\?error=unconfirmed$/)
  await expect(page.getByRole('alert').filter({ hasText: '暂时无法确认退出结果' })).toBeVisible()
  expect((await context.cookies()).some((cookie) => cookie.name === 'auth_token')).toBe(true)

  await page.getByRole('button', { name: '重试退出' }).click()
  await expect(page).toHaveURL(/\/login$/)
  expect((await context.cookies()).some((cookie) => cookie.name === 'auth_token')).toBe(false)
})
