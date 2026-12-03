/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  canAccess: true,
  message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({
    canAccess: mocks.canAccess,
    canQuery: mocks.canAccess,
    canOperate: false,
  }),
}))

vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  return { ...actual, message: mocks.message }
})

import { WorkPermitDetailView } from './WorkPermitDetailView'

const DETAIL = {
  id: 'p-1',
  permit_no: 'DH20261203-002',
  permit_type: 'DH',
  permit_type_label: '动火',
  status: 'approved',
  status_label: '已通过',
  applicant_unit: '安全部测试',
  work_unit: '检修班',
  content: '动火作业补焊砂眼',
  location: '管廊',
  planned_start: '2026-12-03 08:00',
  planned_end: '2026-12-03 17:00',
  created_at_miao: '2026-12-03T00:57:27.186Z',
  applicant_name: '田成',
  current_step: 2,
  steps: [
    {
      step_order: 1,
      step_name: '安全交底',
      approver_name: '王广来',
      sign_mode: 'user',
      status: 'approved',
      status_label: '已签署',
      comment: '同意',
      signed_at: '2026-12-03T01:02:13.099Z',
      signature_url: 'data:image/png;base64,AAAA',
    },
    {
      step_order: 2,
      step_name: '车间负责人',
      approver_name: '罗勇',
      sign_mode: 'user',
      status: 'pending',
      status_label: '待审批',
      comment: null,
      signed_at: null,
      signature_url: null,
    },
  ],
  guardian_name: '关海宁',
  form_data: {
    content: '动火作业补焊砂眼',
    handover_date: '',
    'handover.date': '2026-12-03',
    'handover.remark': '注意防火',
    'handover.items': JSON.stringify([
      { index: 0, result: 'done' },
      { index: 1, result: 'na' },
    ]),
    gasRows: JSON.stringify([
      {
        sampleTime: '2026-12-03 09:00',
        representativeGas: '可燃气体',
        analysisResult: '0',
        analystName: '赵六',
      },
    ]),
    'measure.processRisk.0.fill': '2',
    'measure.processRisk.6.signer': '王某',
  },
  risk_selected: [4, 8],
  measures: { processRisk: [0, 2], constructionRisk: [3] },
  gas_records: [],
  measure_signs: [
    {
      id: 'ms-1',
      section_key: 'processRisk',
      item_index: 6,
      label: '工艺技术人员签字',
      measure_text: '工艺技术人员确认条件签字',
      signer_kind: 'external',
      signer_name: '王某',
      cert_no: null,
      status: 'signed',
      signed_at: '2026-12-03T02:41:36.748Z',
      signature_url: 'data:image/png;base64,BBBB',
    },
  ],
  logs: [
    {
      action: 'approve',
      operator_id: 'u-1',
      detail: '节点「安全交底」通过',
      created_at: '2026-12-03T01:02:13.110Z',
    },
  ],
}

let root: Root | undefined

function flush(ms = 80) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function renderDetail(overrides: Record<string, unknown> = {}) {
  const container = document.body.appendChild(document.createElement('div'))
  await act(async () => {
    root = createRoot(container)
    root.render(
      <WorkPermitDetailView
        initialDetail={{ ...DETAIL, ...overrides } as never}
      />,
    )
  })
  await flush()
}

beforeEach(() => {
  vi.stubGlobal('URL', {
    createObjectURL: vi.fn(() => 'blob:mock'),
    revokeObjectURL: vi.fn(),
  })
})

afterEach(async () => {
  if (root) {
    await act(async () => {
      root!.unmount()
    })
    root = undefined
  }
  document.body.replaceChildren()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('作业票详情（妙搭只读）', () => {
  it('渲染基本信息、审批步骤与审批人姓名', async () => {
    await renderDetail()
    const text = document.body.textContent ?? ''
    expect(text).toContain('DH20261203-002')
    expect(text).toContain('动火')
    expect(text).toContain('已通过')
    expect(text).toContain('田成')
    expect(text).toContain('管廊')
    expect(text).toContain('关海宁')
    expect(text).toContain('安全交底')
    expect(text).toContain('王广来')
    expect(text).toContain('罗勇')
    expect(text).toContain('意见：同意')
  })

  it('展示手写签名图（步骤 + 措施签字）', async () => {
    await renderDetail()
    const images = Array.from(document.body.querySelectorAll('img'))
    const srcs = images.map((img) => img.getAttribute('src') ?? '')
    expect(srcs.some((src) => src.includes('AAAA'))).toBe(true)
    expect(srcs.some((src) => src.includes('BBBB'))).toBe(true)
  })

  it('渲染风险辨识、措施确认、交底与气体分析', async () => {
    await renderDetail()
    const text = document.body.textContent ?? ''
    expect(text).toContain('触电')
    expect(text).toContain('高处坠落')
    expect(text).toContain('工艺风险：已确认 2 项')
    expect(text).toContain('交底日期：2026-12-03')
    expect(text).toContain('第 1 条 已交底')
    expect(text).toContain('第 2 条 不适用')
    expect(text).toContain('可燃气体')
    expect(text).toContain('赵六')
    expect(text).toContain('王某')
    expect(text).toContain('节点「安全交底」通过')
  })

  it('下载 PDF：带页面键请求代理端点并触发保存', async () => {
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(new Blob([new Uint8Array([37, 80, 68, 70])]), {
          status: 200,
          headers: { 'Content-Type': 'application/pdf' },
        }),
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    await renderDetail()
    const button = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '').includes('下载PDF'))
    expect(button).toBeTruthy()
    await act(async () => {
      button!.click()
    })
    await flush(100)
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain('/api/v1/safety/work-permits/p-1/pdf')
    expect((init.headers as Record<string, string>)['X-Dazah-Page-Key']).toBe(
      'safety:ops-safety:work-permits',
    )
  })

  it('PDF 下载失败时提示后端消息', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          new Response(JSON.stringify({ message: '妙搭未授权 PDF 接口' }), {
            status: 503,
            headers: { 'Content-Type': 'application/json' },
          }),
        ),
      ),
    )
    await renderDetail()
    const button = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '').includes('下载PDF'))
    await act(async () => {
      button!.click()
    })
    await flush(100)
    expect(mocks.message.error).toHaveBeenCalledWith('妙搭未授权 PDF 接口')
  })
})