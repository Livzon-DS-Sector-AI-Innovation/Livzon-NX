/* @vitest-environment happy-dom */

import { App, ConfigProvider, theme } from 'antd'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { reviewOffboardingFeishuWrite } from '@/actions/hr'
import type { OffboardingRecord } from '@/types/hr'
import OffboardingDetailDrawer from './OffboardingDetailDrawer'

vi.mock('@/actions/hr', () => ({ reviewOffboardingFeishuWrite: vi.fn() }))

it.each(['light', 'dark'])('shows the review reason in %s mode', async (appearance) => {
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  const record: OffboardingRecord = {
    id: 'review-record', employee_id: '', name: '台账样例', offboarding_type: '辞职',
    feishu_sync_state: 'review_required', feishu_sync_reason: 'legacy_intent',
  }
  const draw = (data: OffboardingRecord) => (
    <ConfigProvider theme={{ algorithm: appearance === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm }}>
      <OffboardingDetailDrawer open record={data} onClose={vi.fn()} />
    </ConfigProvider>
  )
  try {
    await act(async () => root.render(draw(record)))
    const status = () => document.querySelector('[role="dialog"]')?.textContent
    expect(status()).toContain('待核对')
    expect(status()).toContain('旧任务缺少待写字段')

    await act(async () => root.render(draw({
      ...record, feishu_sync_reason: 'field_changed',
    })))
    expect(status()).toContain('飞书字段已修改')

    await act(async () => root.render(draw({
      ...record, feishu_sync_state: 'synced', feishu_sync_reason: null,
    })))
    expect(status()).toContain('已同步')
    expect(status()).not.toContain('飞书字段已修改')
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})

it('requires a confirmation and sends the reviewed record version with cancellation', async () => {
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  const completed = vi.fn()
  const review = vi.mocked(reviewOffboardingFeishuWrite)
  review.mockResolvedValue({ ok: false, message: '待写任务已变化，请刷新台账后核对' })
  const record: OffboardingRecord = {
    id: 'review-record', employee_id: '', name: '台账样例', offboarding_type: '辞职',
    feishu_sync_state: 'review_required', feishu_sync_reason: 'legacy_intent',
    updated_at: '2026-02-03T01:04:05Z',
  }
  const render = (onReviewCompleted?: () => void) => (
    <App><OffboardingDetailDrawer open record={record} onClose={vi.fn()} onReviewCompleted={onReviewCompleted} /></App>
  )
  const button = (label: string) => Array.from(document.querySelectorAll('button')).find(
    (item) => item.textContent?.replace(/\s/g, '') === label,
  )
  try {
    await act(async () => root.render(render()))
    expect(button('取消待写任务')).toBeUndefined()
    await act(async () => root.render(render(completed)))
    expect(button('核对飞书当前值')).toBeUndefined()
    const cancel = button('取消待写任务')
    expect(cancel).toBeDefined()
    await act(async () => cancel?.click())
    expect(review).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('后续飞书拉取可更新该记录')
    const confirm = button('确认取消')
    expect(confirm).toBeDefined()
    await act(async () => confirm?.click())
    expect(review).toHaveBeenCalledWith(record.id, {
      decision: 'cancel', expected_updated_at: record.updated_at,
    })
    expect(document.body.textContent).toContain('待写任务已变化，请刷新台账后核对')
    expect(completed).toHaveBeenCalledOnce()
  } finally {
    await act(async () => root.unmount())
    container.remove()
    review.mockReset()
  }
})
