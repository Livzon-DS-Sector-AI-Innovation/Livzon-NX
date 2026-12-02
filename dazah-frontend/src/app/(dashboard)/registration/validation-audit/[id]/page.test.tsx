import { beforeEach, expect, it, vi } from 'vitest'

const calls = vi.hoisted(() => ({
  detail: vi.fn(),
  notFound: vi.fn(() => { throw new Error('not found') }),
}))
vi.mock('next/navigation', () => ({ notFound: calls.notFound }))
vi.mock('@/actions/validation-audit', () => ({
  fetchValidationAuditDetailServer: calls.detail,
}))
vi.mock('@/components/registration/validation-audit', () => ({ ValidationAuditDetailClient: () => null }))

import ValidationAuditDetailPage from './page'

const task = { id: 'audit-1' }
const input = { params: Promise.resolve({ id: task.id }) }
const denied = '没有执行此操作的权限，请联系管理员'

beforeEach(() => {
  vi.resetAllMocks()
  calls.detail.mockResolvedValue({ ok: true, data: { data: { task, files: [], issues: [], report: null } } })
})

it('reports a denied detail read instead of displaying empty data', async () => {
  calls.detail.mockResolvedValue({ ok: false, message: denied })
  const page = await ValidationAuditDetailPage(input)
  expect(page.props).toMatchObject({ status: 'error', title: '无法加载审核详情', subTitle: denied })
  expect(calls.detail).toHaveBeenCalledExactlyOnceWith(task.id)
  expect(calls.notFound).not.toHaveBeenCalled()
})

it('uses notFound only for an absent task and accepts an absent report', async () => {
  calls.detail.mockResolvedValueOnce({ ok: true, data: null })
  await expect(ValidationAuditDetailPage(input)).rejects.toThrow('not found')

  const page = await ValidationAuditDetailPage(input)
  expect(page.props).toEqual({ task, initialFiles: [], initialIssues: [], initialReport: null })
})
