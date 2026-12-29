import { selectAppearance } from '../appearance'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import type { WorkbookDataset, WorkbookReport } from '@/lib/api/energy-ledger'

const fixture = path.join(tmpdir(), 'dazah-energy-db-e2e')

test('imports saved workbook numbers and displays them in the report browser', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'energy-postgres', 'Requires the explicit dedicated database configuration')
  const serverErrors: string[] = []
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  page.on('response', response => {
    if (response.url().includes('/api/v1/energy/') && response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`)
  })
  await page.goto('/energy/reports?year=2026&month=7', { waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: /导入 Excel/ }).click()
  const drawer = page.getByRole('dialog', { name: '导入能源 Excel', exact: true })
  await expect(drawer.getByText('先预览 Excel 数值，再确认导入')).toHaveCount(0)
  await expect(drawer.getByLabel(/有效开始日期|有效结束日期/)).toHaveCount(0)
  await drawer.locator('input[type=file]').setInputFiles(path.join(fixture, 'download.xlsx'))
  await expect(drawer.getByLabel('导入年份')).toHaveValue('2026')
  await drawer.getByRole('button', { name: '预览文件', exact: true }).click()
  await expect(drawer.getByText(/^待确认 · \d+ 个数值$/)).toBeVisible()
  await expect(drawer.getByText('报表月份 2026-07')).toBeVisible()
  await expect(drawer.getByLabel('导入原因')).toHaveCount(0)
  await drawer.getByRole('button', { name: '确认导入', exact: true }).click()
  await page.getByRole('dialog', { name: '确认导入 Excel 数值' }).getByRole('button', { name: /确\s*定/ }).click()
  await expect(drawer.getByText(/^已导入 · 新增 \d+ 项$/)).toBeVisible()

  const headers = { 'X-Dazah-Page-Key': 'energy:reports' }
  const query = 'year=2026&month=7'
  const directory = await page.request.get(`/api/v1/energy/reporting/datasets?${query}`, { headers })
  expect(directory.ok()).toBeTruthy()
  const datasets: WorkbookDataset[] = (await directory.json()).data
  const expected: Record<string, Record<string, string>> = JSON.parse(readFileSync(path.join(fixture, 'expected.json'), 'utf8'))
  expect(datasets.map(item => item.name).sort()).toEqual(Object.keys(expected).sort())
  let matched = 0
  for (const { name } of datasets) {
    const response = await page.request.get(`/api/v1/energy/reporting/workbook?${query}&dataset=${encodeURIComponent(name)}`, { headers })
    expect(response.ok()).toBeTruthy()
    const report: WorkbookReport = (await response.json()).data
    expect(report.numbers_only).toBe(true)
    expect(report.columns.every(column => column.unit === '')).toBe(true)
    for (const row of report.rows) {
      for (const [column, cell] of Object.entries(row.cells)) {
        const source = expected[name][`${row.date}:${column}`]
        if (source === undefined) {
          expect(cell.value, `${name} ${row.date} column ${column}`).toBeNull()
        } else {
          expect(cell.value).not.toBeNull()
          expect(Number(cell.value), `${name} ${row.date} column ${column}`).toBe(Number(source))
          matched++
        }
      }
    }
  }
  expect(matched).toBe(Object.values(expected).reduce((sum, cells) => sum + Object.keys(cells).length, 0))

  await page.goto(`/energy/reports?${query}&dataset=${encodeURIComponent(datasets[0].name)}`, { waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('navigation', { name: '报表工作表' }).getByRole('link')).toHaveCount(datasets.length)
  await expect(page.getByRole('gridcell', { name: '2026-07-01', exact: true })).toBeVisible()
  for (const [label, theme] of [['浅色', 'light'], ['深色', 'dark']]) {
    await selectAppearance(page, label)
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  }
  const exported = await page.request.get(`/api/v1/energy/reporting/workbook/export?${query}`, { headers })
  expect(exported.ok()).toBeTruthy()
  expect(exported.headers()['content-type']).toContain('spreadsheetml')
  expect(serverErrors).toEqual([])
})
