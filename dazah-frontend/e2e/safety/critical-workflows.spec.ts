import { expect, test } from '@playwright/test'
import { openCriticalBusinessSession } from '../critical-business-session'

const permitPath = '/safety/work-permits'
const detailPath = `${permitPath}/31000000-0000-4000-8000-000000000001`

test('只读台账展示妙搭镜像，可按状态筛选并发起外链', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'safety-reader')
  await page.goto(permitPath)
  await expect(page.getByRole('link', { name: 'DH-E2E-001' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'DH-E2E-002' })).toBeVisible()
  await expect(page.getByRole('button', { name: '新建作业票' })).toHaveCount(0)
  const launch = page.getByRole('link', { name: '发起作业票' })
  await expect(launch).toHaveAttribute('href', /\/permits\/new$/)
  await expect(launch).toHaveAttribute('target', '_blank')
  // 首次点击可能早于 hydration，重试直到筛选生效
  await expect(async () => {
    await page.getByText('审批中', { exact: true }).first().click()
    await expect(page.getByRole('link', { name: 'DH-E2E-001' })).toHaveCount(0, {
      timeout: 1500,
    })
  }).toPass({ timeout: 20000 })
  await expect(page.getByRole('link', { name: 'DH-E2E-002' })).toBeVisible()
})

test('只读详情展示审批步骤、签名与交底，无签批按钮', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'safety-reader')
  await page.goto(detailPath)
  await expect(page).toHaveURL(new RegExp(`${detailPath}$`))
  await expect(page.getByText('测试监护人')).toBeVisible()
  await expect(page.getByText('安全交底', { exact: true })).toBeVisible()
  await expect(page.getByText('测试审批人').first()).toBeVisible()
  await expect(page.getByText('交底日期：2026-12-03')).toBeVisible()
  await expect(page.getByText('节点「安全交底」通过')).toBeVisible()
  await expect(page.getByRole('button', { name: '下载 PDF' })).toBeVisible()
  await expect(page.getByRole('button', { name: /^同\s*意$/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^驳\s*回$/ })).toHaveCount(0)
})

test('证件到期汇总可筛选不同状态，查询账号不可导入或新建', async ({ context, page, baseURL }) => {
  await openCriticalBusinessSession(context, baseURL, 'safety-reader')
  await page.goto('/safety/work-certificates')
  const expiring = page.getByRole('row', { name: /E2E-CERT-001/ })
  const expired = page.getByRole('row', { name: /E2E-CERT-002/ })
  await expect(expiring).toBeVisible()
  await expect(expired).toBeVisible()
  await expect(async () => {
    await page.getByRole('button', { name: '30天内到期：1' }).click()
    await expect(expired).toHaveCount(0, { timeout: 1500 })
  }).toPass({ timeout: 20000 })
  await expect(expiring).toBeVisible()
  await expect(async () => {
    await page.getByRole('button', { name: '已过期：1' }).click()
    await expect(expiring).toHaveCount(0, { timeout: 1500 })
  }).toPass({ timeout: 20000 })
  await expect(expired).toBeVisible()
  await expect(page.getByRole('button', { name: /Excel 导入|新建证件/ })).toHaveCount(0)
})
