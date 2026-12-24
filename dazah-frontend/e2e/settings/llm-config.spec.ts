import { expect, test, type Page } from '@playwright/test'

async function openLLMSettings(page: Page) {
  await page.context().addCookies([{ name: 'auth_token', value: 'e2e-admin', url: 'http://127.0.0.1:3200' }])
  // The isolated frontend fixture has no Nginx; model its normal status endpoint.
  await page.route('**/__dazah_maintenance_status', route => route.fulfill({ status: 204 }))
  await page.goto('/settings?auth_token=e2e-admin')
  await page.waitForLoadState('networkidle')
  const llmTab = page.getByRole('link', { name: 'LLM 模型配置', exact: true })
  await expect(async () => {
    await llmTab.click()
    await expect(llmTab).toHaveAttribute('aria-current', 'page')
  }).toPass({ timeout: 15_000 })
  await expect(page.getByText('现有测试配置')).toBeVisible()
}

function rowFor(page: Page, name: string) {
  return page.getByRole('row').filter({ hasText: name })
}

test.describe('LLM 模型配置', () => {
  test.beforeEach(async ({ request }) => {
    const port = process.env.E2E_MOCK_API_PORT ?? 4100
    const reset = await request.post(`http://127.0.0.1:${port}/__test/llm-reset`)
    expect(reset.status()).toBe(204)
  })

  test('真实点击覆盖新建、探测、温度、激活、编辑和删除', async ({ page }) => {
    test.setTimeout(90_000)
    const browserErrors: string[] = []
    const failedResponses: string[] = []
    page.on('pageerror', (error) => browserErrors.push(error.message))
    page.on('console', (message) => {
      if (message.type() === 'error') browserErrors.push(message.text())
    })
    page.on('response', (response) => {
      if (response.status() >= 400) {
        failedResponses.push(`${response.status()} ${response.url()}`)
      }
    })

    await openLLMSettings(page)
    await expect(rowFor(page, '现有测试配置')).toContainText('模型默认')
    const binding = page.getByRole('region', { name: '业务模块模型配置' })
    await expect(binding.getByText('未绑定', { exact: true })).toBeVisible()
    await expect(binding.getByRole('button', { name: '保存绑定' })).toBeDisabled()

    await page.getByRole('button', { name: '新建配置' }).click()
    const createDialog = page.getByRole('dialog', { name: '新建 LLM 配置' })
    await expect(createDialog).toBeVisible()

    const activeSwitch = createDialog.getByRole('switch', { name: '激活状态' })
    const temperatureSwitch = createDialog.getByRole('switch', { name: '温度设置' })
    await expect(activeSwitch).toHaveAttribute('aria-checked', 'false')
    await expect(temperatureSwitch).toHaveAttribute('aria-checked', 'false')
    await expect(createDialog.getByRole('spinbutton', { name: '超时(秒)' })).toHaveValue('30')
    await expect(createDialog.getByLabel('Temperature')).toHaveCount(0)
    await expect(createDialog.getByLabel('API 密钥')).toHaveAttribute('type', 'password')
    await createDialog.getByRole('button', { name: '显示' }).click()
    await expect(createDialog.getByLabel('API 密钥')).toHaveAttribute('type', 'text')
    await createDialog.getByRole('button', { name: '隐藏' }).click()
    await createDialog.locator('.ant-modal-footer .ant-btn-default').click()
    await expect(createDialog).toBeHidden()
    await page.getByRole('button', { name: '新建配置' }).click()
    await expect(createDialog).toBeVisible()

    await createDialog.getByLabel('配置名称').fill('新建端到端配置')
    await createDialog.getByRole('button', { name: '测试 URL' }).click()
    await expect(createDialog.getByText('请输入 API 地址')).toBeVisible()
    await expect(createDialog.getByText('请输入 API 密钥')).toBeVisible()

    await createDialog.getByLabel('API 基础 URL').fill('https://fail.example/v1')
    await createDialog.getByLabel('API 密钥').fill('e2e-key')
    await createDialog.getByLabel('模型名称').fill('e2e-model')

    await createDialog.getByRole('button', { name: '测试 URL' }).click()
    await expect(page.getByText('模拟连通性失败')).toBeVisible()
    await expect(createDialog.getByLabel('配置名称')).toHaveValue('新建端到端配置')
    browserErrors.length = 0
    failedResponses.length = 0

    await createDialog.getByLabel('API 基础 URL').fill('https://llm.example/v1')
    await createDialog.getByRole('button', { name: '测试 URL' }).click()
    await expect(page.getByText('API URL 与密钥连通正常')).toBeVisible()
    await createDialog.getByRole('button', { name: '测试模型' }).click()
    await expect(page.getByText(/模型连通正常/)).toBeVisible()

    await temperatureSwitch.click()
    await expect(temperatureSwitch).toHaveAttribute('aria-checked', 'true')
    await createDialog.getByLabel('Temperature').fill('0.7')
    await createDialog.locator('.ant-modal-footer .ant-btn-primary').click()

    const createdRow = rowFor(page, '新建端到端配置')
    await expect(createdRow).toBeVisible()
    await expect(createdRow).toContainText('未激活')
    await expect(createdRow).toContainText('待检测')
    await expect(createdRow).toContainText('0.7')
    await expect(createdRow).toContainText('30')

    await createdRow.getByRole('button').nth(1).click()
    await expect(createdRow).toContainText('文本')
    await expect(createdRow).not.toContainText('待检测')

    await createdRow.getByRole('button').nth(2).click()
    const editCreatedDialog = page.getByRole('dialog', { name: '编辑 LLM 配置' })
    const editCreatedSwitch = editCreatedDialog.getByRole('switch', { name: '激活状态' })
    await expect(editCreatedSwitch).toHaveAttribute('aria-checked', 'false')
    await editCreatedSwitch.click()
    await editCreatedDialog.locator('.ant-modal-footer .ant-btn-primary').click()
    await expect(createdRow).toContainText('当前使用')

    await page.getByRole('button', { name: '测试连接' }).click()
    await expect(page.getByText('模型连接正常', { exact: true })).toBeVisible()

    const existingRow = rowFor(page, '现有测试配置')
    await existingRow.getByRole('button').nth(0).click()
    await expect(page.getByText('已切换全局模型，独立绑定保持不变', { exact: true })).toBeVisible()
    await expect(existingRow).toContainText('当前使用')
    await expect(createdRow).toContainText('未激活')
    await expect(binding.getByText('未绑定', { exact: true })).toBeVisible()

    const capabilityNotice = page.getByText('已重新检测模型能力', { exact: true })
    await expect(capabilityNotice).toHaveCount(0)
    await existingRow.getByRole('button').nth(0).click()
    await expect(capabilityNotice).toBeVisible()

    await existingRow.getByRole('button').nth(1).click()
    const editDialog = page.getByRole('dialog', { name: '编辑 LLM 配置' })
    const editActiveSwitch = editDialog.getByRole('switch', { name: '激活状态' })
    await expect(editActiveSwitch).toHaveAttribute('aria-checked', 'true')
    await editActiveSwitch.click()
    await editDialog.getByLabel('配置名称').fill('现有测试配置（已编辑）')
    await editDialog.locator('.ant-modal-footer .ant-btn-primary').click()
    await expect(rowFor(page, '现有测试配置（已编辑）')).toContainText('未激活')

    const editedRow = rowFor(page, '现有测试配置（已编辑）')
    await editedRow.getByRole('button').nth(3).click()
    const confirm = page.getByRole('tooltip').filter({ hasText: '确定删除此配置？' })
    await expect(confirm).toBeVisible()
    await confirm.locator('.ant-popconfirm-buttons .ant-btn-primary').click()
    await expect(rowFor(page, '现有测试配置（已编辑）')).toHaveCount(0)

    expect(browserErrors).toEqual([])
    expect(failedResponses).toEqual([])
  })
})
