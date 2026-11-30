import { expect, test } from '@playwright/test'

for (const width of [1280, 820, 375]) {
  test(`登录入口在 ${width}px 下显示完整布局与错误恢复`, async ({ page, context }) => {
    await context.addCookies([{ name: 'auth_token', value: 'invalid-session', url: 'http://127.0.0.1:3200' }])
    await page.setViewportSize({ width, height: 850 })
    await page.goto('/login?error=access_denied')
    await expect(page.getByRole('heading', { name: '欢迎登录' })).toBeVisible()
    await expect(page.getByRole('alert').filter({ hasText: '你已取消飞书授权' })).toBeVisible()
    await expect(page.getByRole('list', { name: '登录流程' })).toBeVisible()
    if (width === 1280) {
      await expect(page.getByRole('region', { name: '平台介绍' })).toBeVisible()
      await expect(page.getByRole('list', { name: '平台业务能力' })).toBeVisible()
    } else {
      await expect(page.getByRole('region', { name: '平台介绍' })).toBeHidden()
    }
    const login = page.getByRole('button', { name: '使用飞书企业账号登录' })
    await expect(login).toBeVisible()
    await login.focus()
    await expect(login).toBeFocused()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}

for (const colorScheme of ['light', 'dark'] as const) {
  test(`${colorScheme} 外观下登录后端不可用时保留目标页面并允许重试`, async ({ page }) => {
    await page.emulateMedia({ colorScheme })
    await page.goto('/login?next=%2Fquality%3Ftab%3Dtodo')
    const login = page.getByRole('button', { name: '使用飞书企业账号登录' })
    await login.click()
    await expect(page.getByRole('alert')).toContainText('飞书登录服务暂时不可用，请稍后重试。')
    expect(new URL(page.url()).searchParams.get('next')).toBe('/quality?tab=todo')
    await expect(login).toBeEnabled()
  })
}

test('旧飞书登录地址在后端不可用时也返回登录页', async ({ page }) => {
  await page.goto('/api/v1/identity/auth/login?next=%2Flogin%2Fcomplete%3Fnext%3D%252Fproduction')
  await expect(page).toHaveURL(/\/login\?/)
  await expect(page.getByRole('alert')).toContainText('飞书登录服务暂时不可用，请稍后重试。')
  expect(new URL(page.url()).searchParams.get('next')).toBe('/production')
})

test('认证入口未完成跳转时恢复操作', async ({ page, context }) => {
  await context.addCookies([{ name: 'auth_token', value: 'invalid-session', url: 'http://127.0.0.1:3200' }])
  // A no-content response retains the current page instead of completing navigation.
  await page.route('**/auth/login?**', route => route.fulfill({ status: 204 }))
  await page.goto('/login')
  await page.getByRole('button', { name: '使用飞书企业账号登录' }).click()
  await expect(page.getByRole('button', { name: '正在打开飞书认证…' })).toBeDisabled()
  await expect(page.getByRole('status')).toContainText('正在前往飞书')
  await expect(page.getByRole('alert').filter({ hasText: '检查网络后重试' })).toBeVisible({ timeout: 15000 })
  await expect(page.getByRole('button', { name: '使用飞书企业账号登录' })).toBeEnabled()
})
