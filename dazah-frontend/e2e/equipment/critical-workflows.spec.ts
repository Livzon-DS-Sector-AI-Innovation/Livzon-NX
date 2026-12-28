import { expect, test } from '@playwright/test'
import { openCriticalBusinessSession } from '../critical-business-session'

test('设备台账切换车间和刷新后保持当前台账及记录', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-reader')
  // 设备台账入口在左侧菜单，直达地址带 ?module=assets
  // 车间块由工作台渲染时读取的启用清单提供。
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page).toHaveURL(/workshop=201-1&module=assets$/)
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toBeVisible()
  await expect(page.getByRole('complementary', { name: '设备管理侧边栏' })).toBeVisible()
  await expect(page.getByTitle('切换到 201一车间')).toBeVisible()
  await page.getByTitle('切换到 201二车间（MC）').click()
  await expect(page).toHaveURL(/workshop=201-2-mc&module=assets$/)
  await expect(page.getByRole('row', { name: /二车间测试反应釜/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('row', { name: /二车间测试反应釜/ })).toBeVisible()
})

test('设备台账旧链接保留模块和筛选条件并打开 MC 台账', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-reader')
  await page.goto('/equipment?workshop=201-2&module=assets&tab=records')
  await expect(page).toHaveURL(/workshop=201-2-mc&module=assets&tab=records$/)
  await expect(page.getByRole('row', { name: /E2E-201-2-mc.*二车间测试反应釜/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toHaveCount(0)
})

test('客户端组件尚未接管时可使用车间链接切换首屏记录', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-reader')
  // The server's inline stream still renders. Hold back the client component bundles.
  await page.route('**/_next/static/**/*.js', (route) => route.abort())
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toBeVisible()
  const workshop = page.getByTitle('切换到 201二车间（MC）')
  await expect(workshop).toHaveAttribute('href', '/equipment?workshop=201-2-mc&module=assets')
  await workshop.press('Enter')
  await expect(page).toHaveURL(/workshop=201-2-mc&module=assets$/)
  await expect(page.getByRole('row', { name: /二车间测试反应釜/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toHaveCount(0)
})

test('手动访问无权车间时显示拒绝状态，不显示设备记录', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-reader')
  await page.goto('/equipment?workshop=203&module=assets')
  await expect(page.getByText('没有执行此操作的权限，请联系管理员', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: '返回平台', exact: true })).toBeVisible()
  await expect(page.getByRole('table')).toHaveCount(0)
})

test('设备统计接口暂不可用时台账仍显示该车间的设备', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-partial')
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page.getByRole('row', { name: /E2E-201-1.*一车间测试真空泵/ })).toBeVisible()
  await expect(page.getByRole('row', { name: /二车间测试反应釜/ })).toHaveCount(0)
})

test('成功空车间清单停止明细请求并显示空状态', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-registry-empty')
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page.getByRole('alert').filter({ hasText: '暂无启用车间' })).toBeVisible()
  await expect(page.getByTestId(/^workshop-block:/)).toHaveCount(0)
  await expect(page.getByRole('table')).toHaveCount(0)
  const probe = await context.request.get('/api/v1/equipment/__test/workshop-reads')
  expect((await probe.json()).data).toEqual({ registry: 1, ledgerWorkshops: [] })
})

for (const colorScheme of ['light', 'dark'] as const) {
  test(`${colorScheme} 外观下工作台可通过键盘重试车间清单`, async ({ context, page, baseURL }) => {
    await page.emulateMedia({ colorScheme })
    await page.setViewportSize({ width: colorScheme === 'dark' ? 820 : 1280, height: 850 })
    await openCriticalBusinessSession(context, baseURL, 'equipment-registry-retry')
    await page.goto('/equipment?workshop=201-1&module=assets')
    await expect(page.getByRole('alert').filter({ hasText: '暂时无法读取车间清单' })).toBeVisible()
    await expect(page.getByRole('table')).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const before = await context.request.get('/api/v1/equipment/__test/workshop-reads')
    expect((await before.json()).data).toEqual({ registry: 1, ledgerWorkshops: [] })
    const retry = page.getByRole('button', { name: '重新加载车间' })
    await retry.focus()
    await expect(retry).toBeFocused()
    await retry.press('Enter')
    await expect(page.getByTitle('切换到 恢复后的201一车间')).toBeVisible()
    await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toBeVisible()
    await expect(page).toHaveURL(/workshop=201-1&module=assets$/)
    const probe = await context.request.get('/api/v1/equipment/__test/workshop-reads')
    const { registry, ledgerWorkshops } = (await probe.json()).data
    expect(registry).toBe(2)
    expect(new Set(ledgerWorkshops)).toEqual(new Set(['201-1']))
  })
}

test('刷新后采用最新的启用车间并停止查询已停用车间的明细', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-registry-refresh')
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toBeVisible()
  const before = await context.request.get('/api/v1/equipment/__test/workshop-reads')
  const firstSnapshot = (await before.json()).data

  await page.reload()
  await expect(page.getByRole('alert').filter({ hasText: '该车间当前不可用' })).toBeVisible()
  await expect(page.getByRole('table')).toHaveCount(0)
  await expect(page.getByTestId('workshop-block:201-1')).toHaveCount(0)
  const afterReload = await context.request.get('/api/v1/equipment/__test/workshop-reads')
  expect((await afterReload.json()).data).toEqual({ registry: 2, ledgerWorkshops: firstSnapshot.ledgerWorkshops })
  await page.getByTitle('切换到 更新后的201二车间').click()
  await expect(page.getByRole('row', { name: /二车间测试反应釜/ })).toBeVisible()
  const probe = await context.request.get('/api/v1/equipment/__test/workshop-reads')
  const { registry, ledgerWorkshops } = (await probe.json()).data
  expect(registry).toBe(3)
  expect(new Set(ledgerWorkshops.slice(firstSnapshot.ledgerWorkshops.length))).toEqual(new Set(['201-2-mc']))
})

test('复用首屏预取并在筛选请求逆序返回时保留最新结果', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'equipment-ledger-probe')
  const readLog = async () => (await (await context.request.get('/api/v1/equipment/__test/ledger-reads')).json()).data
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toBeVisible()
  expect(await readLog()).toEqual({ ledger: [{ workshop: '201-1', keyword: null }], statistics: ['201-1'], completedFilters: [] })

  const filter = page.getByPlaceholder('搜索设备编号或名称')
  await filter.fill('旧筛选')
  await expect.poll(async () => (await readLog()).ledger.map((entry: {keyword: string}) => entry.keyword)).toContain('旧筛选')
  await filter.fill('新筛选')
  await filter.press('Enter')
  await expect(page.getByRole('row', { name: /新筛选设备/ })).toBeVisible()
  await expect.poll(async () => (await readLog()).completedFilters).toContain('旧筛选')
  await expect(page.getByRole('row', { name: /旧筛选设备/ })).toHaveCount(0)
  expect((await readLog()).ledger.map((entry: {keyword: string}) => entry.keyword)).toEqual([null, '旧筛选', '新筛选'])
  expect((await readLog()).statistics).toEqual(['201-1'])
})

test('统计失败显示不可用，键盘重试时保持已读取的设备台账', async ({ context, page, baseURL }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await page.setViewportSize({ width: 820, height: 850 })
  await openCriticalBusinessSession(context, baseURL, 'equipment-ledger-retry')
  await page.goto('/equipment?workshop=201-1&module=assets')
  await expect(page.getByRole('alert').filter({ hasText: '暂时无法读取设备统计' })).toBeVisible()
  await expect(page.getByRole('button', { name: /总数/ })).toHaveText(/总数\s*—/)
  await expect(page.getByRole('row', { name: /一车间测试真空泵/ })).toBeVisible()

  const retry = page.getByRole('button', { name: '重试统计' })
  await retry.focus()
  await expect(retry).toBeFocused()
  await retry.press('Enter')
  await expect(page.getByRole('button', { name: /总数/ })).toHaveText(/总数\s*7/)
  const log = (await (await context.request.get('/api/v1/equipment/__test/ledger-reads')).json()).data
  expect(log).toEqual({ ledger: [{ workshop: '201-1', keyword: null }], statistics: ['201-1', '201-1', '201-1'], completedFilters: [] })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})
