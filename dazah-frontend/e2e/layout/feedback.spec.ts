import { selectAppearance } from '../appearance'
import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

async function expectToolbarPosition(page: Page, admin: boolean) {
  const assistant = page.getByRole('button', { name: '智能助手', exact: true })
  const settings = page.getByRole('button', { name: '系统设置', exact: true })
  await expect(assistant).toBeVisible()
  await expect(settings).toBeVisible()
  const sidebar = page.locator('aside').filter({ has: page.getByRole('button', { name: '收起侧边栏' }) })
  await expect.poll(async () => {
    const side = await sidebar.boundingBox()
    const icon = await settings.boundingBox()
    if (!side || !icon) return Infinity
    return Math.abs(side.x + side.width - icon.x - icon.width / 2 - 28)
  }).toBeLessThanOrEqual(1)
  const gear = (await settings.boundingBox())!
  const entry = (await assistant.boundingBox())!
  expect(entry.x + entry.width).toBeLessThanOrEqual(gear.x)
  await settings.press('Enter')
  const panel = page.getByRole('dialog', { name: '系统设置' })
  await expect(panel.getByText('外观模式')).toBeVisible()
  await expect(panel.getByRole('button', { name: '系统管理' })).toHaveCount(admin ? 1 : 0)
  await panel.getByRole('button', { name: '关闭' }).click()
}

async function openFeedback(page: Page) {
  await expect(page.getByRole('button', { name: '问题反馈', exact: true })).toHaveCount(0)
  if (await page.evaluate(() => matchMedia('(max-width: 700px)').matches)) {
    await page.getByRole('button', { name: /菜单$/ }).filter({ hasText: '菜单' }).first().click()
  }
  const toggle = page.getByRole('button', { name: '账户操作' })
  const arrow = toggle.locator('svg[data-symbol="right"]')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(arrow).toHaveCSS('rotate', '0deg')
  const timing = await arrow.evaluate(icon => {
    const turn = getComputedStyle(icon)
    const slide = getComputedStyle(icon.parentElement!)
    return {
      delay: turn.transitionDelay,
      rotation: turn.transitionDuration,
      movement: slide.transitionDuration.split(',')[0],
    }
  })
  expect(timing.delay).toBe('0s')
  expect(timing.rotation).toBe(timing.movement)
  await toggle.click()
  await expect(page.getByRole('button', { name: '返回登录页' })).toBeVisible()
  await expect(page.getByRole('button', { name: '退出登录' })).toBeVisible()
  await expect(arrow).toHaveCSS('rotate', '180deg')
  await arrow.click()
  await expect(page.getByRole('button', { name: '返回登录页' })).toBeHidden()
  await expect(arrow).toHaveCSS('rotate', '0deg')
  await page.getByRole('button', { name: '系统设置', exact: true }).click()
  const settings = page.getByRole('dialog', { name: '系统设置' }).filter({ hasText: '外观模式' })
  await settings.getByRole('button', { name: '反馈', exact: true }).click()
}

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aK1cAAAAASUVORK5CYII=', 'base64')

test('ordinary administrators use personal feedback tabs and never read the system inbox', async ({ context, page }) => {
  await context.addCookies([{ name: 'auth_token', value: 'ordinary-admin-feedback', url: 'http://127.0.0.1:3200' }])
  const adminReads: string[] = []
  page.on('request', (request) => { if (request.url().includes('/identity/admin/feedback')) adminReads.push(request.url()) })
  await page.goto('/production')
  await expectToolbarPosition(page, false)
  await openFeedback(page)
  const dialog = page.getByRole('dialog', { name: '问题反馈', exact: true })
  await expect(dialog.getByRole('tab')).toHaveCount(2)
  await expect(dialog.getByRole('tab', { name: '提交反馈', exact: true })).toBeVisible()
  await dialog.getByRole('tab', { name: '我的反馈', exact: true }).click()
  await expect(dialog.getByText('暂无反馈')).toBeVisible()
  await expect(dialog.getByRole('tab', { name: '收件箱', exact: true })).toHaveCount(0)
  expect(adminReads).toEqual([])
})

test('feedback requires description time and screenshot, retains failed input and reaches admin inbox', async ({ context, page, browser }) => {
  const problemDescription = `在生产页面保存时出现错误，无法完成保存。（${randomUUID()}）`
  await context.addCookies([{ name: 'auth_token', value: 'procurement-only', url: 'http://127.0.0.1:3200' }])
  await page.goto('/purchasing/supplier')
  await openFeedback(page)
  const dialog = page.getByRole('dialog', { name: '问题反馈', exact: true })
  await expect(dialog.getByText('请填写问题描述、发生时间，并上传问题截图。')).toBeVisible()
  await dialog.getByRole('button', { name: '提交反馈', exact: true }).click()
  await expect(dialog.getByText('请选择问题发生时间')).toBeVisible()
  const description = dialog.getByPlaceholder('在哪个页面进行了什么操作？预期是什么，实际发生了什么？')
  await description.fill('失败测试：在生产页面保存时出现错误，无法完成保存。')
  await dialog.getByPlaceholder('请选择问题发生时间').fill('2026-10-01 09:30')
  await dialog.getByPlaceholder('请选择问题发生时间').press('Enter')
  await dialog.locator('input[type=file]').setInputFiles({ name: 'problem.png', mimeType: 'image/png', buffer: png })
  // Keep the outgoing spinner attached so retry is tested before its animation ends.
  const spinnerLeaving = '.ant-modal button[type="submit"] .ant-btn-loading-icon-motion-leave'
  const slowSpinner = await page.addStyleTag({ content: `${spinnerLeaving} {
    transition: none !important;
    width: 1em !important;
    opacity: 1 !important;
    transform: none !important;
  }` })
  const submit = dialog.getByRole('button', { name: '提交反馈', exact: true })
  await submit.click()
  await expect(dialog.getByText('模拟反馈服务暂不可用，请重试')).toBeVisible()
  await expect(description).toHaveValue(/失败测试/)
  await expect(page.locator(spinnerLeaving)).toBeAttached()
  await expect(submit).toBeEnabled()
  await description.fill(problemDescription)
  await submit.click()
  await slowSpinner.evaluate((style) => style.remove())
  await expect(dialog.getByRole('tab', { name: '我的反馈' })).toHaveAttribute('aria-selected', 'true')
  await expect(dialog.getByRole('tab', { name: '收件箱', exact: true })).toHaveCount(0)
  const adminContext = await browser.newContext()
  await adminContext.addCookies([{ name: 'auth_token', value: 'admin-no-page-grants', url: 'http://127.0.0.1:3200' }])
  const adminPage = await adminContext.newPage()
  const adminPersonalReads: string[] = []
  adminPage.on('request', (request) => { if (request.url().includes('/identity/me/feedback')) adminPersonalReads.push(request.url()) })
  await adminPage.goto('/production')
  await expectToolbarPosition(adminPage, true)
  await openFeedback(adminPage)
  const adminDialog = adminPage.getByRole('dialog', { name: '问题反馈', exact: true })
  await expect(adminDialog.getByRole('tab')).toHaveCount(1)
  await expect(adminDialog.getByRole('tab', { name: '收件箱', exact: true })).toHaveAttribute('aria-selected', 'true')
  await expect(adminDialog.getByRole('tab', { name: '提交反馈' })).toHaveCount(0)
  await expect(adminDialog.getByRole('tab', { name: '我的反馈' })).toHaveCount(0)
  await adminDialog.getByRole('button').filter({ hasText: problemDescription }).click()
  const detail = adminPage.getByRole('dialog', { name: '反馈详情' })
  await expect(detail.getByRole('img', { name: '问题截图 1' })).toBeVisible()
  await detail.getByLabel('管理员回复／处理结果').fill('已修复保存异常，请重新尝试。')
  await detail.getByLabel('处理状态').click()
  await adminPage.locator('.ant-select-dropdown').getByText('已解决', { exact: true }).click()
  await detail.getByRole('button', { name: '保存处理结果' }).click()
  await expect(detail.getByText('提交者：CI 测试提交者 · 已解决')).toBeVisible()
  await detail.getByRole('button', { name: /^(关闭|Close)$/ }).click()
  expect(adminPersonalReads).toEqual([])
  await adminContext.close()
  await dialog.getByRole('tabpanel', { name: '我的反馈', exact: true }).getByRole('button', { name: /刷新$/ }).click()
  await expect(dialog.getByRole('tabpanel', { name: '我的反馈', exact: true }).getByRole('button').filter({ hasText: problemDescription }).getByText('管理员回复：已修复保存异常，请重新尝试。')).toBeVisible()
})

test('toolbar and feedback form remain usable on a narrow screen', async ({ context, page }) => {
  await context.addCookies([{ name: 'auth_token', value: 'procurement-only', url: 'http://127.0.0.1:3200' }])
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/purchasing/supplier')
  const menu = page.getByRole('button', { name: /菜单$/ }).filter({ hasText: '菜单' }).first()
  await expect(menu).toHaveCSS('height', '32px')
  await expect(menu).toHaveCSS('width', '55px')
  await expect(menu).toHaveCSS('background-image', /linear-gradient/)
  await expect(menu).toHaveCSS('box-shadow', /inset/)
  await page.setViewportSize({ width: 375, height: 844 })
  await expect(menu).toHaveCSS('width', '51px')
  await page.setViewportSize({ width: 390, height: 844 })
  await openFeedback(page)
  const dialog = page.getByRole('dialog', { name: '问题反馈', exact: true })
  await expect(dialog.getByRole('button', { name: '提交反馈', exact: true })).toBeVisible()
  const bounds = await dialog.boundingBox()
  expect(Math.round(bounds?.width || 0)).toBeLessThanOrEqual(390)
})

for (const mode of ['light', 'dark'] as const) {
  test(`feedback interactions in ${mode} appearance`, async ({ context, page }, testInfo) => {
    await context.addCookies([{ name: 'auth_token', value: 'procurement-only', url: 'http://127.0.0.1:3200' }])
    await page.addInitScript((appearance) => localStorage.setItem('dazah-appearance', appearance), mode)
    await page.goto('/purchasing/supplier')
    await expect(page.locator('html')).toHaveAttribute('data-theme', mode)
    const other = mode === 'light' ? 'dark' : 'light'
    await selectAppearance(page, other === 'dark' ? '深色' : '浅色')
    await expect(page.locator('html')).toHaveAttribute('data-theme', other)
    await openFeedback(page)
    const feedback = page.getByRole('dialog', { name: '问题反馈', exact: true })
    await expect(feedback.getByRole('button', { name: '提交反馈', exact: true })).toBeVisible()
    await expect(feedback.getByRole('tab', { name: '收件箱', exact: true })).toHaveCount(0)
    const panel = feedback.locator('.ant-modal-container')
    await expect(panel).toHaveCSS('backdrop-filter', /blur/)
    await expect.poll(() => panel.evaluate(element => {
      const box = element.getBoundingClientRect()
      return Math.max(Math.abs(box.left + box.right - innerWidth), Math.abs(box.top + box.bottom - innerHeight))
    })).toBeLessThanOrEqual(1)
    await page.screenshot({ path: testInfo.outputPath(`feedback-${other}.png`), animations: 'disabled' })
  })
}
