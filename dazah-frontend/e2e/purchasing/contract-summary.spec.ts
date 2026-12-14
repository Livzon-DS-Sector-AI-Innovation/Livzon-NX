import { expect, test } from '@playwright/test'

test.describe('采购合同汇总', () => {
  test('合同汇总是一张台账，不再分成生成记录页', async ({ context, page }) => {
    test.setTimeout(60_000)
    await context.addCookies([
      { name: 'auth_token', value: 'e2e-admin', url: 'http://127.0.0.1:3200' },
    ])

    await page.goto('/purchasing/contract-summary', {
      waitUntil: 'domcontentloaded',
    })

    await expect(page.getByRole('heading', { name: '合同汇总' })).toBeVisible()
    await expect(page.getByRole('tab', { name: '生成记录' })).toHaveCount(0)
    await expect(page.getByRole('columnheader', { name: '合同号' })).toBeVisible()
    await expect(page.getByRole('columnheader', { name: '合同名称' })).toBeVisible()
    await expect(page.getByRole('columnheader', { name: '签订人' })).toBeVisible()
  })
})
