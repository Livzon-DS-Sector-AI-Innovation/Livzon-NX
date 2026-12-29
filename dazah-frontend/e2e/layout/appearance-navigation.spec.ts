import { expect, test } from '@playwright/test'

test('外观过渡期间可以关闭系统设置，缩窄屏幕后整理工作夹不会进入系统管理', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: 'admin-no-page-grants', url: baseURL! }])
  await page.setViewportSize({ width: 390, height: 844 })
  await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'no-preference' })
  await page.goto('/equipment')
  await page.getByRole('button', { name: '设备管理菜单' }).click()
  const drawer = page.getByRole('dialog', { name: '设备管理菜单' })
  await drawer.getByRole('button', { name: '工作夹', exact: true }).click()
  const organize = drawer.getByRole('button', { name: '整理页面与顺序' })
  await expect(organize).toBeVisible()
  await drawer.getByRole('button', { name: '系统设置' }).click()
  const settings = page.getByRole('dialog', { name: /系统设置/ })
  await expect(settings.getByRole('button', { name: '系统管理' })).toBeVisible()
  const close = settings.getByRole('button', { name: '关闭', exact: true })
  await settings.getByTitle('深色', { exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  // A regular locator click would retry until the transition no longer blocks the pointer.
  const point = await close.evaluate(element => {
    const rect = element.getBoundingClientRect()
    return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
  })
  await page.mouse.click(point.x, point.y)
  await expect(settings).toBeHidden()
  await page.setViewportSize({ width: 320, height: 700 })
  await organize.click()
  await expect(page.getByRole('dialog', { name: /整理「我的工作夹」/ })).toBeVisible()
  await expect(page).toHaveURL(/\/equipment(?:\?|$)/)
})
