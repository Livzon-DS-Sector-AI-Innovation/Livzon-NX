import { selectAppearance } from '../appearance'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

for (const mode of ['light', 'dark'] as const) {
  test(`production history keeps horizontal scrolling inside the table in ${mode} mode`, async ({ context, page, baseURL }) => {
    await page.setViewportSize({ width: 1920, height: 1080 })
    await page.emulateMedia({ colorScheme: mode })
    await context.addCookies([{ name: 'auth_token', value: `production-overlays-${randomUUID()}`, url: baseURL! }])
    await page.goto('/production/anomalies')
    await selectAppearance(page, mode === 'light' ? '浅色' : '深色')
    await expect(page.locator('html')).toHaveAttribute('data-theme', mode)

    const chart = page.getByRole('region', { name: '产量趋势' })
    const batchTable = page.getByRole('tabpanel', { name: '按批次跟踪' }).locator('.ant-table-content')
    const main = page.locator('main').last()
    const collapse = page.getByRole('button', { name: '收起侧边栏', exact: true })
    await expect(chart.locator('canvas').first()).toBeVisible()
    await expect(batchTable.getByRole('button', { name: 'FA-LOCAL-TEST' })).toBeVisible()

    const expandedWidth = await main.evaluate(el => el.clientWidth)
    const initialChartWidth = await chart.evaluate(el => el.clientWidth)
    const pageOverflow = () => main.evaluate(el => el.scrollWidth - el.clientWidth)
    const chartWidthError = () => chart.evaluate(el => {
      const canvas = el.querySelector('canvas')
      const style = getComputedStyle(el)
      const width = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
      return Math.abs((canvas?.clientWidth ?? 0) - width)
    })
    await collapse.click()
    await expect.poll(() => chart.evaluate(el => el.clientWidth)).toBeGreaterThan(initialChartWidth + 100)
    await page.getByRole('button', { name: '展开侧边栏', exact: true }).click()
    await expect.poll(() => main.evaluate(el => el.clientWidth)).toBe(expandedWidth)
    await expect.poll(pageOverflow).toBeLessThanOrEqual(1)

    await page.setViewportSize({ width: 900, height: 900 })
    await expect(collapse).toBeVisible()
    await expect.poll(pageOverflow).toBeLessThanOrEqual(1)
    await expect.poll(chartWidthError).toBeLessThanOrEqual(1)
    await expect.poll(() => batchTable.evaluate(el => el.scrollWidth - el.clientWidth)).toBeGreaterThan(0)
    await batchTable.evaluate(el => { el.scrollLeft = el.scrollWidth })
    expect(await batchTable.evaluate(el => el.scrollLeft)).toBeGreaterThan(0)
    expect(await main.evaluate(el => el.scrollLeft)).toBe(0)
    await page.setViewportSize({ width: 1920, height: 1080 })
    await expect.poll(chartWidthError).toBeLessThanOrEqual(1)
    await expect.poll(pageOverflow).toBeLessThanOrEqual(1)
  })
}
