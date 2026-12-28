import { selectAppearance } from '../appearance'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
  page.on('dialog', dialog => dialog.accept())
})
test('native energy settings and mobile forms render in both appearance modes', async ({ context, page }) => {
  test.setTimeout(90_000)
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: 'http://127.0.0.1:3200' }])
  for (const appearance of ['light', 'dark']) {
    await page.setViewportSize({ width: 1280, height: 900 })
    const optionsReady = page.waitForResponse(response => response.url().includes('/api/v1/energy/ledger-options') && response.status() === 200)
    await page.goto('/energy/settings', { waitUntil: 'domcontentloaded' })
    await optionsReady
    await selectAppearance(page, appearance === 'light' ? '浅色' : '深色')
    await expect(page.getByRole('tab', { name: '飞书填报计划' })).toHaveAttribute('aria-selected', 'true')
    await page.getByRole('tab', { name: '飞书配置' }).click()
    const bot = page.getByRole('region', { name: '飞书机器人', exact: true })
    const appId = bot.getByLabel('能源应用 App ID')
    const secret = bot.getByLabel('应用密钥')
    const address = bot.getByLabel('平台 HTTPS 访问地址（选填）', { exact: true })
    const enabled = bot.getByRole('switch')
    await expect(appId).toBeVisible()
    await expect(secret).toBeVisible()
    await expect(page.getByRole('tab', { name: '飞书配置' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByRole('tab', { name: '消息记录' })).toBeVisible()
    await expect(page.getByRole('region', { name: '消息记录' })).toHaveCount(0)
    await expect(page.getByText('了解访问规则', { exact: true })).toHaveCount(0)
    await expect(bot.getByRole('button', { name: '重新载入', exact: true })).toHaveCount(0)
    const save = bot.getByRole('button', { name: '保存机器人配置', exact: true })
    await expect(save).toBeDisabled()
    await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
    const [appBox, secretBox, addressBox, switchBox, saveBox] = await Promise.all(
      [appId, secret, address, enabled, save].map(control => control.boundingBox()),
    )
    if (!appBox || !secretBox || !addressBox || !switchBox || !saveBox) {
      throw new Error('飞书机器人配置控件未完整显示')
    }
    expect(secretBox.x).toBeGreaterThan(appBox.x + appBox.width)
    expect(addressBox.x).toBeGreaterThan(secretBox.x + secretBox.width)
    expect(switchBox.x).toBeGreaterThan(addressBox.x + addressBox.width)
    const inputCenter = appBox.y + appBox.height / 2
    for (const field of [secretBox, addressBox, switchBox, saveBox]) {
      expect(Math.abs(field.y + field.height / 2 - inputCenter)).toBeLessThanOrEqual(1)
    }
    expect(saveBox.x).toBeGreaterThan(switchBox.x + switchBox.width)

    await page.setViewportSize({ width: 740, height: 900 })
    expect((await address.boundingBox())?.y ?? 0).toBeGreaterThan((await secret.boundingBox())?.y ?? 0)
    expect((await enabled.boundingBox())?.x ?? 0).toBeGreaterThan((await address.boundingBox())?.x ?? 0)

    await page.setViewportSize({ width: 390, height: 844 })
    await expect(bot).toBeVisible()
    expect((await appId.boundingBox())?.y ?? 0).toBeLessThan((await secret.boundingBox())?.y ?? 0)
    expect((await save.boundingBox())?.y ?? 0).toBeGreaterThan((await enabled.boundingBox())?.y ?? 0)
    await expect(save).toBeVisible()
    const pageFits = await page.locator('main').last().evaluate(main => main.scrollWidth <= main.clientWidth + 1)
    expect(pageFits).toBe(true)
    await address.fill('http://example.test')
    await save.click()
    await expect(bot.getByText('请输入不含账号、查询参数或片段的 HTTPS 地址')).toBeVisible()
    await address.clear()
    await expect(save).toBeDisabled()
    await page.getByRole('tab', { name: '飞书填报计划' }).click()
    const plan = page.getByRole('region', { name: '飞书填报计划' })
    await expect(plan.getByText('设置所选日期')).toBeVisible()
    expect(await plan.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true)
    await plan.getByText('日常计划', { exact: true }).click()
    await expect(plan.getByRole('button', { name: '配置电量填报计划' })).toBeVisible()
    await expect(plan.getByRole('button', { name: '保存填报计划', exact: true })).toHaveCount(0)
    await expect(plan.getByRole('button', { name: '重新载入已保存计划', exact: true })).toHaveCount(0)
  }
  await page.goto('/energy/reports?year=2026&month=7&dataset=饮用水码', { waitUntil: 'domcontentloaded' })
  const cell = page.locator('[data-grid-row="0"][data-grid-column="1"]')
  await expect(cell).toHaveAttribute('aria-readonly', 'false')
  await cell.dblclick()
  const mobileInput = page.getByRole('spinbutton', { name: '单元格数值' })
  await expect(mobileInput).toBeVisible()
  await expect(mobileInput).toBeEnabled()
  await mobileInput.fill('112.5')
  await mobileInput.press('Enter')
  await page.getByRole('button', { name: '撤销', exact: true }).click()
  await expect(mobileInput).toHaveCount(0)
})

test('notification history combines filters and refreshes the visible mobile tab', async ({ context, page }) => {
  test.setTimeout(180_000)
  await context.addCookies([{ name: 'auth_token', value: `energy-${randomUUID()}`, url: 'http://127.0.0.1:3200' }])
  const requests: URLSearchParams[] = []
  let saved = false
  await page.route(/\/api\/v1\/energy\/notification-runs\?/, route => {
    const filters = new URL(route.request().url()).searchParams
    requests.push(filters)
    const rows = filters.get('message_type') === 'entry_card' && filters.get('recipient') === '李工'
      ? [{ id: 'card', dataset: '饮用水码', recipient_name: '李工', reading_date: '2026-07-02', is_entry_card: true,
        status: saved ? 'completed' : 'received', attempts: 1, error: null, message_id: 'om_fixture', next_attempt_at: null }]
      : []
    return route.fulfill({ json: { code: 200, data: rows } })
  })
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto('/energy/settings', { waitUntil: 'domcontentloaded' })
  const historyTab = page.getByRole('tab', { name: '消息记录' })
  await expect(historyTab).toBeVisible({ timeout: 30_000 })
  expect(requests).toHaveLength(0)
  for (const appearance of ['浅色', '深色']) {
    await page.setViewportSize({ width: 1280, height: 900 })
    await selectAppearance(page, appearance)
    await page.setViewportSize({ width: 390, height: 844 })
    await historyTab.click()
    const history = page.getByRole('region', { name: '消息记录' })
    await expect(history.getByLabel('收件人')).toBeVisible()
    await expect(history.getByLabel('保存状态')).toBeVisible()
    expect(await page.locator('main').last().evaluate(main => main.scrollWidth <= main.clientWidth + 1)).toBe(true)
    await page.getByRole('tab', { name: '飞书配置' }).click()
    await expect(history).toBeHidden()
  }
  await historyTab.click()
  const history = page.getByRole('region', { name: '消息记录' })
  await history.getByRole('combobox', { name: '消息类型' }).click()
  await page.getByText('填报卡片', { exact: true }).last().click()
  await history.getByLabel('收件人').fill('李工')
  await expect(history.getByText('已收件，待写入')).toBeVisible()
  saved = true
  await expect(history.getByText('填报已保存')).toBeVisible()
  expect(requests.some(params => params.get('page') === '1' && params.get('message_type') === 'entry_card' && params.get('recipient') === '李工')).toBe(true)
  await history.getByRole('button', { name: '清空筛选' }).click()
  await expect(history.getByText('暂无消息记录')).toBeVisible()
})
