import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

test.beforeEach(async ({ context, page, baseURL }) => {
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: baseURL! }])
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
})

async function choosePlannedReport(page: Page, dataset: string) {
  const plan = page.getByRole('region', { name: '飞书填报计划' })
  await plan.getByRole('button', { name: '发送填报卡片', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '发送填报卡片' })
  await expect(dialog.getByRole('radio', { name: '按填报计划' })).toBeChecked()
  await expect(dialog.getByRole('button', { name: '确认发送' })).toBeDisabled()
  await dialog.getByRole('combobox', { name: '填报报表' }).click()
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').getByText(dataset, { exact: true }).click()
  return dialog
}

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
        { dataset: '饮用水码', send_time: '08:30', previous_day: false },
      ],
    } },
  }))
  await page.route('**/api/v1/energy/bot-config', route => route.fulfill({
    json: { code: 200, data: { definition: { app_id: 'cli_test', base_url: 'https://energy.test', enabled: true }, secret_configured: true, version: 1 } },
  }))
  await page.goto('/energy/settings', { waitUntil: 'domcontentloaded' })
  const plan = page.getByRole('region', { name: '飞书填报计划' })
  await expect(plan.locator('tr[data-row-key]')).toHaveCount(6, { timeout: 20_000 })
  for (const appearance of ['light', 'dark']) {
    await page.getByTitle(appearance === 'light' ? '浅色' : '深色', { exact: true }).click()
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    await expect(plan.getByRole('row').filter({ hasText: '电量填报员' })).toContainText('发送前一天')
    await expect(plan.getByRole('row').filter({ hasText: '蒸汽填报员' })).toContainText('每日 09:15')
    await expect(plan.getByRole('row').filter({ hasText: '饮用水码' })).toContainText('每日 08:30')
    await expect(plan.getByText('设置收件人后才会定时发送')).toBeVisible()
    await expect(plan.getByRole('button', { name: '保存填报计划' })).toBeDisabled()
    const modal = await choosePlannedReport(page, '电量')
    await expect(modal).toContainText('电量填报员')
    await expect.poll(() => modal.evaluate(dialog => {
      const { top, height } = dialog.getBoundingClientRect()
      return Math.abs(top + height / 2 - window.innerHeight / 2)
    })).toBeLessThan(4)
    await expect(modal.getByLabel('填报日期')).toHaveValue(/\d{4}/)
    await modal.getByRole('button', { name: /取\s*消/ }).click()
    await expect(modal).toBeHidden()
  }
  const readingRequest = page.waitForRequest(request => {
    const url = new URL(request.url())
    return url.pathname.endsWith('/input-readings') && url.searchParams.get('reading_date') === '2026-07-02' && url.searchParams.get('dataset') === '电量'
  })
  await page.goto('/energy/reports?year=2026&month=7&dataset=电量&reading_date=2026-07-02', { waitUntil: 'domcontentloaded' })
  await readingRequest
  await expect(page.getByRole('dialog', { name: '按日填报 · 电量' })).toBeVisible()
  await expect(page.getByRole('spinbutton', { name: '101车间电量本次填写' })).toBeVisible()
  await expect(page).toHaveURL(/\/energy\/reports\?/)
})

test('sends a card to the newly selected recipient without saving the schedule', async ({ page }) => {
  test.setTimeout(90_000)
  const recipient = randomUUID()
  await page.route('**/api/v1/energy/entry-card-settings', async route => {
    expect(route.request().method()).toBe('GET')
    await route.fulfill({
      json: { code: 200, data: {
        version: 1, schedules: [],
        people: [{ id: recipient, name: '临时填报员', department: '动力车间' }],
      } },
    })
  })
  await page.route('**/api/v1/energy/bot-config', route => route.fulfill({
    json: { code: 200, data: { definition: { app_id: 'cli_test', enabled: true }, secret_configured: true, version: 1 } },
  }))
  await page.goto('/energy/settings', { waitUntil: 'domcontentloaded' })
  const plan = page.getByRole('region', { name: '飞书填报计划' })
  await plan.getByRole('button', { name: '配置饮用水码填报计划' }).click()
  const drawer = page.getByRole('dialog', { name: '配置饮用水码填报计划' })
  await expect(drawer.getByRole('radio', { name: '整表分配' })).toBeChecked()
  await expect(drawer.getByRole('radio', { name: /按字段分配/ })).toBeDisabled()
  await drawer.getByRole('combobox', { name: '整表收件人' }).click()
  await page.getByText('临时填报员 · 动力车间', { exact: true }).click()
  await drawer.getByRole('button', { name: '应用配置' }).click()
  await expect(plan.getByRole('button', { name: '保存填报计划' })).toBeEnabled()
  const dialog = await choosePlannedReport(page, '饮用水码')
  await expect(dialog).toContainText('临时填报员')
  await dialog.getByRole('button', { name: '确认发送' }).click()
  await expect(page.getByText('填报卡片已加入发送队列')).toBeVisible()
  await expect(plan.getByRole('button', { name: '保存填报计划' })).toBeEnabled()
  const response = await page.request.get('/api/v1/energy/e2e-state')
  expect(response.ok()).toBe(true)
  expect((await response.json()).data.lastEntryCardSend).toEqual({
    dataset: '饮用水码', recipient_id: recipient, reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
  })
})

test('assigns disjoint fields and sends each person their configured portion', async ({ page }) => {
  test.setTimeout(90_000)
  const [east, west, eastMeter, westMeter, remaining] = Array.from({ length: 5 }, () => randomUUID())
  await page.route('**/api/v1/energy/entry-card-settings', route => route.fulfill({
    json: { code: 200, data: {
      version: 1,
      people: [{ id: east, name: '东区班组', department: '' }, { id: west, name: '西区班组', department: '' }],
      schedules: [{ dataset: '电量', recipient_id: east, send_time: '07:40', previous_day: true }],
      field_options: { 电量: [
        { point_id: eastMeter, name: '东区用电量', unit: 'kWh' },
        { point_id: westMeter, name: '西区用电量', unit: 'kWh' },
        { point_id: remaining, name: '动力站用电量', unit: 'kWh' },
      ] },
    } },
  }))
  await page.route('**/api/v1/energy/bot-config', route => route.fulfill({
    json: { code: 200, data: { definition: { app_id: 'cli_test', enabled: true }, secret_configured: true, version: 1 } },
  }))
  await page.goto('/energy/settings', { waitUntil: 'domcontentloaded' })
  const plan = page.getByRole('region', { name: '飞书填报计划' })
  await page.getByTitle('浅色', { exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await plan.getByRole('button', { name: '配置电量填报计划' }).click()
  const drawer = page.getByRole('dialog', { name: '配置电量填报计划' })
  await drawer.getByRole('radio', { name: '按字段分配' }).check()
  await drawer.getByRole('button', { name: '应用配置' }).click()
  await expect(drawer.getByText('请选择负责字段，并移除已不可用的字段', { exact: true })).toBeVisible()
  const options = page.locator('.ant-select-dropdown:visible .ant-select-item-option')
  await drawer.getByRole('combobox', { name: '第 1 组负责字段' }).click()
  await options.filter({ hasText: '东区用电量' }).click()
  await drawer.getByRole('combobox', { name: '第 1 组负责字段' }).press('Escape')
  await drawer.getByRole('button', { name: '添加收件人' }).click()
  await drawer.getByRole('combobox', { name: '第 2 组飞书收件人' }).click()
  await options.filter({ hasText: '西区班组' }).click()
  await drawer.getByRole('combobox', { name: '第 2 组负责字段' }).click()
  await expect(options.filter({ hasText: '东区用电量' })).toHaveAttribute('aria-disabled', 'true')
  await options.filter({ hasText: '西区用电量' }).click()
  await drawer.getByRole('combobox', { name: '第 2 组负责字段' }).press('Escape')
  await expect(drawer).toContainText('已分配 2/3 个字段')
  await drawer.getByRole('button', { name: '应用配置' }).click()
  await expect(plan).toContainText('2 位收件人 · 2/3 个字段')
  await expect(plan.getByRole('button', { name: '保存填报计划' })).toBeEnabled()

  await page.getByTitle('深色', { exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.setViewportSize({ width: 390, height: 844 })
  const mobileElectricityRow = plan.locator('tr[data-row-key="电量"]')
  await expect(mobileElectricityRow).toContainText('每日 07:40')
  await expect(mobileElectricityRow).toContainText('发送前一天')
  await expect(plan.getByRole('columnheader', { name: '收件与定时' })).toBeVisible()
  expect(await plan.locator('.ant-table-container').evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
  await plan.getByRole('button', { name: '配置电量填报计划' }).click()
  await expect(drawer).toContainText('已分配 2/3 个字段')
  await drawer.getByRole('button', { name: /取\s*消/ }).click()
  const confirm = await choosePlannedReport(page, '电量')
  await expect(confirm).toContainText('东区班组 · 1 个分配字段')
  await expect(confirm).toContainText('西区班组 · 1 个分配字段')
  await confirm.getByRole('button', { name: '确认发送' }).click()
  await expect(page.getByText('已为 2 位收件人加入发送队列')).toBeVisible()
  const response = await page.request.get('/api/v1/energy/e2e-state')
  expect((await response.json()).data.lastEntryCardSend).toEqual({
    dataset: '电量', reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
    assignments: [{ recipient_id: east, point_ids: [eastMeter] }, { recipient_id: west, point_ids: [westMeter] }],
  })
})

test('retries a failed original card update from the filling page', async ({ context, page, baseURL }) => {
  test.setTimeout(150_000)
  await context.addCookies([{ name: 'auth_token', value: `energy-card-receipt-${randomUUID()}`, url: baseURL! }])
  const report = '/energy/reports?year=2026&month=7&dataset=电量&reading_date=2026-07-02'
  const retry = page.getByRole('button', { name: '重试更新卡片' })
  await page.addInitScript(() => localStorage.setItem('dazah-appearance', 'system'))
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance })
    await page.goto(report, { waitUntil: 'domcontentloaded' })
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    await expect(retry).toBeEnabled()
  }
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(retry).toBeVisible()
  await retry.click()
  await expect(page.getByText('卡片待更新')).toBeVisible()
  await expect(retry).toHaveCount(0)
})
