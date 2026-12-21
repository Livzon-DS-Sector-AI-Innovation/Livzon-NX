import { expect, test, type Locator, type Page } from '@playwright/test'
import JSZip from 'jszip'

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
  await expect(welcome.locator('[lang="en"]')).toHaveCount(0)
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
  test.beforeEach(async ({ context, request }) => {
    await request.post(`http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}/__test/agent-reset-history`)
    await context.addCookies([{ name: 'auth_token', value: 'e2e-admin', url: 'http://127.0.0.1:3200' }])
  })

  for (const mode of ['light', 'dark']) {
    test(`${mode} 展示用电预测依据及对比表`, async ({ page }) => {
      await page.addInitScript(value => localStorage.setItem('dazah-appearance', value), mode)
      await openAssistant(page)
      if (mode === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      await sendMessage(page, '下月用电预测验收')
      const panel = page.getByRole('region', { name: '业务卡片列表' })
      await expect(panel.getByText(/下月用电统计估算/)).toBeVisible()
      await expect(panel.getByText(/日用量第6列/)).toBeVisible()
      await expect(panel.getByText(/kWh/)).toBeVisible()
      await panel.getByRole('button', { name: '表格', exact: true }).click()
      await expect(panel.getByRole('cell', { name: '310', exact: true })).toBeVisible()
    })

    test(`${mode} 确认前修改采购数量只更新预览，最终确认使用新版参数`, async ({ page }) => {
      await page.addInitScript(value => localStorage.setItem('dazah-appearance', value), mode)
      await openAssistant(page)
      if (mode === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      await sendMessage(page, '创建模拟采购申请草稿')
      const panel = page.getByRole('region', { name: '确认本次操作' })
      const edit = panel.getByRole('button', { name: '修改参数' })
      await edit.click()
      const editor = page.getByRole('dialog', { name: '修改参数' })
      const quantity = editor.getByLabel('明细 1 · 数量', { exact: true })
      await expect(editor.getByText('明细 1 · 记录本 · 单位 本')).toBeVisible()
      const save = editor.getByRole('button', { name: '更新预览' })
      await expect(save).toBeDisabled()
      await quantity.fill('16.12345')
      await expect(editor.getByText('请输入非负数，最多四位小数')).toBeVisible()
      await expect(save).toBeDisabled()
      await editor.getByRole('button', { name: '还原明细 1 · 数量' }).click()
      await expect(quantity).toHaveValue('12')
      await quantity.fill('24')
      await editor.getByRole('button', { name: '放弃修改' }).click()
      await expect(editor).toBeHidden()
      await edit.click()
      await expect(quantity).toHaveValue('12')
      await quantity.fill('999')
      await save.click()
      await expect(editor.getByRole('status')).toBeVisible()
      await expect(quantity).toHaveValue('999')
      await quantity.fill('24')
      await save.click()
      await expect(editor).toBeHidden()
      await expect(panel.getByText('24', { exact: true })).toBeVisible()
      await expect(panel.getByRole('status')).toContainText('明细 1 · 数量')
      await panel.getByRole('button', { name: '核对并确认' }).click()
      const confirm = page.getByRole('dialog', { name: '创建采购申请草稿' })
      await expect(confirm.getByText('24', { exact: true })).toBeAttached()
      await confirm.getByRole('button', { name: '确认执行' }).click()
      await expect(page.getByText('已创建草稿，记录本数量 24 本。')).toBeVisible()
      await expect(panel).toBeHidden()
    })

    test(`${mode} 长对话查找、键盘跳转和窄屏阅读`, async ({ page, request }) => {
      await page.addInitScript(value => localStorage.setItem('dazah-appearance', value), mode)
      await page.emulateMedia({ reducedMotion: mode === 'dark' ? 'reduce' : 'no-preference' })
      await openAssistant(page)
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      const transcript = panel.getByRole('region', { name: '对话记录' })
      const composer = panel.getByLabel('中枢助手输入框')
      const message = `长回复滚动测试 查找 ${mode} ${Date.now()}`
      await sendMessage(page, message)
      await expect(transcript.getByText('第 32 段测试内容', { exact: true })).toBeAttached()
      await composer.fill('保留阅读时的草稿')
      await composer.press('Control+f')
      const find = panel.getByRole('textbox', { name: '查找当前对话' })
      await expect(find).toBeFocused()
      await find.fill('段测试内容')
      await expect(panel.locator('.agent-find [role=status]')).toHaveText('1 / 32')
      await expect(transcript.getByText('第 1 段测试内容', { exact: true })).toBeInViewport()
      await expect(panel.locator('.agent-reading-progress')).toBeVisible()
      await expect.poll(() => page.evaluate(() => CSS.highlights.get('agent-current')?.size)).toBe(1)
      await find.press('Shift+Enter')
      await expect(transcript.getByText('第 32 段测试内容', { exact: true })).toBeInViewport()
      await find.press('Enter')
      await expect(panel.locator('.agent-find [role=status]')).toHaveText('1 / 32')
      await expect(panel.getByRole('button', { name: '回到最新' })).toContainText('生成中')
      const release = await request.post(`http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}/__test/agent-finish-reply`, { data: { message } })
      expect(release.ok()).toBe(true)
      await expect(panel.getByRole('button', { name: '回到最新' })).toContainText('新回复')
      await expect(transcript.getByText('第 1 段测试内容', { exact: true })).toBeInViewport()
      await find.press('Escape')
      await expect(composer).toBeFocused()
      await expect(composer).toHaveValue('保留阅读时的草稿')
      expect(await page.evaluate(() => CSS.highlights.has('agent-current'))).toBe(false)
      await page.setViewportSize({ width: 320, height: 480 })
      await panel.getByRole('button', { name: '查找当前对话' }).click()
      await find.fill('不存在的消息')
      await expect(panel.locator('.agent-find [role=status]')).toHaveText('无匹配')
      await expect(panel.getByRole('button', { name: '下一处' })).toBeDisabled()
      await expect(panel.getByRole('button', { name: '关闭查找' })).toBeInViewport({ ratio: 1 })
      await find.fill('第 16 段')
      await expect(transcript.getByText('第 16 段测试内容', { exact: true })).toBeInViewport()
      await expect.poll(() => panel.evaluate(el => {
        const button = el.querySelector('.agent-latest-reply button')?.getBoundingClientRect()
        const body = el.querySelector('.agent-conversation-body')?.getBoundingClientRect()
        return !!button && !!body && button.top >= body.bottom
      })).toBe(true)
      expect(await panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      if (mode === 'dark') await expect(panel.locator('.agent-find')).toHaveCSS('animation-name', 'none')
      await panel.getByRole('button', { name: '关闭查找' }).click()
      await expect(panel.getByRole('button', { name: '查找当前对话' })).toBeFocused()
      await panel.getByRole('button', { name: '回到最新' }).click()
      await expect(transcript.getByText('这是回复的最后一段。')).toBeInViewport()
      await expect(composer).toHaveValue('保留阅读时的草稿')
      await composer.press('Control+f')
      await expect(find).toBeFocused()
      await expect(composer).toBeHidden()
      await find.press('Escape')
      await expect(composer).toBeFocused()
      await panel.getByRole('button', { name: '历史会话' }).click()
      const search = panel.getByRole('textbox', { name: '搜索历史会话' })
      await expect(search).toBeVisible()
      await panel.press('Control+f')
      await expect(search).toBeFocused()
      await expect(panel.getByRole('button', { name: /继续对话 飞书历史会话/ })).toBeInViewport()
    })

    test(`${mode} 业务表格可筛选排序、切换图表，历史会话可总结标题`, async ({ page }) => {
      await page.addInitScript(value => localStorage.setItem('dazah-appearance', value), mode)
      await page.route('**/api/v1/agent/sessions?*', route => route.fulfill({
        json: { data: { page: 1, page_size: 20, total: 1, items: [{
          id: '0a4709f5-12bb-4324-8acf-7d09bf2a80fc', title: '请根据供应商台账核对资质',
          channel: 'web', message_count: 2, updated_at: new Date().toISOString(),
          last_message_preview: '核对完成', title_generated: false,
        }] } },
      }))
      await openAssistant(page)
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      await panel.getByRole('button', { name: '历史会话' }).click()
      await panel.getByRole('button', { name: /AI 总结标题/ }).click()
      await expect(panel.getByText('供应商资质核对', { exact: true })).toBeVisible()
      await expect(panel.getByRole('button', { name: /AI 总结标题/ })).toHaveCount(0)
      await panel.getByRole('button', { name: '返回对话' }).click()
      await page.route('**/api/v1/agent/runs/*', async route => {
        const response = await route.fetch()
        const json = await response.json()
        if (json.result?.message) {
          json.result.message.content = '| 车间 | 数量 | 占比 |\n|---|---|---|\n| 一车间 | 105 | 70% |\n| 二车间 | 30 | 20% |\n| 三车间 | 15 | 10% |'
          json.result.message.metadata = { source: 'runtime', business: {
            page_path: '/purchasing/request/raw-auxiliary', record_id: '0a4709f5-12bb-4324-8acf-7d09bf2a80fc',
            page_name: '原辅料采购申请', status: 'approved',
          } }
          json.progress = [{ step_id: 'query-1', text: '已核对台账', stage: 'query',
            status: 'completed', sequence: 3, occurred_at: '2026-12-01T09:05:11Z' }]
        }
        await route.fulfill({ response, json })
      })
      await sendMessage(page, '统计各车间数量')
      await panel.getByRole('button', { name: '已思考' }).click()
      await expect(panel.locator('.agent-progress-step time')).toHaveAttribute('datetime', '2026-12-01T09:05:11Z')
      await panel.getByRole('button', { name: '表格', exact: true }).click()
      await panel.getByRole('button', { name: '数量', exact: true }).click()
      await expect(panel.locator('tbody tr').first()).toContainText('三车间')
      await panel.getByLabel('筛选查询结果').fill('二车间')
      await expect(panel.locator('tbody tr')).toHaveCount(1)
      await panel.getByLabel('筛选查询结果').fill('')
      await panel.getByRole('button', { name: '图表', exact: true }).click()
      await panel.getByLabel('图表指标').selectOption({ label: '占比' })
      await expect(panel.locator('.agent-result-bars')).toContainText('70%')
      await panel.getByRole('button', { name: '放大结果' }).click()
      await expect(page.getByRole('dialog').getByText('70%')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(page.getByRole('dialog')).toBeHidden()
      await expect(panel.getByRole('link', { name: '打开业务页面' })).toHaveAttribute('href', '/purchasing/request/raw-auxiliary')
      await page.route('**/api/v1/procurement/purchase-requests/*', route => route.fulfill({
        json: { data: { id: '0a4709f5-12bb-4324-8acf-7d09bf2a80fc', request_department: '仓储部',
          request_date: '2026-12-10', total_amount: '35.00', status: 'approved' } },
      }))
      await page.setViewportSize({ width: 375, height: 667 })
      await panel.getByRole('button', { name: '查看采购申请' }).click()
      await expect(page.getByRole('dialog').getByText('仓储部')).toBeVisible()
    })
  }

  test('助手不再加载待办，培训补录仍需在对话中确认', async ({ page }) => {
    const inboxRequests: string[] = []
    page.on('request', request => {
      if (new URL(request.url()).pathname.startsWith('/api/v1/agent/inbox')) inboxRequests.push(request.method())
    })
    await openAssistant(page)
    await expect(page.getByRole('button', { name: '待办', exact: true })).toHaveCount(0)
    await sendMessage(page, '核对本月培训跟踪并补录缺项')
    await expect(page.getByText('已完成培训补录，新增 1 条跟踪记录。')).toHaveCount(0)
    await page.getByRole('button', { name: '核对并确认' }).click()
    await page.getByRole('button', { name: '确认执行', exact: true }).click()
    await expect(page.getByText('已完成培训补录，新增 1 条跟踪记录。')).toBeVisible()
    expect(inboxRequests).toEqual([])
  })

  test('空白对话显示居中的问候与快捷提问，输入法选字后可发送消息', async ({ page }) => {
    await openAssistant(page)
    const panel = page.getByRole('region', { name: 'Livzon助手' })
    await expectCenteredWelcome(panel)
    await expect.poll(() => panel.locator('.agent-conversation-body').evaluate((body) => body.scrollTop)).toBe(0)
    const suggestions = panel.getByRole('group', { name: '快捷提问' }).getByRole('button')
    await expect(suggestions).toHaveCount(4)
    await suggestions.first().click()
    const composer = page.getByLabel('中枢助手输入框')
    await expect(composer).toBeFocused()
    await expect(composer).not.toHaveValue('')
    await composer.clear()
    const send = page.getByRole('button', { name: '发送', exact: true })
    await expect(send).toBeDisabled()
    await expect(send).toHaveCSS('width', '44px')
    await expect(send).toHaveCSS('height', '44px')

    await composer.fill('查询本周质量偏差报告记录')
    await composer.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
    await expect(composer).toHaveValue('查询本周质量偏差报告记录')
    await composer.press('Enter')
    await expect(page.getByText('查询本周质量偏差报告记录', { exact: true })).toBeVisible()
    await expect(panel.getByRole('heading', { name: /今天想处理什么？$/ })).toBeHidden()
  })

  for (const appearance of ['light', 'dark']) {
    test(`${appearance} 外观下指令、附件引用和本地预览保留草稿`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      const input = panel.getByLabel('中枢助手输入框')
      await input.fill('请帮忙 /')
      const menu = panel.getByRole('listbox', { name: '快捷指令' })
      await expect(menu).toBeVisible()
      await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
      await expect(input).toHaveValue('请帮忙 /')
      await input.press('ArrowDown')
      await input.press('Enter')
      await expect(input).toHaveValue(/^请帮忙 请先询问/)
      await expect(menu).toBeHidden()
      await input.fill('补充说明')
      await panel.getByRole('button', { name: '快捷指令' }).click()
      await expect(menu).toBeVisible()
      await input.press('Escape')
      await expect(input).toHaveValue('补充说明')
      await page.setViewportSize({ width: 375, height: 667 })
      await panel.locator('input[type="file"]').setInputFiles([
        { name: '记录.txt', mimeType: 'text/plain', buffer: Buffer.from('<b>批次记录</b>') },
        { name: '损坏.png', mimeType: 'image/png', buffer: Buffer.from('invalid image') },
      ])
      await panel.getByRole('button', { name: '预览附件 记录.txt' }).click()
      const dialog = page.getByRole('dialog')
      await expect(dialog.getByText('<b>批次记录</b>')).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(dialog).toBeHidden()
      await panel.getByRole('button', { name: '预览附件 损坏.png' }).click()
      await expect(dialog.getByText(/无法预览此图片/)).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(dialog).toBeHidden()
      await input.fill('请核对 @记录')
      await panel.getByRole('option', { name: /记录.txt/ }).click()
      await expect(input).toHaveValue('请核对 附件「记录.txt」 ')
      await expect(panel.getByRole('button', { name: '发送', exact: true })).toBeInViewport()
      await expect(panel.getByRole('list', { name: '待发送附件' }).getByRole('listitem')).toHaveCount(2)
    })

    test(`${appearance} 外观下历史搜索、置顶及窗口调节`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await page.setViewportSize({ width: 1280, height: 900 })
      await openAssistant(page)
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      const handle = panel.getByRole('separator', { name: '调节助手宽度' })
      await handle.press('ArrowLeft')
      await expect(panel).toHaveCSS('width', '496px')
      await panel.getByRole('button', { name: '靠左停放' }).click()
      await expect(panel).toHaveCSS('left', '0px')
      const bounds = (await handle.boundingBox())!
      await page.mouse.move(bounds.x + 4, bounds.y + 40)
      await page.mouse.down()
      await page.mouse.move(bounds.x + 104, bounds.y + 40)
      await page.mouse.up()
      await expect(panel).toHaveCSS('width', '596px')
      await panel.getByRole('button', { name: '放大窗口' }).click()
      await panel.getByRole('button', { name: '全屏显示' }).click()
      await expect(panel).toHaveCSS('width', '1280px')
      await page.keyboard.press('Escape')
      await panel.getByRole('button', { name: '还原窗口' }).click()
      await expect(panel).toHaveCSS('width', '596px')
      await panel.getByRole('button', { name: '历史会话' }).click()
      const search = panel.getByRole('textbox', { name: '搜索历史会话' })
      await search.fill('未匹配的标题')
      await expect(panel.getByText('没有匹配的会话')).toBeVisible()
      await search.fill('恢复内容')
      await panel.getByRole('button', { name: '置顶 飞书历史会话' }).click()
      await panel.getByRole('button', { name: '重命名 飞书历史会话' }).click()
      await page.getByRole('textbox', { name: '会话名称' }).fill('本月台账')
      await page.getByRole('dialog').getByRole('button', { name: /^保\s*存$/ }).click()
      await expect(panel.getByText('本月台账')).toBeVisible()
      await page.reload()
      await openAssistantFromToolbar(page)
      await expect(panel).toHaveCSS('width', '596px')
      await expect(panel).toHaveCSS('left', '0px')
      await panel.getByRole('button', { name: '历史会话' }).click()
      await expect(panel.getByRole('button', { name: '取消置顶 本月台账' })).toBeVisible()
      await page.setViewportSize({ width: 375, height: 667 })
      await expect(handle).toBeHidden()
      await expect(panel).toHaveCSS('width', '375px')
      await expect(panel.getByRole('button', { name: '继续对话 本月台账' })).toBeInViewport()
      await panel.getByText('已置顶', { exact: true }).first().click()
      await panel.getByRole('button', { name: '重命名 本月台账' }).click()
      await page.getByRole('button', { name: '恢复默认标题' }).click()
      await expect(panel.getByRole('button', { name: '取消置顶 飞书历史会话' })).toBeVisible()
      await panel.getByRole('button', { name: '批量管理' }).click()
      await panel.getByRole('checkbox', { name: /全选/ }).check()
      await panel.getByRole('button', { name: /^归\s*档$/ }).click()
      await expect(panel.getByText('还没有置顶会话')).toBeVisible()
      await panel.getByText('已归档', { exact: true }).click()
      await panel.getByRole('button', { name: '恢复 飞书历史会话' }).click()
      await expect(panel.getByText('还没有归档会话')).toBeVisible()
      await panel.getByText('最近', { exact: true }).click()
      await expect(panel.getByRole('button', { name: '继续对话 飞书历史会话' })).toBeInViewport()
      await expect.poll(() => panel.locator('.agent-history').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    })

    test(`${appearance} 语义检索跨会话只读引用并保留草稿`, async ({ page, request }) => {
      await request.post(`http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}/__test/agent-seed-archives`)
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      if (appearance === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      await panel.getByLabel('中枢助手输入框').fill('草稿内容')
      await panel.getByRole('button', { name: '历史会话' }).click()
      await panel.getByRole('button', { name: '语义检索' }).click()
      const modal = page.getByRole('dialog', { name: '跨会话语义检索' })
      const input = modal.getByLabel('检索主题')
      await input.fill('冷门主题')
      await input.press('Enter')
      await expect(modal.getByText(/本地匹配.*未找到/)).toBeVisible()
      await input.fill('员工进修')
      await expect(modal.getByText(/未找到/)).toHaveCount(0)
      await modal.getByRole('button', { name: /^检\s*索$/ }).click()
      await expect(modal.getByText('培训记录')).toBeVisible()
      await expect(modal.getByText(/匹配「培训」/)).toBeVisible()
      await expect.poll(() => modal.locator('.agent-semantic-results').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
      await modal.getByRole('button', { name: '只读引用' }).click()
      await expect(panel.getByText(/只读引用 · 整理培训提纲/)).toBeVisible()
      await expect(panel.getByLabel('中枢助手输入框')).toHaveValue('草稿内容')
    })

    test(`${appearance} 个人记忆管理和跨会话引用`, async ({ page, request }) => {
      await request.post(`http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}/__test/agent-seed-archives`)
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      if (appearance === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      const dialog = page.getByRole('dialog', { name: '个人记忆' })
      const memory = panel.getByRole('button', { name: '个人记忆', exact: true })
      await memory.click()
      await expect(dialog.getByText('记忆模式', { exact: true })).toBeVisible()
      await expect(dialog.getByRole('checkbox')).toHaveCount(0)
      await expect(dialog.getByText(/个人记忆尚未启用/)).toBeVisible()
      await dialog.getByText('手动记忆', { exact: true }).click()
      await expect(dialog.getByText(/只保存你手动添加/)).toBeVisible()
      await dialog.getByLabel('记忆内容').fill('优先展示结论')
      await dialog.getByRole('button', { name: '添加记忆' }).click()
      await expect(dialog.getByText('优先展示结论')).toBeVisible()
      await dialog.getByText('暂停记忆', { exact: true }).click()
      await expect(dialog.getByText(/已暂停读取和保存/)).toBeVisible()
      await expect(dialog.getByLabel('记忆内容')).toHaveCount(0)
      await dialog.getByText('自动记忆', { exact: true }).click()
      await expect(dialog.getByLabel('记忆内容')).toBeVisible()
      await expect(dialog.getByText(/自动保存明确的偏好/)).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(panel.getByText('下一条消息不使用个人记忆')).toHaveCount(0)
      await panel.getByLabel('中枢助手输入框').fill('保留草稿')
      await panel.getByRole('button', { name: '历史会话' }).click()
      await panel.getByText('已归档', { exact: true }).click()
      await panel.getByRole('button', { name: '引用问题 培训记录' }).click()
      await page.getByRole('button', { name: /整理培训提纲及考核要点/ }).click()
      await expect(panel.getByText(/只读引用 · 整理培训提纲/)).toBeVisible()
      await expect(panel.getByLabel('中枢助手输入框')).toHaveValue('保留草稿')
      await panel.getByRole('button', { name: '移除历史引用' }).click()
      await expect(panel.getByText(/只读引用/)).toHaveCount(0)
      await memory.click()
      await dialog.getByRole('button', { name: '全部清空' }).click()
      await page.getByRole('button', { name: '确认清空' }).click()
      await expect(dialog.getByText(/个人记忆尚未启用/)).toBeVisible()
      await expect(dialog.getByText('优先展示结论')).toHaveCount(0)
    })

    test(`${appearance} 归档会话取消删除、单条和批量删除`, async ({ page, request }) => {
      await request.post(`http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}/__test/agent-seed-archives`)
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      if (appearance === 'dark') await page.setViewportSize({ width: 375, height: 667 })
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      await panel.getByRole('button', { name: '历史会话' }).click()
      await expect(panel.getByRole('button', { name: '继续对话 飞书历史会话' })).toBeVisible()
      await expect(panel.getByRole('button', { name: /删除/ })).toHaveCount(0)
      await panel.getByText('已归档', { exact: true }).click()
      const remove = panel.getByRole('button', { name: '删除 库存核查' })
      await remove.click()
      const dialog = page.getByRole('dialog')
      await expect(dialog.getByText('库存核查', { exact: true })).toBeVisible()
      await expect(dialog.getByText(/无法从历史会话恢复/)).toBeVisible()
      await dialog.getByRole('button', { name: /^取\s*消$/ }).click()
      await expect(dialog).toBeHidden()
      await remove.click()
      await dialog.getByRole('button', { name: '确认删除' }).click()
      await expect(panel.getByRole('listitem')).toHaveCount(2)
      await expect(remove).toHaveCount(0)
      await panel.getByRole('button', { name: '批量管理' }).click()
      await panel.getByRole('checkbox', { name: /全选/ }).check()
      await panel.getByRole('button', { name: '批量删除' }).click()
      await expect(dialog.getByRole('listitem')).toHaveCount(2)
      await expect(dialog.getByText('生产日报')).toBeVisible()
      await expect(dialog.getByText('培训记录')).toBeVisible()
      await expect(dialog.getByRole('button', { name: '确认删除' })).toBeInViewport()
      await dialog.getByRole('button', { name: '确认删除' }).click()
      await expect(panel.getByText('还没有归档会话')).toBeVisible()
      await panel.getByText('最近', { exact: true }).click()
      await expect(panel.getByRole('button', { name: '继续对话 飞书历史会话' })).toBeVisible()
    })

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

      await sharing.getByRole('button', { name: '查看共享范围 能源报表' }).click()
      const scope = page.getByRole('dialog', { name: '共享范围 · 能源报表' })
      await expect(scope.getByText(/图表 · .*101车间水表/).first()).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(scope).toBeHidden()
      const inputBox = page.getByLabel('中枢助手输入框')
      await inputBox.fill('@101')
      await page.getByRole('option', { name: /101车间水表.*页面图表/ }).first().click()
      await expect(inputBox).toHaveValue(/图表「.*101车间水表/)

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
      const surface = appearance === 'dark' ? 'rgb(23, 23, 25)' : 'rgb(246, 245, 244)'
      const canvas = appearance === 'dark' ? 'rgb(34, 34, 37)' : 'rgb(255, 255, 255)'
      await expect(panel.locator('.agent-conversation-body')).toHaveCSS('background-color', surface)
      await expect(panel.locator('.agent-composer-footer')).toHaveCSS('background-color', surface)
      await expect(panel.locator('.agent-composer')).toHaveCSS('background-color', canvas)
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
    await expect(stopButton).toHaveCSS('width', '44px')
    await expect(stopButton).toHaveCSS('height', '44px')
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
    test(`${appearance} 外观停止后可编辑原消息并重新发送`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      await sendMessage(page, '停止生成测试：查看生产记录')
      const composer = page.getByLabel('中枢助手输入框')
      await composer.fill('暂存的草稿')
      await page.getByRole('button', { name: '停止生成' }).click()
      const edit = page.getByRole('button', { name: '编辑消息' })
      await edit.click()
      const input = page.getByLabel('编辑已发送的消息')
      await expect(input).toBeFocused()
      await expect(input).toHaveValue('停止生成测试：查看生产记录')
      await input.fill('暂不发送')
      await input.press('Escape')
      await expect(edit).toBeFocused()
      await edit.click()
      await input.fill('仅统计本周生产记录')
      await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
      await expect(input).toBeVisible()
      await page.getByRole('button', { name: '重新发送' }).click()
      await expect(page.getByText('助手关键流程测试完成')).toBeVisible()
      await expect(page.getByText('停止生成测试：查看生产记录', { exact: true })).toBeVisible()
      await expect(page.getByText('仅统计本周生产记录', { exact: true })).toBeVisible()
      await expect(composer).toHaveValue('暂存的草稿')
      await expect(edit).toHaveCount(0)
    })
  }

  test('回复操作只填入反馈草稿，重新生成保留前一条回复', async ({ page }) => {
    await openAssistant(page)
    await sendMessage(page, '核对当前台账')
    const actions = page.getByRole('group', { name: '回复操作' })
    await actions.hover()
    await actions.getByRole('button', { name: '需要改进' }).click()
    await expect(page.getByLabel('中枢助手输入框')).toHaveValue(/改进/)
    await expect(page.getByLabel('中枢助手输入框')).toBeFocused()
    await expect(page.getByText('助手关键流程测试完成')).toHaveCount(1)
    await expect(actions.getByRole('button', { name: '继续追问' })).toBeDisabled()
    await page.getByLabel('中枢助手输入框').clear()
    await actions.getByRole('button', { name: '重新生成' }).click()
    await expect(page.getByText('助手关键流程测试完成')).toHaveCount(2)
  })

  test('粘贴截图后可选择附件建议且不自动发送', async ({ page }) => {
    await openAssistant(page)
    const composer = page.getByLabel('中枢助手输入框')
    await composer.evaluate(element => {
      const clipboardData = new DataTransfer()
      clipboardData.items.add(new File(['image fixture'], '截图.png', { type: 'image/png' }))
      element.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData }))
    })
    await expect(page.getByLabel('待发送附件').getByText('截图.png')).toBeVisible()
    await page.getByRole('button', { name: '提取附件要点' }).click()
    await expect(composer).toHaveValue(/请按附件/)
    await expect(page.locator('.agent-user-bubble')).toHaveCount(0)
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
      const progress = page.locator('.agent-run-progress')
      await expect(progress.getByRole('button')).toHaveCount(1)
      await expect(progress).not.toHaveText(/\d+\s*\/\s*\d+/)
      expect(await progress.evaluate(row =>
        row.scrollWidth <= row.clientWidth && row.getBoundingClientRect().height <= 36,
      )).toBeTruthy()

      const mockOrigin = `http://127.0.0.1:${process.env.E2E_MOCK_API_PORT ?? 4100}`
      const release = await request.post(`${mockOrigin}/__test/agent-finish-reply`, { data: { message: question } })
      expect(release.ok()).toBeTruthy()
      await expect(page.getByText('已汇总现有证据。', { exact: true })).toBeVisible()
      const thinking = page.getByRole('button', { name: '已思考', exact: true })
      await expect(thinking).toHaveAttribute('aria-expanded', 'false')
      await expect(thinking).toHaveText('已思考')
      await thinking.click()
      const allSteps = ['供应商台账暂不可用。失败', '合同台账返回 1 条记录。已完成']
      await expect(steps).toHaveText(allSteps)
      await expect(progress.getByRole('button')).toHaveCount(1)
      await expect(progress).not.toHaveText(/\d+\s*\/\s*\d+/)
      await expect.poll(() => progress.evaluate(row => {
        const [first, last] = row.querySelectorAll('.agent-progress-step')
        return first.getBoundingClientRect().bottom <= last.getBoundingClientRect().top
          && last.getBoundingClientRect().bottom <= row.getBoundingClientRect().bottom + 1
          && row.scrollWidth <= row.clientWidth
      })).toBeTruthy()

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
      await expect(steps).toHaveText(allSteps)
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
      const toggle = page.getByRole('button', { name: '已思考', exact: true })
      if (await toggle.getAttribute('aria-expanded') === 'false') await toggle.click()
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

  test('待发 PDF 直接在本地渲染并保留输入框内容', async ({ page }) => {
    await openAssistant(page)
    const input = page.getByLabel('中枢助手输入框')
    await input.fill('检查这份报告')
    const buffer = await page.pdf({ pageRanges: '1', width: '600px', height: '800px' })
    await page.locator('.agent-composer-footer input[type="file"]').setInputFiles({
      name: '报告.pdf', mimeType: 'application/pdf', buffer,
    })
    await page.getByRole('button', { name: '预览附件 报告.pdf' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByRole('img', { name: '报告.pdf 第 1 页' })).toBeVisible({ timeout: 15000 })
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await expect(input).toHaveValue('检查这份报告')
  })

  test('在浏览器本地提取 Word 正文，损坏的文档仍能关闭预览并移除', async ({ page }) => {
    await openAssistant(page)
    const zip = new JSZip()
    zip.file('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>待核实记录</w:t></w:r></w:p></w:body></w:document>')
    const doc = await zip.generateAsync({ type: 'nodebuffer' })
    const mimeType = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    await page.locator('.agent-composer-footer input[type="file"]').setInputFiles([
      { name: '说明.docx', mimeType, buffer: doc },
      { name: '损坏.docx', mimeType, buffer: Buffer.from('invalid') },
    ])
    await page.getByRole('button', { name: '预览附件 说明.docx' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByText('待核实记录')).toBeVisible({ timeout: 15000 })
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await page.getByRole('button', { name: '预览附件 损坏.docx' }).click()
    await expect(dialog.getByText(/无法预览此文件/)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await page.getByRole('button', { name: '移除附件 损坏.docx' }).click()
    await expect(page.getByRole('list', { name: '待发送附件' }).getByRole('listitem')).toHaveCount(1)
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
    const subscriptions: { url: string; cursor: string | undefined }[] = []
    await page.route('**/api/v1/agent/runs/*/events', async route => {
      const request = route.request()
      subscriptions.push({ url: request.url(), cursor: request.headers()['last-event-id'] })
      if (subscriptions.length === 1) await route.abort('connectionreset')
      else await route.continue()
    })
    await sendMessage(page, '断线恢复测试')
    await expect(page.getByText('断线后已恢复任务回复')).toBeVisible()
    expect(new Set(subscriptions.map(item => item.url)).size).toBe(1)
    expect(subscriptions.slice(0, 2).map(item => item.cursor)).toEqual(['0', '0'])
    expect(Number(subscriptions.at(-1)?.cursor)).toBeGreaterThan(0)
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
