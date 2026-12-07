import { expect, test, type Locator, type Page } from '@playwright/test'

async function openAssistantFromToolbar(page: Page) {
  const moreTools = page.getByRole('button', { name: '更多工具', exact: true })
  if (await moreTools.isVisible()) {
    await moreTools.click()
    await page.getByRole('menuitem', { name: '智能助手', exact: true }).click()
  } else {
    await page.getByRole('button', { name: '智能助手', exact: true }).click()
  }
}

async function openAssistant(page: Page) {
  await page.goto('/settings')
  await expect(page.getByRole('row', { name: /CI 测试管理员/ })).toBeVisible({ timeout: 15_000 })
  await openAssistantFromToolbar(page)
  await expect(page.getByRole('region', { name: 'Livzon助手' })).toBeVisible()
}

async function sendMessage(page: Page, message: string) {
  await page.getByLabel('中枢助手输入框').fill(message)
  await page.getByRole('button', { name: '发送' }).click()
}

async function expectCenteredWelcome(panel: Locator) {
  const body = panel.locator('.agent-conversation-body')
  const welcome = body.locator('.agent-welcome')
  await expect(welcome.getByRole('heading')).toHaveText(/^(早上好|中午好|下午好|晚上好)，今天想处理什么？$/)
  await expect(welcome.locator('p[lang="en"]')).toHaveText(/What would you like to work on today\?$/)
  await expect(welcome).toBeInViewport()
  await expect.poll(() => welcome.evaluate((group) => {
    const groupBounds = group.getBoundingClientRect()
    const bodyBounds = group.parentElement?.getBoundingClientRect()
    if (!bodyBounds) throw new Error('缺少空白对话内容区')
    return Math.max(
      Math.abs(groupBounds.x + groupBounds.width / 2 - bodyBounds.x - bodyBounds.width / 2),
      Math.abs(groupBounds.y + groupBounds.height / 2 - bodyBounds.y - bodyBounds.height / 2),
    )
  })).toBeLessThanOrEqual(2)
}

async function expectSharingSpansComposer(sharing: Locator) {
  await expect.poll(() => sharing.evaluate((bar) => {
    const input = bar.closest('.agent-composer')?.querySelector('textarea')
    if (!input) throw new Error('缺少助手输入框')
    const barBounds = bar.getBoundingClientRect()
    const inputBounds = input.getBoundingClientRect()
    return Math.max(
      Math.abs(barBounds.left - inputBounds.left),
      Math.abs(inputBounds.right - barBounds.right),
    )
  })).toBeLessThanOrEqual(12)
}

async function expectHeaderAlignment(panel: Locator) {
  const header = panel.locator('.agent-assistant-header')
  await expect(header.getByText('Livzon助手', { exact: true })).toHaveCount(0)
  await expect.poll(() => header.evaluate((toolbar) => {
    const headerBounds = toolbar.getBoundingClientRect()
    const conversation = toolbar.querySelector('.agent-conversation-actions')?.getBoundingClientRect()
    const windowControls = toolbar.querySelector('.agent-window-actions')?.getBoundingClientRect()
    if (!conversation || !windowControls) throw new Error('缺少标题栏操作')
    return Math.max(conversation.left - headerBounds.left, headerBounds.right - windowControls.right)
  })).toBeLessThanOrEqual(16)
}

test.describe('Livzon 助手关键交互', () => {
  test.beforeEach(async ({ context }) => {
    await context.addCookies([{ name: 'auth_token', value: 'e2e-admin', url: 'http://127.0.0.1:3200' }])
  })

  test('空白对话显示居中的双语问候，输入法选字后可发送消息', async ({ page }) => {
    await openAssistant(page)
    const panel = page.getByRole('region', { name: 'Livzon助手' })
    await expectCenteredWelcome(panel)
    const composer = page.getByLabel('中枢助手输入框')
    const send = page.getByRole('button', { name: '发送', exact: true })
    await expect(send).toBeDisabled()

    await composer.fill('查询本周质量偏差报告记录')
    await composer.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
    await expect(composer).toHaveValue('查询本周质量偏差报告记录')
    await composer.press('Enter')
    await expect(page.getByText('查询本周质量偏差报告记录', { exact: true })).toBeVisible()
    await expect(panel.getByRole('heading', { name: /今天想处理什么？$/ })).toBeHidden()
  })

  for (const appearance of ['light', 'dark']) {
    test(`${appearance} 外观下助手只读共享当前报表和图表`, async ({ page, context, baseURL }) => {
      await context.addCookies([{ name: 'auth_token', value: 'energy-report-reader', url: baseURL! }])
      await page.setViewportSize({ width: 1280, height: 900 })
      await page.route('**/__dazah_maintenance_status', route => route.fulfill({ json: { phase: 'normal' } }))
      await page.route('**/api/v1/energy/reporting/datasets?*', route => route.fulfill({
        json: { data: [{ name: '饮用水码', kind: 'reading' }] },
      }))
      await page.route('**/api/v1/energy/reporting/workbook?*', route => route.fulfill({ json: { data: {
        year: 2026, month: 7, dataset: '饮用水码', available_count: 1, expected_count: 1,
        columns: [{ key: '2', label: '101车间水表', unit: 'm3', value_kind: 'reading', quantity_kind: 'volume' }],
        rows: [{ date: '2026-07-01', cells: { '2': { value: '100', status: 'complete', provenance: {} } } }],
      } } }))
      await page.goto('/energy/reports?year=2026&month=7&dataset=饮用水码', { waitUntil: 'domcontentloaded' })
      await page.getByText('趋势', { exact: true }).click({ timeout: 30_000 })
      await page.getByTitle(appearance === 'light' ? '浅色' : '深色', { exact: true }).click()
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      await expect(page.getByRole('region', { name: '101车间水表每日趋势' }).locator('canvas').first()).toBeVisible({ timeout: 15_000 })
      await openAssistantFromToolbar(page)
      await expect(page.getByRole('region', { name: 'Livzon助手' })).toBeVisible({ timeout: 30_000 })
      const sharing = page.locator('.agent-page-sharing')
      await expect(sharing).toContainText('正在共享 能源报表 只读')
      await expect(sharing.getByText('能源报表', { exact: true })).toBeVisible()
      await expectSharingSpansComposer(sharing)

      const submission = page.waitForRequest(request => Boolean(
        request.headers()['next-action'] && request.postData()?.includes('这张图表有哪些读数？'),
      ))
      await sendMessage(page, '这张图表有哪些读数？')
      const [input] = (await submission).postDataJSON()
      expect(input.context.page_context).toMatchObject({
        route_path: '/energy/reports', filters: { year: '2026', month: '7', dataset: '饮用水码' }, read_only: true,
        snapshot: {
          charts: expect.arrayContaining([
            expect.objectContaining({ title: expect.stringContaining('101车间水表'), data: expect.stringMatching(/07-01=100\b/) }),
          ]),
        },
      })
      expect(input.context.page_context.snapshot).not.toHaveProperty('actions')
      await expect(page.getByText('助手关键流程测试完成', { exact: true })).toBeVisible()
      await page.getByRole('button', { name: '停止共享当前页面' }).click()
      await expect(sharing).toBeHidden()
      const unsharedSubmission = page.waitForRequest(request => Boolean(
        request.headers()['next-action'] && request.postData()?.includes('发送普通问题'),
      ))
      await sendMessage(page, '发送普通问题')
      const [unsharedInput] = (await unsharedSubmission).postDataJSON()
      expect(unsharedInput.context).not.toHaveProperty('page_context')
      await page.getByRole('button', { name: '共享当前页面', exact: true }).click()
      await expect(sharing).toBeVisible()
      await page.setViewportSize({ width: 390, height: 840 })
      await expect(sharing).toBeInViewport()
      await expectSharingSpansComposer(sharing)
      await expect(sharing.getByRole('button', { name: '停止共享当前页面' })).toBeInViewport()
    })

    test(`${appearance} 外观下可放大、收起并在窄屏继续对话`, async ({ page }) => {
      await page.setViewportSize({ width: 1281, height: 901 })
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      const entry = page.getByRole('banner').getByRole('button', { name: '智能助手', exact: true })
      await expect(entry.locator('.agent-toolbar-mark')).toBeVisible()
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      await expectHeaderAlignment(panel)
      await expectCenteredWelcome(panel)
      const composer = panel.getByLabel('中枢助手输入框')
      await composer.fill('保留草稿')
      await panel.getByRole('button', { name: '放大窗口' }).click()
      await expect(panel.getByRole('button', { name: '还原窗口' })).toBeVisible()
      await expect(panel).toHaveCSS('transform', 'none')
      await expect(panel).toHaveCSS('width', '1040px')
      await expect(panel).toHaveCSS('height', '760px')
      await expect.poll(() => panel.evaluate(element => {
        const bounds = element.getBoundingClientRect()
        return Math.max(
          Math.abs(bounds.left + bounds.right - document.documentElement.clientWidth),
          Math.abs(bounds.top + bounds.bottom - document.documentElement.clientHeight),
        )
      })).toBeLessThanOrEqual(1)
      await expect(composer).toHaveValue('保留草稿')
      await panel.getByRole('button', { name: '还原窗口' }).click()
      await expect(panel).toHaveCSS('width', '480px')
      await panel.getByRole('button', { name: '收起助手' }).click()
      await expect(panel).toBeHidden()
      await page.setViewportSize({ width: 375, height: 667 })
      const moreTools = page.getByRole('button', { name: '更多工具', exact: true })
      await expect(moreTools).toBeInViewport({ ratio: 1 })
      await expect(page.getByRole('button', { name: '智能助手', exact: true })).toBeHidden()
      await moreTools.press('Enter')
      const mobileEntry = page.getByRole('menuitem', { name: '智能助手', exact: true })
      await expect(mobileEntry).toBeVisible()
      await expect(mobileEntry.locator('.agent-toolbar-mark')).toBeVisible()
      await mobileEntry.press('Enter')
      await expect(panel).toBeVisible()
      await expectHeaderAlignment(panel)
      await expect(panel.getByRole('button', { name: '历史会话' })).toBeInViewport({ ratio: 1 })
      await expect(panel.getByRole('button', { name: '新对话' })).toBeInViewport({ ratio: 1 })
      await expect(panel.getByRole('button', { name: '收起助手' })).toBeInViewport({ ratio: 1 })
      await expect(panel.getByRole('button', { name: '放大窗口' })).toBeHidden()
      await expectCenteredWelcome(panel)
      await expect(composer).toBeInViewport({ ratio: 1 })
      await expect(composer).toHaveValue('保留草稿')
      await panel.getByRole('button', { name: '历史会话' }).click()
      await expect(panel.getByRole('list', { name: '历史会话列表' })).toBeVisible()
      await expect(composer).toBeHidden()
      await page.keyboard.press('Escape')
      await expect(composer).toHaveValue('保留草稿')
      await expect(composer).toBeFocused()

      await panel.getByRole('button', { name: '新对话' }).click()
      await page.getByRole('button', { name: '保留草稿' }).click()
      await expect(composer).toHaveValue('保留草稿')
      await composer.press('Escape')
      await expect(panel).toBeHidden()
      await expect(moreTools).toBeFocused()
    })
  }

  test('默认收起，从顶栏打开右侧面板并保留当前对话和草稿', async ({ page }) => {
    await page.goto('/settings')
    const entry = page.getByRole('banner').getByRole('button', { name: '智能助手', exact: true })
    const panel = page.getByRole('region', { name: 'Livzon助手' })
    await expect(entry).toBeInViewport({ ratio: 1 })
    await expect(entry).toHaveAttribute('aria-expanded', 'false')
    await expect(page.getByRole('button', { name: '我的待办', exact: true })).toHaveCount(0)
    await expect(panel).toBeHidden()
    await entry.press('Enter')
    await expect(panel).toBeFocused()
    await expect(entry).toHaveAttribute('aria-expanded', 'true')
    await expect(panel).toHaveCSS('right', '0px')
    await expect(panel).toHaveCSS('top', '64px')

    await sendMessage(page, '查询本周质量偏差报告记录')
    await expect(panel.getByText('查询本周质量偏差报告记录', { exact: true })).toBeVisible()
    const composer = panel.getByLabel('中枢助手输入框')
    await expect(composer).toBeEnabled()
    await composer.fill('未发送的补充问题')
    await panel.getByRole('button', { name: '收起助手' }).click()
    await expect(panel).toBeHidden()
    await expect(entry).toBeFocused()
    await expect(entry).toHaveAttribute('aria-expanded', 'false')
    await entry.click()
    await expect(panel.getByText('查询本周质量偏差报告记录', { exact: true })).toBeVisible()
    await expect(composer).toHaveValue('未发送的补充问题')
  })

  test('可以停止仍在生成的请求并立即重新发送', async ({ page }) => {
    await openAssistant(page)
    await sendMessage(page, '停止生成测试')

    const stopButton = page.getByRole('button', { name: '停止生成' })
    await expect(stopButton).toBeVisible()
    await expect(page.getByRole('button', { name: '补充指令' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '发送', exact: true })).toBeHidden()
    await stopButton.click()
    await expect(stopButton).toBeHidden()
    await expect(page.getByText('已停止生成', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: '恢复上次输入' }).click()
    await expect(page.getByLabel('中枢助手输入框')).toHaveValue('停止生成测试')

    await sendMessage(page, '停止后重试')
    await expect(page.getByText('助手关键流程测试完成')).toBeVisible()
  })

  for (const appearance of ['light', 'dark']) {
    test(`${appearance} 外观下可向运行中的只读任务补充指令`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      if (appearance === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      await openAssistant(page)
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      let subscriptions = 0
      page.on('request', request => {
        if (/\/agent\/runs\/[^/]+\/events$/.test(request.url())) subscriptions += 1
      })
      await sendMessage(page, `运行中补充指令验收 ${appearance}`)
      await page.getByRole('button', { name: '补充指令' }).click()
      const dialog = page.getByRole('dialog', { name: '补充指令' })
      const text = '只核对一号车间'
      await expect(dialog.getByRole('button', { name: '提交补充' })).toBeDisabled()
      await dialog.getByRole('textbox', { name: '补充指令' }).fill(text)
      await dialog.getByRole('button', { name: '提交补充' }).click()
      await expect(page.getByText(`已按补充条件核对：${text}`, { exact: true })).toBeVisible()
      await expect(dialog).toBeHidden()
      await expect(page.getByRole('button', { name: '补充指令' })).toHaveCount(0)
      expect(subscriptions).toBe(1)
    })
  }

  for (const appearance of ['light', 'dark']) {
    test(`${appearance} 外观下可选择推荐方案或从卡片补充需求`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      if (appearance === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      await openAssistant(page)
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      await sendMessage(page, '帮我处理库存不足')

      const recommendations = page.getByRole('region', { name: '推荐方案' })
      await expect(recommendations.getByRole('radio')).toHaveCount(3)
      const choose = recommendations.getByRole('button', { name: '选择此方案，查看下一步' })
      const supplement = recommendations.getByRole('textbox', { name: '补充或重新描述需求' })
      await expect(choose).toBeDisabled()
      await expect(recommendations.getByRole('button', { name: '发送补充' })).toBeDisabled()
      await expect.poll(() => recommendations.evaluate((element) => {
        const input = element.querySelector('input[placeholder]')
        const group = element.querySelector('[role="radiogroup"]')
        const send = element.querySelector('button.ant-btn-default')
        const confirm = element.querySelector('button.ant-btn-primary')
        if (!input || !group || !send || !confirm || element.scrollWidth > element.clientWidth) return false
        const draft = input.getBoundingClientRect()
        const options = group.getBoundingClientRect()
        const submit = send.getBoundingClientRect()
        const choose = confirm.getBoundingClientRect()
        return draft.top > options.bottom && draft.bottom < choose.top
          && Math.abs(draft.height - submit.height) <= 1
          && Math.abs(draft.top - submit.top) <= 1
          && Math.abs(draft.left - options.left) <= 1 && Math.abs(draft.left - choose.left) <= 1
          && Math.abs(submit.right - options.right) <= 1 && Math.abs(submit.right - choose.right) <= 1
      })).toBe(true)

      const option = recommendations.getByRole('radio', { name: /均衡补货/ })
      await option.check()
      await expect(choose).toBeEnabled()
      if (appearance === 'light') {
        await supplement.fill(' 先核对一号仓，再按采购周期计算 ')
        await choose.click()
        await expect(page.locator('.agent-user-bubble').last()).toHaveText(
          '我选择「均衡补货」（按需求和采购周期计算），请按这个方向给出下一步方案。\n补充要求：先核对一号仓，再按采购周期计算',
        )
      } else {
        await supplement.fill(' 只核对一号仓的库存 ')
        await supplement.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
        await expect(supplement).toHaveValue(' 只核对一号仓的库存 ')
        await supplement.press('Enter')
        await expect(page.getByText('只核对一号仓的库存', { exact: true })).toBeVisible()
      }
      await expect(page.getByText('助手关键流程测试完成')).toBeVisible()
      await expect(supplement).toHaveCount(0)
      await expect(option).toBeDisabled()
    })
  }

  test('附件随请求发送且历史会话可以恢复', async ({ page }) => {
    await openAssistant(page)
    await page.locator('input[type="file"]').setInputFiles({
      name: '偏差说明.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('E2E attachment'),
    })

    await expect(page.getByLabel('待发送附件').getByText('偏差说明.txt')).toBeVisible()
    await sendMessage(page, '分析附件')
    await expect(page.getByText('已分析 1 个附件')).toBeVisible()

    await page.getByRole('button', { name: '历史会话' }).click()
    await expect(page.getByText('飞书历史会话')).toBeVisible()
    await page.getByRole('button', { name: '继续对话 飞书历史会话' }).click()
    await expect(page.getByText('历史恢复内容', { exact: true }).first()).toBeVisible()
  })

  for (const appearance of ['light', 'dark']) {
    test(`${appearance} 外观下执行步骤实时更新且刷新后保留状态`, async ({ page, request }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      if (appearance === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      await openAssistant(page)
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      const question = `执行步骤验收 ${appearance}`
      const run = page.waitForResponse(response => /\/agent\/runs\/[^/]+\/events$/.test(response.url()))
      await sendMessage(page, question)
      const runPath = new URL((await run).url()).pathname.slice(0, -'/events'.length)
      const steps = page.locator('.agent-progress-step')
      await expect(steps).toHaveCount(1)
      await expect(steps.first().getByText('进行中', { exact: true })).toBeVisible()
      await expect(steps.first()).toHaveAttribute('data-status', 'started')

      const mockOrigin = `http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}`
      const release = await request.post(`${mockOrigin}/__test/agent-finish-reply`, { data: { message: question } })
      expect(release.ok()).toBeTruthy()
      await expect(page.getByText('已汇总现有证据。', { exact: true })).toBeVisible()
      const thinking = page.getByRole('button', { name: '已思考', exact: true })
      await expect(thinking).toHaveAttribute('aria-expanded', 'false')
      await expect(thinking).toHaveText('已思考')
      await expect(steps).toHaveText(['供应商台账暂不可用。失败', '合同台账返回 1 条记录。已完成'])

      const detail = await (await request.get(`${mockOrigin}${runPath}`)).json()
      const session = {
        id: detail.session_id, title: '步骤记录验收', channel: 'web', status: 'active',
        created_at: detail.created_at, updated_at: detail.created_at, message_count: 2,
        pending_confirmation_count: 0,
      }
      await page.route('**/api/v1/agent/sessions?*', route => route.fulfill({
        json: { data: { items: [session], total: 1, page: 1, page_size: 20 } },
      }))
      await page.route(`**/api/v1/agent/sessions/${session.id}`, route => route.fulfill({
        json: { data: {
          session, confirmations: [], active_run: null,
          messages: [{ id: 'saved-question', role: 'user', content: question }, detail.result.message],
          run_progress: [{ run_id: detail.id, message_id: 'saved-question', steps: detail.progress }],
        } },
      }))
      await page.reload({ waitUntil: 'domcontentloaded' })
      await expect(page.getByRole('row', { name: /CI 测试管理员/ })).toBeVisible({ timeout: 15_000 })
      await openAssistantFromToolbar(page)
      await page.getByRole('button', { name: '历史会话' }).click()
      await page.getByRole('button', { name: '继续对话 步骤记录验收' }).click()
      await page.getByRole('button', { name: '已思考', exact: true }).click()
      await expect(steps).toHaveText(['供应商台账暂不可用。失败', '合同台账返回 1 条记录。已完成'])
      await expect(steps.first().getByText('失败', { exact: true })).toBeVisible()
      await expect(steps.last().getByText('已完成', { exact: true })).toBeVisible()
    })
  }

  for (const scenario of [
    { appearance: 'light', status: 'completed' },
    { appearance: 'dark', status: 'waiting_confirmation' },
  ]) {
    test(`${scenario.appearance} 外观下刷新并恢复原任务 ${scenario.status}`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), scenario.appearance)
      await openAssistant(page)
      const sseResponse = page.waitForResponse(response => /\/agent\/runs\/[^/]+\/events$/.test(response.url()))
      const question = '停止生成测试：核对台账'
      await sendMessage(page, question)
      const eventsPath = new URL((await sseResponse).url()).pathname
      const runPath = eventsPath.slice(0, -'/events'.length)
      const runId = runPath.split('/').pop()
      if (!runId) throw new Error('未收到原任务标识')
      await expect(page.getByRole('button', { name: '停止生成' })).toBeVisible()

      const session = {
        id: 'session-resume', title: '恢复原任务验收', channel: 'web', status: 'active',
        created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
        message_count: 1, pending_confirmation_count: 0,
      }
      const plan = { step_id: 'plan-1', stage: 'plan', text: '准备核对台账。' }
      const query = { step_id: 'query-1', stage: 'query', text: '已查到台账。' }
      const waiting = scenario.status === 'waiting_confirmation'
      const answer = '台账核对已完成。'
      const interaction = {
        id: 'original-interaction', revision: 1, kind: 'business_write',
        expires_at: new Date(Date.now() + 120_000).toISOString(),
        payload: { summary: '恢复原确认内容', page_name: '业务台账' },
      }
      const detail = {
        id: runId, session_id: session.id, status: scenario.status, sequence: 5, version: 2,
        claims: 1, tool_calls: 1, timeline: [], progress: [plan, query],
        created_at: session.created_at, updated_at: session.updated_at,
        result: waiting ? null : { message: { id: 'saved-reply', role: 'assistant', content: answer } },
        interaction: waiting ? interaction : null,
      }
      await page.route('**/api/v1/agent/sessions?*', route => route.fulfill({
        json: { data: { items: [session], total: 1, page: 1, page_size: 20 } },
      }))
      await page.route(`**/api/v1/agent/sessions/${session.id}`, route => route.fulfill({
        json: { data: {
          session, messages: [{ id: 'saved-question', role: 'user', content: question }],
          confirmations: [{
            id: 'legacy-confirmation', operation: 'identity.deliver_feishu_message',
            summary: '历史发送确认', risk_level: 'medium', status: 'pending',
            expires_at: new Date(Date.now() + 120_000).toISOString(),
          }],
          active_run: { id: runId, message_id: 'saved-question' },
          run_progress: [{ run_id: runId, message_id: 'saved-question', steps: [plan] }],
        } },
      }))
      await page.route(`**${runPath}`, route => route.fulfill({ json: detail }))
      const attached: string[] = []
      await page.route(`**${eventsPath}`, route => {
        attached.push(new URL(route.request().url()).pathname)
        const events = [
          ['agent_progress', plan], ['agent_progress', query], ['agent_progress', query],
          ['text_delta', { text: '台账核对' }], [waiting ? 'waiting_confirmation' : 'finished', {}],
        ]
        return route.fulfill({ contentType: 'text/event-stream', body: events.map(([type, data], index) => {
          const sequence = index + 1
          return `id: ${sequence}\nevent: ${type}\ndata: ${JSON.stringify({
            sequence, run_id: runId, type, data,
          })}\n\n`
        }).join('') })
      })
      const newSubmissions: string[] = []
      page.on('request', request => {
        if (request.method() === 'POST' && request.postData()?.includes(question)) newSubmissions.push(request.url())
      })
      await page.reload({ waitUntil: 'domcontentloaded' })
      await expect(page.locator('html')).toHaveAttribute('data-theme', scenario.appearance)
      await expect(page.getByRole('row', { name: /CI 测试管理员/ })).toBeVisible({ timeout: 15_000 })
      await openAssistantFromToolbar(page)
      await page.getByRole('button', { name: '历史会话' }).click()
      await page.getByRole('button', { name: '继续对话 恢复原任务验收' }).click()

      await expect(page.getByText(question, { exact: true })).toHaveCount(1)
      await expect(page.getByRole('region', { name: '待确认操作' })).toHaveCount(0)
      const steps = page.locator('.agent-run-progress li')
      await expect(steps).toHaveText([plan.text, query.text])
      if (waiting) {
        const options = page.getByRole('region', { name: '确认本次操作' })
        await expect(options.getByText(interaction.payload.summary)).toBeVisible()
        await options.getByRole('button', { name: '核对并确认' }).click()
        await expect(page.getByRole('dialog', { name: interaction.payload.summary })
          .getByRole('button', { name: '确认执行' })).toBeVisible()
      } else {
        await expect(page.getByText(answer, { exact: true })).toHaveCount(1)
      }
      expect(attached).toEqual([eventsPath])
      expect(newSubmissions).toEqual([])
    })
  }

  test('拖入文件会校验并添加待发送附件，保留当前草稿', async ({ page }) => {
    await openAssistant(page)
    const panel = page.getByRole('region', { name: 'Livzon助手' })
    const composer = panel.getByLabel('中枢助手输入框')
    const dropTarget = panel.getByText('松开以添加附件')
    const chatRequests: string[] = []
    page.on('request', request => {
      if (new URL(request.url()).pathname.match(/^\/api\/v1\/agent\/runs\/[^/]+\/events$/)) chatRequests.push(request.url())
    })
    await composer.fill('分析拖入的附件')

    const dataTransfer = await page.evaluateHandle(() => {
      const drag = new DataTransfer()
      const text = new File(['agent fixture'], '拖入说明.txt', { type: 'text/plain' })
      drag.items.add(text)
      drag.items.add(text)
      drag.items.add(new File(['name,value'], '拖入台账.csv', { type: 'text/csv' }))
      drag.items.add(new File(['unsupported'], '不支持.bin', { type: 'application/octet-stream' }))
      drag.items.add(new File(['different MIME'], '类型不符.png', { type: 'text/plain' }))
      return drag
    })

    await panel.dispatchEvent('dragenter', { dataTransfer })
    await expect(dropTarget).toBeVisible()
    await panel.dispatchEvent('dragleave', { dataTransfer })
    await expect(dropTarget).toBeHidden()

    const content = panel.locator('.agent-conversation-body')
    await content.dispatchEvent('dragenter', { dataTransfer })
    await composer.dispatchEvent('dragenter', { dataTransfer })
    await content.dispatchEvent('dragleave', { dataTransfer })
    await expect(dropTarget).toBeVisible()
    await composer.dispatchEvent('drop', { dataTransfer })
    await expect(dropTarget).toBeHidden()

    const attachments = panel.getByLabel('待发送附件')
    await expect(attachments.getByText('拖入说明.txt', { exact: true })).toHaveCount(1)
    await expect(attachments.getByText('拖入台账.csv')).toBeVisible()
    await expect(attachments.locator('.anticon-file-text')).toHaveCount(1)
    await expect(attachments.locator('.anticon-file-excel')).toHaveCount(1)
    await expect(attachments.getByText('不支持.bin')).toHaveCount(0)
    await expect(attachments.getByText('类型不符.png')).toHaveCount(0)
    await expect(composer).toHaveValue('分析拖入的附件')
    expect(chatRequests).toHaveLength(0)

    await panel.getByRole('button', { name: '发送', exact: true }).click()
    await expect(panel.getByText('已分析 2 个附件')).toBeVisible()
    expect(chatRequests).toHaveLength(1)
  })

  test('待发送附件横向排列，按类型显示图标并可从角标移除', async ({ page }) => {
    await openAssistant(page)
    const panel = page.getByRole('region', { name: 'Livzon助手' })
    const files = [
      { name: '照片.png', mimeType: 'image/png', icon: 'file-image' },
      { name: '操作说明.pdf', mimeType: 'application/pdf', icon: 'file-pdf' },
      { name: '偏差报告.docx', mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', icon: 'file-word' },
      { name: '审核台账.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', icon: 'file-excel' },
      { name: '补充说明.md', mimeType: 'text/markdown', icon: 'file-markdown' },
    ]
    await panel.locator('input[type="file"]').setInputFiles(
      files.map(({ name, mimeType }) => ({ name, mimeType, buffer: Buffer.from('attachment layout fixture') })),
    )

    const attachments = panel.getByRole('list', { name: '待发送附件' })
    const cards = attachments.getByRole('listitem')
    await expect(cards).toHaveCount(files.length)
    for (const { name, icon } of files) {
      const card = cards.filter({ hasText: name })
      await expect(card.locator(`.anticon-${icon}`)).toHaveCount(1)
      await expect(card.getByRole('button', { name: `移除附件 ${name}` }).locator('.anticon-close')).toHaveCount(1)
    }

    await page.setViewportSize({ width: 375, height: 667 })
    await expect.poll(() => attachments.evaluate((list) => {
      const positions = Array.from(list.children, item => item.getBoundingClientRect())
      return positions.every(({ top, left }, index) =>
        top === positions[0].top && (index === 0 || left > positions[index - 1].left),
      ) && list.scrollWidth > list.clientWidth && list.clientWidth <= window.innerWidth
    })).toBe(true)

    const remove = attachments.getByRole('button', { name: '移除附件 补充说明.md' })
    await remove.focus()
    await expect(remove).toBeInViewport()
    expect(await remove.evaluate((button) => {
      const badge = button.getBoundingClientRect()
      const icon = button.parentElement?.getBoundingClientRect()
      return Boolean(icon && badge.top < icon.top && badge.right > icon.right)
    })).toBe(true)
    await remove.press('Enter')
    await expect(cards).toHaveCount(4)
    await expect(attachments.getByText('补充说明.md')).toHaveCount(0)
    await panel.getByRole('button', { name: '发送', exact: true }).click()
    await expect(panel.getByText('已分析 4 个附件')).toBeVisible()
  })

  test('浮动助手直接对话且不加载助手任务列表', async ({ page }) => {
    const taskListRequests: string[] = []
    page.on('request', request => {
      const { pathname } = new URL(request.url())
      if (request.method() === 'GET' && /\/api\/v1\/agent\/runs(?:\/overview)?$/.test(pathname)) {
        taskListRequests.push(pathname)
      }
    })
    await openAssistant(page)
    await expect(page.getByRole('button', { name: '任务', exact: true })).toHaveCount(0)
    await sendMessage(page, '核对当前台账')
    await expect(page.getByText('助手关键流程测试完成')).toBeVisible()
    expect(taskListRequests).toEqual([])
  })

  test('断线后从事件游标续传同一任务', async ({ page }) => {
    await openAssistant(page)
    await sendMessage(page, '断线恢复测试')
    await expect(page.getByText('断线后已恢复任务回复')).toBeVisible()
  })

  test('阅读前文不被新回复拉回底部，可跳到最新并复制回复', async ({ page, context, request }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await openAssistant(page)
    const assistant = page.getByRole('region', { name: 'Livzon助手' })
    const transcript = assistant.getByRole('region', { name: '对话记录' })
    const message = `长回复滚动测试 ${Date.now()}`
    await sendMessage(page, message)
    await expect(transcript.getByText('分段长回复', { exact: true })).toBeAttached()
    await expect(assistant.getByRole('status').filter({ hasText: '正在生成回复' })).toBeVisible()
    await transcript.evaluate((body) => { body.scrollTop = 0 })
    await expect(page.getByRole('button', { name: '回到最新' })).toBeVisible()
    const release = await request.post(`http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}/__test/agent-finish-reply`, { data: { message } })
    expect(release.ok()).toBe(true)
    await expect(transcript.getByText('这是回复的最后一段。')).toBeAttached()
    expect(await transcript.evaluate((body) => body.scrollTop)).toBeLessThanOrEqual(10)

    await page.getByRole('button', { name: '回到最新' }).click()
    await expect(transcript.getByText('这是回复的最后一段。')).toBeInViewport()
    await expect(page.getByRole('button', { name: '回到最新' })).toBeHidden()
    await transcript.getByRole('button', { name: '复制回复' }).click()
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toContain('这是回复的最后一段。')
  })
})
