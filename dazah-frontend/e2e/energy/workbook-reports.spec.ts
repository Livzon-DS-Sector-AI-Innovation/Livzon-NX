import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

for (const appearance of ['light', 'dark'] as const) {
  test(`edits a report field and its cell formula in ${appearance} mode`, async ({ page, context, baseURL }, testInfo) => {
    await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
    await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
    await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
    await page.goto('/energy/reports?year=2026&month=7&dataset=饮用水码', { waitUntil: 'domcontentloaded' })
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    await expect(page.getByRole('button', { name: '新增报表', exact: true })).toBeVisible()
    await page.getByRole('button', { name: '编辑报表', exact: true }).click()
    const cell = page.getByRole('gridcell', { name: '100', exact: true })
    await cell.click()
    const formula = page.getByRole('textbox', { name: '单元格公式栏' })
    await expect(formula).toHaveValue('100')
    await page.getByRole('button', { name: '编辑字段', exact: true }).click()
    const field = page.getByRole('dialog', { name: '编辑报表字段' })
    await field.getByRole('textbox', { name: '字段名称', exact: true }).fill('月度实测')
    await field.getByRole('button', { name: /^应\s*用$/ }).click()
    await expect(field).toBeHidden()
    await expect(page.getByRole('columnheader', { name: /月度实测/ })).toBeVisible()
    await formula.fill('=$B$3+5')
    await formula.press('Enter')
    await expect(page.getByRole('gridcell', { name: '=$B$3+5', exact: true })).toBeVisible()
    const moduleHome = appearance === 'dark'
      ? page.getByRole('menuitem', { name: '能源仪表盘', exact: true })
      : page.getByRole('navigation', { name: '页面层级' }).getByRole('link', { name: '能源管理', exact: true })
    await moduleHome.click()
    const navigation = page.getByRole('dialog', { name: '离开当前报表并放弃未保存的修改？' })
    await expect(navigation).toBeVisible()
    await navigation.getByRole('button', { name: '继续编辑', exact: true }).click()
    await expect(formula).toHaveValue('=$B$3+5')
    await page.screenshot({ path: testInfo.outputPath(`workbook-${appearance}.png`), animations: 'disabled' })
    await page.getByRole('button', { name: '退出编辑', exact: true }).click()
    await page.getByRole('button', { name: '放弃修改', exact: true }).click()
    await expect(cell).toBeVisible()
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(page.getByRole('button', { name: '新增报表', exact: true })).toBeVisible()
  })
}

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
  await page.route(url => url.pathname === '/api/v1/energy/reporting/workbook/export', route => route.fulfill({
    contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    body: 'workbook test download',
  }))
  for (const [label, dataset] of [['导出当前数据表', '饮用水量'], ['导出本月全部工作表', null]] as const) {
    await page.getByRole('button', { name: /导出报表/ }).click()
    await page.getByRole('menuitem', { name: label, exact: true }).click()
    const [request, download] = await Promise.all([
      page.waitForRequest(request => request.url().includes('/reporting/workbook/export?'), { timeout: 15000 }),
      page.waitForEvent('download', { timeout: 15000 }),
      page.getByRole('button', { name: '确认导出', exact: true }).click(),
    ])
    expect(download.suggestedFilename()).toBe('energy-workbook-2026-07.xlsx')
    const params = new URL(request.url()).searchParams
    expect([params.get('year'), params.get('month'), params.get('dataset')]).toEqual(['2026', '7', dataset])
    expect(request.headers()['x-dazah-page-path']).toBe('/energy/reports')
  }
  const result = page.getByRole('region', { name: '报表查询结果' })
  const withDirectory = (await result.boundingBox())!.width
  await page.getByRole('button', { name: '收起目录', exact: true }).click()
  await expect(directory).toHaveCount(0)
  const reportPicker = page.getByRole('combobox', { name: '选择报表', exact: true })
  await expect(reportPicker).toBeVisible()
  expect((await result.boundingBox())!.width).toBeGreaterThan(withDirectory)
  await reportPicker.click()
  await reportPicker.fill('饮用水码')
  await expect(page.getByRole('option', { name: '饮用水码', exact: true })).toBeAttached()
  await reportPicker.press('Enter')
  await expect(page.getByRole('heading', { name: '饮用水码', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '展开目录', exact: true })).toBeVisible()
  await page.getByText('趋势', { exact: true }).click()
  const trend = page.getByRole('region', { name: '101车间水表每日趋势' })
  await expect(trend.locator('canvas').first()).toBeVisible()
  await page.getByText('柱状图', { exact: true }).click()
  await expect(trend.getByText('有值 1 / 1 天')).toBeVisible()
  await trend.getByText('查看每日数值', { exact: true }).click()
  await expect(trend.getByText('100 m3', { exact: true })).toBeVisible()
  await page.getByText('表格', { exact: true }).click()
  await expect(page.getByRole('gridcell', { name: '100', exact: true })).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(reportPicker).toBeVisible()
  await expect(page.getByRole('button', { name: '展开目录', exact: true })).toBeHidden()
  const mobileFilters = page.getByRole('button', { name: '筛选与显示', exact: true })
  await expect(page.getByPlaceholder('开始日期', { exact: true })).toBeHidden()
  await mobileFilters.click()
  await expect(page.getByPlaceholder('开始日期', { exact: true })).toBeVisible()
  await mobileFilters.click()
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

  for (const path of ['/energy/entry', '/energy/analysis', '/energy/data-quality']) {
    await page.goto(path, { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: '页面未找到', exact: true })).toBeVisible()
  }
})

test('retired entry grants do not grant access to the reports route', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: 'energy-retired-entry-grant', url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  const response = await page.goto('/energy/reports?year=2026&month=7&dataset=电量&reading_date=2026-07-02', { waitUntil: 'domcontentloaded' })
  expect(response?.status()).toBe(403)
  await expect(page.getByRole('heading', { name: '页面访问受限' })).toBeVisible()
  await expect(page.getByRole('dialog', { name: '按日填报 · 电量' })).toHaveCount(0)
  await expect(page.getByRole('region', { name: '报表查询结果' })).toHaveCount(0)
})

test('opens and closes the filling drawer from a report without changing menus', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  await page.goto('/energy/reports?year=2026&month=7&dataset=电量', { waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '按日填报', exact: true }).click()
  const drawer = page.getByRole('dialog', { name: '按日填报 · 电量' })
  await expect(drawer.getByLabel('数据日期')).toHaveValue(/2026年07月\d{2}日/)
  await expect(page).toHaveURL(/\/energy\/reports\?.*reading_date=2026-07-/)
  await drawer.getByRole('spinbutton', { name: '101车间电量本次填写' }).fill('12')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '放弃输入并关闭', exact: true }).click()
  await expect(drawer).toBeHidden()
  expect(new URL(page.url()).searchParams.has('reading_date')).toBe(false)
})

test('refreshes the current worksheet when the year or month is selected', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  await page.goto('/energy/reports?year=2026&month=7&dataset=饮用水码', { waitUntil: 'domcontentloaded' })
  const result = page.getByRole('region', { name: '报表查询结果' })
  await expect(result.getByText('2026年7月', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: /^查\s*询$/ })).toHaveCount(0)

  async function selectPeriod(label: '年份' | '月份', option: string, year: string, month: string) {
    const request = page.waitForRequest(request => {
      const url = new URL(request.url())
      return url.pathname.endsWith('/reporting/workbook')
        && url.searchParams.get('year') === year
        && url.searchParams.get('month') === month
        && url.searchParams.get('dataset') === '饮用水码'
    })
    const select = page.getByRole('combobox', { name: label, exact: true })
    await select.click()
    if (label === '年份') await select.fill(year)
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option-content').filter({ hasText: new RegExp(`^${option}$`) }).click()
    await request
    await expect(result.getByText(`${year}年${month}月`, { exact: false })).toBeVisible()
  }

  await selectPeriod('月份', '8月', '2026', '8')
  await selectPeriod('年份', '2025年', '2025', '8')
  await page.getByRole('button', { name: /^重\s*置$/ }).click()
  await expect(page).toHaveURL(/\/energy\/reports$/)
})
