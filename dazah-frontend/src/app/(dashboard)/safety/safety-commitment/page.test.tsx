import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getCommitmentToday: vi.fn(),
}))

vi.mock('@/actions/safety', () => ({
  getCommitmentToday: mocks.getCommitmentToday,
}))

const panelProps = vi.hoisted(() => ({ last: vi.fn() }))

vi.mock('@/components/safety', () => ({
  SafetyCommitmentPanel: (props: Record<string, unknown>) => {
    panelProps.last(props)
    return null
  },
}))

import SafetyCommitmentPage from './page'

const REPORT = {
  id: 'r-1',
  report_date: '2026-11-09',
  enterprise_status: { workshop_total: 6 },
  status: 'draft',
}

describe('安全承诺页装配', () => {
  it('加载成功时把当日日报传给面板', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 200,
      data: { report: REPORT, created_today: true },
    })
    await SafetyCommitmentPage().then((element) => renderToStaticMarkup(element))
    expect(mocks.getCommitmentToday).toHaveBeenCalledWith('safety:safety-commitment')
    expect(panelProps.last).toHaveBeenCalledWith({
      initialReport: REPORT,
      initialCreatedToday: true,
      initialError: null,
    })
  })

  it('加载失败时传错误提示给面板', async () => {
    mocks.getCommitmentToday.mockResolvedValue({ code: 500, message: '数据库不可用' })
    await SafetyCommitmentPage().then((element) => renderToStaticMarkup(element))
    expect(panelProps.last).toHaveBeenCalledWith({
      initialReport: null,
      initialCreatedToday: false,
      initialError: '数据库不可用',
    })
  })
})
