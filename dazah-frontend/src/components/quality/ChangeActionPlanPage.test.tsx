/* @vitest-environment happy-dom */
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntdApp } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  fetchChangeActionPlans: vi.fn(),
  syncAll: vi.fn(),
  deletePlan: vi.fn(),
  permissions: vi.fn(() => ({ canDelete: true })),
}))
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/actions/quality-change', () => ({
  createChangeActionPlan: vi.fn(),
  deleteChangeActionPlan: mocks.deletePlan,
  syncChangeActionPlanToFeishu: vi.fn(),
  syncChangeActionPlansFromFeishu: mocks.syncAll,
  updateChangeActionPlan: vi.fn(),
}))
vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: mocks.permissions }))
vi.mock('@/lib/api/client/quality', () => ({
  fetchChangeActionPlans: mocks.fetchChangeActionPlans,
}))
vi.mock('./ChangeActionPlanTable', () => ({
  ChangeActionPlanTable: ({ onSyncAll, onDelete }: {
    onSyncAll: () => void
    onDelete?: (record: { id: string; project_name: string }) => void
  }) => (
    <>
      <button data-testid="sync-all" onClick={onSyncAll}>同步飞书</button>
      {onDelete && (
        <button data-testid="delete-plan" onClick={() => onDelete({ id: 'plan-id', project_name: '变更计划甲' })}>
          删除计划
        </button>
      )}
    </>
  ),
}))
vi.mock('./ChangeActionPlanEditModal', () => ({
  ChangeActionPlanEditModal: () => null,
}))
import { ChangeActionPlanPage } from './ChangeActionPlanPage'

let root: Root
let container: HTMLDivElement
let client: QueryClient

beforeEach(() => {
  mocks.fetchChangeActionPlans
    .mockReset()
    .mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 20 })
  mocks.syncAll.mockReset()
  mocks.deletePlan.mockReset()
  mocks.permissions.mockReturnValue({ canDelete: true })
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  client.clear()
  container.remove()
  document
    .querySelectorAll('.ant-message, .ant-modal-root')
    .forEach((el) => el.remove())
})

function renderPage(): void {
  act(() => {
    root.render(
      <QueryClientProvider client={client}>
        <AntdApp>
          <ChangeActionPlanPage />
        </AntdApp>
      </QueryClientProvider>,
    )
  })
}

async function clickSyncAll(): Promise<void> {
  const btn = document.querySelector('[data-testid="sync-all"]') as HTMLElement | null
  if (!btn) throw new Error('sync-all button not rendered')
  await act(async () => {
    btn.click()
  })
  await act(async () => {})
}

function bodyText(): string {
  // happy-dom 解析 antd SVG 会截断 DOM，先剥离 SVG 再取文本
  document.querySelectorAll('svg').forEach((el) => el.remove())
  return document.body.textContent || ''
}

it('报告本地已删和飞书待核对，并刷新变更计划', async () => {
  mocks.deletePlan.mockResolvedValue({
    ok: true,
    data: { success: true, feishu_status: 'unknown' },
  })
  renderPage()
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  await act(async () => container.querySelector<HTMLButtonElement>('[data-testid="delete-plan"]')?.click())
  expect(bodyText()).toContain('将从本地台账删除变更计划“变更计划甲”')
  expect(mocks.deletePlan).not.toHaveBeenCalled()
  const confirm = document.querySelector<HTMLButtonElement>('.ant-modal-confirm-btns .ant-btn-dangerous')
  expect(confirm).not.toBeNull()
  await act(async () => confirm?.click())
  expect(mocks.deletePlan).toHaveBeenCalledExactlyOnceWith('plan-id')
  expect(bodyText()).toContain('本地变更计划已删除，飞书删除结果待核对')
  expect(invalidate).toHaveBeenCalledExactlyOnceWith({ queryKey: ['quality-change-plan'] })
})

it('没有删除授权时隐藏变更计划删除入口', () => {
  mocks.permissions.mockReturnValue({ canDelete: false })
  renderPage()
  expect(container.querySelector('[data-testid="delete-plan"]')).toBeNull()
})

it('同步存在失败、待回写和旧快照时展示各自数量', async () => {
  mocks.syncAll.mockResolvedValue({ synced: 76, failed: 18, skipped_pending: 3, skipped_stale: 2 })
  renderPage()
  await act(async () => {})
  await clickSyncAll()
  const text = bodyText()
  expect(text).toContain('成功 76 条，失败 18 条')
  expect(text).toContain('保留本地待回写计划 3 条')
  expect(text).toContain('跳过未更新的快照 2 条')
  expect(text).not.toContain('已按最新结果回写系统')
})

it('同步全部成功时用成功提示并保留回写说明', async () => {
  mocks.syncAll.mockResolvedValue({ synced: 94, failed: 0 })
  renderPage()
  await act(async () => {})
  await clickSyncAll()
  const text = bodyText()
  expect(text).toContain('成功 94 条')
  expect(text).toContain('已按最新结果回写系统')
  expect(text).not.toContain('失败')
})
