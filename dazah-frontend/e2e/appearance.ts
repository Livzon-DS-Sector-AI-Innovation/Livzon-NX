import { expect, type Page } from '@playwright/test'

export async function selectAppearance(page: Page, label: string) {
  const gear = page.getByRole('button', { name: '系统设置', exact: true })
  const menu = page.getByRole('button', { name: /菜单$/ }).filter({ hasText: '菜单' }).first()
  await expect(gear.or(menu).first()).toBeVisible()
  const openDrawer = !await gear.isVisible()
  if (openDrawer) await menu.click()
  await gear.click()
  const panel = page.getByRole('dialog', { name: '系统设置' }).filter({ hasText: '外观模式' })
  await panel.getByTitle(label, { exact: true }).click()
  await panel.getByRole('button', { name: '关闭' }).click()
  await expect(panel).toBeHidden()
  if (openDrawer) {
    await page.keyboard.press('Escape')
    await expect(menu).toHaveAttribute('aria-expanded', 'false')
    await expect(gear).toBeHidden()
  }
}
