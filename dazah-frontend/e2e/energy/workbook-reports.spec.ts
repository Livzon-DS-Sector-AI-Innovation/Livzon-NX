import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('monthly original dataset views replace duplicate navigation and preserve export filters', async ({ page, context, baseURL }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  await page.goto('/energy/reports?year=2026&month=7&dataset=饮用水码', { waitUntil: 'domcontentloaded' })
  const desktopMenu = page.getByRole('complementary', { name: '能源管理侧边栏' })
  await expect(desktopMenu.getByRole('menuitem', { name: '能源报表', exact: true })).toBeVisible()
  await expect(desktopMenu.getByRole('menuitem', { name: '配置管理', exact: true })).toBeVisible()
  await expect(desktopMenu.getByRole('menuitem', { name: /^(用量分析|数据质量)$/ })).toHaveCount(0)
  await expect(page.getByRole('navigation', { name: '能源工作区' })).toHaveCount(0)
  await expect(page.getByRole('combobox', { name: '年份', exact: true })).toBeVisible()
  await expect(page.getByRole('combobox', { name: '月份', exact: true })).toBeVisible()
  await expect(page.getByPlaceholder('开始日期', { exact: true })).toBeVisible()
  await expect(page.getByText('100', { exact: true })).toBeVisible()
  const directory = page.getByRole('navigation', { name: '报表工作表' })
  await expect(directory.getByRole('link')).toHaveCount(21)
  await directory.getByRole('link', { name: '饮用水量', exact: true }).click()
  await expect(page).toHaveURL(/dataset=%E9%A5%AE%E7%94%A8%E6%B0%B4%E9%87%8F/)
  await expect(page.getByText('10', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: /导出报表/, exact: false }).click()
  await expect(page.getByRole('link', { name: '导出当前数据表', exact: true })).toHaveAttribute('href', /year=2026&month=7&dataset=/)
  await expect(page.getByRole('link', { name: '导出全部21张数据表', exact: true })).toHaveAttribute('href', '/api/v1/energy/reporting/workbook/export?year=2026&month=7')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '能源菜单', exact: true }).click()
  await expect(page.getByRole('dialog', { name: '能源菜单' })).toBeVisible()
  const mobileMenu = page.getByRole('dialog', { name: '能源菜单' })
  await expect(mobileMenu.getByRole('menuitem', { name: /^(用量分析|数据质量)$/ })).toHaveCount(0)
  await mobileMenu.getByRole('menuitem', { name: '能源仪表盘', exact: true }).click()
  await expect(page.getByRole('heading', { name: '能源仪表盘', exact: true })).toBeVisible()
  await expect(mobileMenu).toBeHidden()
  expect(errors).toEqual([])
})

test('retired energy pages report page not found when opened directly', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))

  for (const path of ['/energy/analysis', '/energy/data-quality']) {
    await page.goto(path, { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: '页面未找到', exact: true })).toBeVisible()
  }
})
