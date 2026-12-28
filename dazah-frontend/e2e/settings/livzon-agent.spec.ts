import { expect, test } from '@playwright/test'

async function selectAgentView(page: import('@playwright/test').Page, name: string) {
  const category = ['授权与确认'].includes(name) ? '身份与授权'
    : ['能力目录与策略', '调用链路与投递诊断'].includes(name) ? '能力与诊断' : '运行与接入'
  await page.getByRole('menuitem', { name: category, exact: true }).click()
  const button = page.getByRole('navigation', { name: 'Livzon Agent管理子导航' }).getByRole('button', { name, exact: true })
  await button.click()
  await expect(button).toHaveAttribute('aria-current', 'page')
}

test.describe('Livzon Agent 治理台', () => {
  async function openAgentGovernance(page: import('@playwright/test').Page) {
    await page.context().addCookies([{ name: 'auth_token', value: 'e2e-admin', url: 'http://127.0.0.1:3200' }])
    // The isolated frontend fixture has no Nginx; model its normal status endpoint.
    await page.route('**/__dazah_maintenance_status', route => route.fulfill({ status: 204 }))
    await page.goto('/settings')
    const agentTab = page.getByRole('link', { name: 'Livzon Agent管理', exact: true })
    await expect(agentTab).toBeVisible()
    await agentTab.click()
    await expect(agentTab).toHaveAttribute('aria-current', 'page')
  }

  test('系统设置按三类展示五个治理区域且默认进入运行总览', async ({ page }) => {
    await openAgentGovernance(page)

    await expect(page.getByRole('button', { name: '运行总览', exact: true })).toHaveAttribute('aria-current', 'page')
    for (const [category, views] of [
      ['运行与接入', ['运行总览', '模块能力接入']],
      ['身份与授权', ['授权与确认']],
      ['能力与诊断', ['能力目录与策略', '调用链路与投递诊断']],
    ] as const) {
      await page.getByRole('menuitem', { name: category, exact: true }).click()
      for (const name of views) await expect(page.getByRole('button', { name, exact: true })).toBeVisible()
    }
    await expect(page.getByRole('menuitem', { name: '记忆治理' })).toHaveCount(0)
    await expect(page.getByText('外部验收状态')).toHaveCount(0)
  })

  for (const appearance of ['light', 'dark']) {
    test(`运行总览移除悬浮入口设置且可打开助手（${appearance}）`, async ({ page }) => {
      await page.addInitScript((mode) => {
        localStorage.setItem('dazah-appearance', mode)
        localStorage.setItem('dazah.agent.floating-entry-visible', 'false')
      }, appearance)
      await openAgentGovernance(page)

      await expect(page.locator('html')).toHaveAttribute('data-theme', appearance)
      await expect(page.getByRole('button', { name: '运行总览', exact: true })).toHaveAttribute('aria-current', 'page')
      await expect(page.getByText('助手悬浮入口', { exact: true })).toHaveCount(0)
      await expect(page.getByRole('switch', { name: 'Livzon助手悬浮按钮' })).toHaveCount(0)

      await page.getByRole('button', { name: '智能助手', exact: true }).click()
      await expect(page.getByRole('textbox', { name: '中枢助手输入框' })).toBeVisible()
    })
  }

  test('从最近异常直接打开并查询调用链路', async ({ page }) => {
    await openAgentGovernance(page)

    await page.getByRole('button', { name: '查看最近失败链路' }).click()

    await expect(
      page.getByRole('button', { name: '调用链路与投递诊断', exact: true }),
    ).toHaveAttribute('aria-current', 'page')
    await expect(page.getByPlaceholder('输入调用链路编号或运行编号')).toHaveValue(
      '00000000-0000-0000-0000-000000000099',
    )
    await expect(page.getByText('飞书入站消息（正文已隐藏）')).toBeVisible()
    await expect(page.getByText(/能力发现 · search_agent_tools/)).toBeVisible()
    await expect(page.getByText(/审计收据 · docs \+update/)).toBeVisible()
    await expect(page.getByText('普通飞书对话不进入该队列')).toHaveCount(0)
  })

  test('飞书 Agent 已退出运行治理入口', async ({ page }) => {
    await openAgentGovernance(page)
    await expect(page.getByRole('button', { name: '飞书接入', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '重启飞书网关' })).toHaveCount(0)
    await expect(page.getByText('待确认', { exact: true })).toBeVisible()
    await selectAgentView(page, '授权与确认')
    await expect(page.getByText('业务确认记录', { exact: true })).toBeVisible()
  })

  test('调用链路查询展示跨渠道事件并导出脱敏诊断', async ({ page }) => {
    await openAgentGovernance(page)
    await selectAgentView(page, '调用链路与投递诊断')
    await page.getByPlaceholder('输入调用链路编号或运行编号').fill(
      '00000000-0000-0000-0000-000000000099',
    )
    await page.getByRole('button', { name: /^(?:search\s+)?查询$/ }).click()

    await expect(page.getByText('飞书入站消息（正文已隐藏）')).toBeVisible()
    await expect(page.getByText('会话事件').locator('..')).toContainText('2')
    const downloadPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出安全诊断' }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toContain('livzon-trace-')
  })
})
