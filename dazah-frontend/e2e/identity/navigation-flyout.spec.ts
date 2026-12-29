import { expect, test } from '@playwright/test'

test('module and inline navigation reach a page without moving the parent entry', async ({ context, page }) => {
  await context.addCookies([{ name: 'auth_token', value: 'admin-no-page-grants', url: 'http://127.0.0.1:3200' }])
  await page.goto('/production')

  await page.getByRole('navigation', { name: '业务模块' }).getByRole('link', { name: '质量管理' }).click()
  await expect(page).toHaveURL(/\/quality$/)

  const sidebar = page.locator('aside').first()
  const parent = sidebar.getByText('偏差管理', { exact: true })
  const position = await parent.boundingBox()
  expect(position).not.toBeNull()
  await parent.hover()
  const submenu = sidebar.getByRole('menuitem').filter({ has: page.getByText('偏差管理', { exact: true }) })
  await expect(submenu).toHaveAttribute('aria-expanded', 'false')
  await submenu.press('Enter')
  await expect(submenu).toHaveAttribute('aria-expanded', 'true')
  const ledger = sidebar.getByRole('menuitem', { name: '偏差台账', exact: true })
  await expect(ledger).toBeVisible()
  expect((await parent.boundingBox())?.y).toBe(position?.y)

  await ledger.click()
  await expect(page).toHaveURL(/\/quality\/deviations\/ledger$/)
  await expect(ledger).toHaveClass(/ant-menu-item-selected/)
})
