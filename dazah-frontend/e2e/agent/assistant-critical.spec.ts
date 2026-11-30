import { expect, test, type Locator, type Page } from '@playwright/test'

async function openAssistant(page: Page) {
  await page.goto('/settings')
  await expect(page.getByRole('row', { name: /CI 测试管理员/ })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: '打开中枢助手' }).click()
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
    test(`${appearance} 外观下可放大、收起并在窄屏继续对话`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await openAssistant(page)
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      const panel = page.getByRole('region', { name: 'Livzon助手' })
      await expectHeaderAlignment(panel)
      await expectCenteredWelcome(panel)
      const composer = panel.getByLabel('中枢助手输入框')
      await composer.fill('保留草稿')
      await panel.getByRole('button', { name: '放大窗口' }).click()
      await expect(panel.getByRole('button', { name: '还原窗口' })).toBeVisible()
      await panel.getByRole('button', { name: '还原窗口' }).click()
      await panel.getByRole('button', { name: '收起助手' }).click()
      await expect(panel).toBeHidden()
      await page.getByRole('button', { name: '展开中枢助手' }).click()

      await page.setViewportSize({ width: 375, height: 667 })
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
    })
  }

  for (const appearance of ['light', 'dark']) {
    test(`${appearance} 外观下悬浮入口在折叠和展开时保持镂空`, async ({ page }) => {
      await page.addInitScript(mode => localStorage.setItem('dazah-appearance', mode), appearance)
      await page.goto('/settings')
      await expect(page.getByRole('row', { name: /CI 测试管理员/ })).toBeVisible({ timeout: 15_000 })
      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      const entry = page.getByRole('button', { name: '打开中枢助手' })
      const transparent = 'rgba(0, 0, 0, 0)'

      await expect(entry).toHaveCSS('width', '64px')
      await expect(entry).toHaveCSS('background-color', transparent)
      await expect(entry).toHaveCSS('background-image', 'none')
      await expect(entry.locator('.agent-entry-emblem')).toHaveCSS('background-color', transparent)
      await entry.hover()
      await expect(entry).toHaveCSS('width', '174px')
      await expect(entry).toHaveCSS('background-color', transparent)
      await expect(entry.getByText('智能助手')).toBeVisible()

      await page.mouse.move(0, 0)
      await expect(entry).toHaveCSS('width', '64px')
      await page.keyboard.press('Tab')
      await entry.focus()
      await expect(entry).toHaveCSS('width', '174px')
      await expect(entry).toHaveCSS('outline-style', 'solid')
      await expect(entry).toHaveCSS('background-color', transparent)
      await entry.press('Enter')
      await expect(page.getByRole('region', { name: 'Livzon助手' })).toBeVisible()
      await page.getByRole('button', { name: '收起助手' }).click()
      const resume = page.getByRole('button', { name: '展开中枢助手' })
      await resume.hover()
      await expect(resume.getByText('继续对话')).toBeVisible()
      await expect(resume).toHaveCSS('background-color', transparent)
    })
  }

  test('可以停止仍在生成的请求并立即重新发送', async ({ page }) => {
    await openAssistant(page)
    await sendMessage(page, '停止生成测试')

    const stopButton = page.getByRole('button', { name: '停止生成' })
    await expect(stopButton).toBeVisible()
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
        return Boolean(input && group && element.scrollWidth <= element.clientWidth
          && input.getBoundingClientRect().top > group.getBoundingClientRect().bottom)
      })).toBe(true)

      const option = recommendations.getByRole('radio', { name: /均衡补货/ })
      await option.check()
      await expect(choose).toBeEnabled()
      if (appearance === 'light') {
        await choose.click()
        await expect(page.getByText('我选择「均衡补货」（按需求和采购周期计算），请按这个方向给出下一步方案。', { exact: true })).toBeVisible()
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

  test('补货任务先展示依据并要求确认，再等待业务审批', async ({ page }) => {
    await openAssistant(page)
    await page.getByRole('button', { name: '任务', exact: true }).click()
    const panel = page.getByRole('dialog', { name: '助手任务' })
    await panel.getByRole('button', { name: '核对补货建议' }).click()
    await panel.getByLabel('物料编码').fill('TEST-MATERIAL')
    await panel.getByLabel('申购部门').fill('采购测试')
    await panel.getByLabel('填报单价（元）').fill('10')
    await panel.getByRole('button', { name: '计算保守补货建议' }).click()
    await expect(panel.getByText('建议补货 2 kg')).toBeVisible()
    await panel.getByRole('button', { name: '确认提交' }).click()
    const confirmation = page.getByRole('dialog', { name: '确认提交采购申请' })
    await confirmation.getByRole('button', { name: '提交采购申请' }).click()
    await expect(panel.getByText('任务详情 · 待采购审批')).toBeVisible()
  })

  test('断线后从事件游标续传同一任务', async ({ page }) => {
    await openAssistant(page)
    await sendMessage(page, '断线恢复测试')
    await expect(page.getByText('断线后已恢复任务回复')).toBeVisible()
  })

  test('阅读前文不被新回复拉回底部，可跳到最新并复制回复', async ({ page, context, request }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await openAssistant(page)
    const transcript = page.getByRole('region', { name: '对话记录' })
    const message = `长回复滚动测试 ${Date.now()}`
    await sendMessage(page, message)
    await expect(transcript.getByText('分段长回复', { exact: true })).toBeAttached()
    await expect(transcript.getByText('正在生成回复')).toBeVisible()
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
