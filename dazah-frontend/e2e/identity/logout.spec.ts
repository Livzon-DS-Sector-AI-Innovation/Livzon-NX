import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

const inputs = [
  { token: 'logout-from-nav', path: '/purchasing/supplier', label: '退出登录', colorScheme: 'light', width: 1280 },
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
    if (path !== '/no-access') {
      const toggle = page.getByRole('button', { name: '账户操作' })
      await expect(toggle).toHaveAttribute('aria-expanded', 'false')
      await expect(page.getByRole('button', { name: '退出登录' })).toBeHidden()
      const arrow = toggle.locator('svg[data-symbol="right"]')
      const start = await arrow.boundingBox()
      const back = page.getByRole('button', { name: '返回登录页' })
      const exit = page.getByRole('button', { name: '退出登录' })
      const assistant = page.getByRole('button', { name: '智能助手', exact: true })
      const assistantStart = await assistant.boundingBox()
      await toggle.locator('.ant-avatar').click()
      await expect.poll(async () => {
        const [first, second, end] = await Promise.all([back.boundingBox(), exit.boundingBox(), arrow.boundingBox()])
        return !!(start && first && second && end && assistantStart &&
          start.x < end.x && first.x + first.width <= second.x &&
          second.x + second.width <= end.x && end.x + end.width <= assistantStart.x)
      }).toBe(true)
      expect((await assistant.boundingBox())?.x).toBe(assistantStart?.x)
      await back.click()
      await expect(page).toHaveURL((url) => url.pathname === '/login' && url.searchParams.get('view') === 'resume')
      await page.getByRole('link', { name: '继续进入工作台' }).click()
      await expect(page).toHaveURL((url) => url.pathname === path)
      await expect(page.locator('[inert]')).toHaveCount(0)
      await toggle.press('Enter')
    }
    const logout = page.getByRole('button', { name: label, exact: true })
    await expect(logout).toBeVisible()
    await expect(page.locator('[inert]')).toHaveCount(0)
    await logout.focus()
    await expect(logout).toBeFocused()
    const submitted = page.waitForRequest((request) => new URL(request.url()).pathname === '/auth/logout/session')
    await logout.press('Enter')
    expect((await submitted).method()).toBe('POST')
    await expect(page).toHaveURL(/\/login$/)
    await expect(page.getByRole('heading', {name:'已退出登录'})).toBeVisible()
    if (fixture === 'logout-from-nav') {
      await expect(page.getByText('上次登录的账号')).toBeVisible()
      await expect(page.getByRole('button', { name: '重新授权登录' })).toBeVisible()
      await expect(page.getByText('继续进入工作台')).toHaveCount(0)
    }
    expect((await context.cookies()).some((cookie) => cookie.name === 'auth_token')).toBe(false)
    const revoked = await context.request.get('/api/v1/identity/me', { headers: { Authorization: `Bearer ${token}` } })
    expect(revoked.status()).toBe(401)
    await expect(page.locator('[data-emblem="badge"]')).toBeVisible()
    await page.reload()
    await expect(page.getByRole('heading', { name: '欢迎登录' })).toBeVisible()
    await expect(page.locator('[data-emblem="badge"]')).toBeVisible()
    if (fixture === 'logout-from-nav') {
      await expect(page.getByText('上次登录的账号')).toBeVisible()
      await expect(page.getByText('继续进入工作台')).toHaveCount(0)
    }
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
