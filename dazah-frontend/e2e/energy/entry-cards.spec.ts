import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test.beforeEach(async ({ context, page }) => {
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: 'http://127.0.0.1:3200' }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
})

test('shows separate fill-in cards and follows the date-specific fallback in both appearances', async ({ page }) => {
  test.setTimeout(180_000)
  await page.route('**/api/v1/energy/entry-card-settings', route => route.fulfill({
    json: { code: 200, data: {
      version: 1,
      people: [
        { id: 'electric', name: '电量填报员', department: '动力车间' },
        { id: 'steam', name: '蒸汽填报员', department: '锅炉房' },
      ],
      schedules: [
        { dataset: '电量', recipient_id: 'electric', send_time: '07:40', previous_day: true },
        { dataset: '蒸汽码', recipient_id: 'steam', send_time: '09:15', previous_day: false },
      ],
    } },
  }))
  await page.route('**/api/v1/energy/bot-config', route => route.fulfill({
    json: { code: 200, data: { definition: { app_id: 'cli_test', base_url: 'https://energy.test', enabled: true }, secret_configured: true, version: 1 } },
  }))
  await page.goto('/energy/settings', { waitUntil: 'domcontentloaded' })
  const plan = page.getByRole('region', { name: '飞书填报计划' })
  await expect(plan.locator('tr[data-row-key]')).toHaveCount(6)
  for (const appearance of ['light', 'dark']) {
    await page.getByTitle(appearance === 'light' ? '浅色' : '深色', { exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    await expect(plan.getByRole('row').filter({ hasText: '电量填报员' })).toContainText('发送前一天')
    await expect(plan.getByLabel('蒸汽码每日发送时间')).toHaveValue('09:15')
    await plan.getByRole('button', { name: '发送电量填报卡片' }).click()
    const modal = page.getByRole('dialog', { name: '发送电量填报卡片' })
    await expect(modal).toContainText('电量填报员')
    await expect(modal.getByLabel('填报日期')).toHaveValue(/\d{4}/)
    await modal.getByRole('button', { name: /取\s*消/ }).click()
    await expect(modal).toBeHidden()
  }
  const readingRequest = page.waitForRequest(request => {
    const url = new URL(request.url())
    return url.pathname.endsWith('/input-readings') && url.searchParams.get('reading_date') === '2026-07-02' && url.searchParams.get('dataset') === '电量'
  })
  await page.goto('/energy/entry?source=feishu-entry-card&dataset=电量&date=2026-07-02', { waitUntil: 'domcontentloaded' })
  await readingRequest
  await expect(page.getByRole('heading', { name: '原始数据填写' })).toBeVisible()
  await expect(page.getByRole('spinbutton', { name: '101车间电量本次填写' })).toBeVisible()
  await expect(page).toHaveURL(/\/energy\/entry\?/)
})
