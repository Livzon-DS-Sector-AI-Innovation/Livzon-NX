import { selectAppearance } from '../appearance'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test('workbook distinguishes missing, not applicable and zero in both appearances', async ({ page, context, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  await page.route('**/api/v1/energy/reporting/workbook?*', route => route.fulfill({ json: { data: {
    year: 2028, month: 1, dataset: '日用量', available_count: 1, expected_count: 2,
    columns: [{ key: '5', label: '外供蒸汽占比', unit: '比例', quantity_kind: 'ratio', value_kind: 'usage' }],
    rows: [
      { date: '2028-01-01', cells: { '5': { value: null, status: 'missing_dependency' } } },
      { date: '2028-01-02', cells: { '5': { value: null, status: 'not_applicable' } } },
      { date: '2028-01-03', cells: { '5': { value: '0', status: 'complete', provenance: { calculation_policy: 'same-day-formulas-v2-source-review', formula: '分子 / 分母', reference: { reported_value: '999' } } } } },
    ],
  } } }))
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto('/energy/reports?year=2028&month=1&dataset=日总量', { waitUntil: 'domcontentloaded' })
  for (const appearance of ['light', 'dark']) {
    await selectAppearance(page, appearance === 'light' ? '浅色' : '深色')
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    await expect(page.getByRole('row').filter({ hasText: '2028-01-01' }).locator('td').nth(1)).toBeEmpty()
    await expect(page.getByRole('row').filter({ hasText: '2028-01-02' }).locator('td').nth(1)).toHaveText('不适用')
    const calculatedZero = page.getByRole('row').filter({ hasText: '2028-01-03' }).locator('td').nth(1)
    await expect(calculatedZero).toHaveText('0')
    await calculatedZero.hover()
    await expect(calculatedZero.locator('u')).toHaveCount(0)
    await expect(page.getByRole('tooltip')).toHaveCount(0)
    await page.mouse.move(0, 0)
    await page.waitForTimeout(1200)
    await page.screenshot({ path: test.info().outputPath(`workbook-${appearance}.png`), fullPage: true, animations: 'disabled' })
  }
  expect(errors).toEqual([])
})

test('dashboard shows four chart views with no expanded details across periods and appearances', async ({ page, context, baseURL }) => {
  const errors: string[] = []
  const requested: URL[] = []
  page.on('pageerror', error => errors.push(error.message))
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  await page.route('**/api/v1/energy/reporting/workbook?*', route => {
    const url = new URL(route.request().url())
    requested.push(url)
    const year = Number(url.searchParams.get('year'))
    const month = Number(url.searchParams.get('month'))
    const days = new Date(year, month, 0).getDate()
    const dataset = url.searchParams.get('dataset')!
    if (month === 5) return route.fulfill({ status: 409, json: { message: '原始读数来源与原表公式冲突' } })
    const keys = ['2', '3', '4', '5', '6', '7', '8', '9', '10']
    const steam: Record<string, string> = { '2': '90', '3': '10', '4': '100', '5': '0.1' }
    return route.fulfill({ json: { data: {
      year, month, dataset, available_count: days, expected_count: days,
      columns: keys.map(key => ({ key, label: key === '6' ? '电日用量' : '原表字段', unit: key === '5' ? '比例' : '待确认', quantity_kind: key === '5' ? 'ratio' : 'volume', value_kind: 'usage' })),
      rows: Array.from({ length: days }, (_, index) => ({ date: `${year}-${String(month).padStart(2, '0')}-${String(index + 1).padStart(2, '0')}`, cells: Object.fromEntries(keys.map(key => [key, { value: steam[key] ?? String((index + 1) * 100 + (2026 - year) * 10), status: 'complete', provenance: {} }])) })),
    } } })
  })
  await page.setViewportSize({ width: 1280, height: 1000 })
  await page.goto('/energy?year=2026&month=7', { waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('combobox', { name: '年份', exact: true })).toBeVisible()
  await expect(page.getByRole('combobox', { name: '月份', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: '7 月能源概览' })).toBeVisible()
  await expect(page.getByRole('region', { name: '蒸汽', exact: true }).locator('button[aria-pressed]')).toHaveCount(4)
  await expect(page.getByRole('region', { name: '其他能源用量', exact: true }).locator('button[aria-pressed]')).toHaveCount(5)
  await expect(page.locator('.echarts-for-react')).toHaveCount(4)
  await expect(page.getByText('蒸汽来源构成', { exact: true })).toBeVisible()
  await expect(page.getByText('数据覆盖', { exact: true })).toBeVisible()
  await expect(page.locator('main .ant-collapse')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /查\s*询/, exact: true })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '能源仪表盘', exact: true })).toHaveCount(1)
  await expect.poll(() => new Set(requested.map(url => url.searchParams.get('month'))).size).toBe(4)
  expect(requested.every(url => !url.searchParams.has('baseline'))).toBe(true)
  expect(requested.every(url => url.searchParams.get('dataset') === '日用量')).toBe(true)
  await expect(page.getByText('部分月份原表暂不可用')).toHaveCount(0)
  await page.getByRole('button', { name: /外供蒸汽占比/ }).click()
  await expect(page.getByText('外供蒸汽占比每日趋势', { exact: true })).toBeVisible()
  await expect(page.getByText('月占比', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: /饮用水/ }).click()
  await expect(page.getByText('饮用水每日趋势', { exact: true })).toBeVisible()
  await page.getByText('日均', { exact: true }).first().click()
  await expect(page.getByText('查看月度数值', { exact: true })).toHaveCount(0)
  await page.getByRole('combobox', { name: '月份', exact: true }).click()
  await expect(page.getByText('7—10 月连续数据', { exact: true })).toHaveCount(0)
  await page.locator('.ant-select-item-option[title="9月"]').click()
  await expect(page.getByRole('heading', { name: '9 月能源概览' })).toBeVisible()
  await expect(page.getByText('饮用水每日趋势', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(/year=2026&month=9/)
  for (const appearance of ['light', 'dark']) {
    await selectAppearance(page, appearance === 'light' ? '浅色' : '深色')
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    // Let the appearance reveal and ECharts canvas animation finish for visual QA.
    await page.waitForTimeout(1200)
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 1000 })
      await expect(page.locator('.echarts-for-react')).toHaveCount(4)
      await expect.poll(() => page.locator('.echarts-for-react').evaluateAll(nodes => nodes.every(node => {
        const bounds = node.getBoundingClientRect()
        const canvas = node.querySelector('canvas')?.getBoundingClientRect()
        return canvas !== undefined && Math.abs(canvas.width - bounds.width) < 2
      }))).toBe(true)

      const button = page.getByRole('main').locator('button[aria-pressed]').first()
      const bounds = await button.boundingBox()
      expect(bounds!.width).toBeGreaterThan(100)
      expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
      await page.screenshot({ path: test.info().outputPath(`dashboard-${appearance}-${width}.png`), fullPage: true, animations: 'disabled' })
    }
    await page.setViewportSize({ width: 1280, height: 1000 })
  }
  await expect(page.getByText('查看日用量明细', { exact: true })).toHaveCount(0)
  await page.getByRole('combobox', { name: '年份', exact: true }).fill('2025')
  await page.locator('.ant-select-item-option[title="2025年"]').click()
  await expect(page).toHaveURL(/year=2025&month=9/)
  await expect(page.getByRole('heading', { name: '9 月能源概览' })).toBeVisible()
  await expect(page.getByText('饮用水每日趋势', { exact: true })).toBeVisible()
  await expect(page.locator('.echarts-for-react')).toHaveCount(4)
  await expect.poll(() => requested.some(url => url.searchParams.get('year') === '2025')).toBe(true)
  await expect(page.getByRole('main').locator('button[aria-pressed="true"]')).toContainText('46,800')
  expect(errors).toEqual([])
})
