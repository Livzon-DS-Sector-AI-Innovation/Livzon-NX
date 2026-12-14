/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'

const actions = vi.hoisted(() => ({
  getBatches: vi.fn(), getMvFermentationDetails: vi.fn(), getStatinFermentationDetails: vi.fn(),
  getMvWorkbookSnapshot: vi.fn(), getLvWorkbookSnapshot: vi.fn(), saveMvWorkbookConnection: vi.fn(),
  setMvWorkbookSchedule: vi.fn(), syncMvWorkbook: vi.fn(), syncLvWorkbook: vi.fn(),
}))
const query = vi.hoisted(() => ({ value: '' }))
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(query.value) }))
vi.mock('@/actions/production', () => actions)
vi.mock('@/components/shared/ThemedSeriesChart', () => ({
  default: ({ option }: { option: { aria?: { label?: { description?: string } }; series?: { data: (number | null)[] }[] } }) => (
    <div role="img" aria-label={option.aria?.label?.description} data-points={JSON.stringify(option.series?.[0]?.data)} />
  ),
}))

import MevastatinPage from './page'

const BATCHES = [
  { id: 'b1', batch_no: 'BG-2026-01', product_name: '美伐他汀', product_code: 'BG', status: 'in_progress' },
]

describe('MevastatinPage', () => {
  let root: ReturnType<typeof createRoot>
  let container: HTMLElement
  beforeEach(() => {
    actions.getBatches.mockResolvedValue({ code: 200, message: 'success', data: BATCHES })
    actions.getStatinFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [] } })
    actions.getMvWorkbookSnapshot.mockResolvedValue({ code: 200, data: { url: '', app_id: '' } })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })
  afterEach(() => {
    act(() => root.unmount())
    useAuthStore.setState({ user: null })
    container?.remove()
    vi.clearAllMocks()
    query.value = ''
  })

  async function renderPage() {
    act(() => root.render(<App><MevastatinPage /></App>))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 60)) })
  }

  it('keeps the existing product registry for viewers without fermentation access', async () => {
    await renderPage()
    expect(actions.getBatches).toHaveBeenCalled()
    expect(actions.getMvFermentationDetails).not.toHaveBeenCalled()
    expect(container.textContent).toContain('美伐他汀')
  })

  it('opens a planned parent batch from a child URL and keeps actual and planned tank values separate', async () => {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    query.value = 'batch=MV-26002'
    actions.getMvFermentationDetails.mockResolvedValue({ code: 200, data: {
      batches: [{ batch_no: 'MV-26001/002', actual: null, members: [
        { batch_no: 'MV-26001', fermenter: '304B' }, { batch_no: 'MV-26002', fermenter: '304B' },
      ] }],
    } })
    actions.getMvWorkbookSnapshot.mockResolvedValue({ code: 200, data: {
      url: '', app_id: '', rows: [{ section: 'summary', batch: 'MV-26002', row: 5, values: { U: '301B' } }],
    } })
    await renderPage()
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('美伐他汀发酵详情 · MV-26001/002')
    expect(dialog?.textContent).toContain('304B')
    expect(dialog?.textContent).toContain('301B')
    expect(dialog?.textContent).toContain('待核对')
  })

  it('opens a batch found only in old archives and shows the archived tank changes', async () => {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    query.value = 'batch=MV-26004'
    actions.getMvFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [] } })
    const member = { batch_no: 'MV-26004', fermenter: '301B', planned_inoculation_date: '2026-02-02' }
    actions.getStatinFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [{
      batch_no: member.batch_no, actual: null, members: [member], plan_history: [
        { ...member, archive_id: 'new', archive_name: '换罐版.xls', archived_at: '2026-02-01T08:00:00Z' },
        { ...member, fermenter: '304B', archive_id: 'old', archive_name: '原计划.xls', archived_at: '2026-01-30T08:00:00Z' },
      ],
    }] } })
    await renderPage()
    expect(actions.getStatinFermentationDetails).toHaveBeenCalledWith('MV', { include_history: true, batch_no: 'MV-26004' })
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('美伐他汀发酵详情 · MV-26004')
    expect(dialog?.textContent).toContain('换罐版.xls')
    expect(dialog?.textContent).toContain('原计划.xls')
    expect(dialog?.textContent).toContain('304B')
  })

  it('opens a recorded group, keeps both child batches and shows the single measured total', async () => {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    const member = {
      fermenter: '305B', planned_inoculation_date: null, planned_transfer_date: '2026-12-01',
      transfer_tank: '301A', planned_discharge_date: '2026-12-03', discharge_tank: '301A', actual: null,
    }
    actions.getMvFermentationDetails.mockResolvedValue({
      code: 200, data: { archive_name: 'MV排产.xlsx', batches: [
        {
          batch_no: 'MV-26001/002',
          members: [{ ...member, batch_no: 'MV-26001' }, { ...member, batch_no: 'MV-26002' }],
          actual: { dump_date: '2026-12-04', dumped_at: null, inoculated_at: null, yield_kg: 186.8, remark: null },
        },
        { batch_no: 'MV-26003', members: [{ ...member, batch_no: 'MV-26003' }], actual: null },
      ] },
    })

    await renderPage()
    expect(container.textContent).toContain('MV排产.xlsx')
    expect(container.textContent).toContain('MV-26001/002')
    expect(container.textContent).not.toContain('MV-26003')
    const batchButton = [...container.querySelectorAll('button')].find(button => button.textContent === 'MV-26001/002')
    expect(batchButton).toBeDefined()
    act(() => batchButton?.click())
    await act(async () => {})
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('合并批实测总量（kg）')
    expect(dialog?.textContent).toContain('186.8')
    expect(dialog?.textContent).toContain('MV-26002')
    expect(dialog?.textContent).toContain('基础料统计')
  })

  it('renders real snapshot values on the matching batch curve and leaves missing samples empty', async () => {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    actions.getMvFermentationDetails.mockResolvedValue({
      code: 200,
      data: { archive_name: 'MV排产.xlsx', batches: [
        { batch_no: 'MV-26999', members: [], actual: { dump_date: '2026-12-04', yield_kg: 10 } },
      ] },
    })
    actions.getMvWorkbookSnapshot.mockResolvedValue({
      code: 200,
      data: {
        url: 'https://test.feishu.cn/sheets/Test', app_id: 'cli_test', version: 'saved',
        sheets: [{ section: 'air', title: '空气流量', url: 'https://test.feishu.cn/sheets/Test?sheet=Air', headers: [] }],
        rows: [
          { section: 'air', batch: 'MV-26999', row: 4, values: { J: '0', L: '12.5' }, formulas: {} },
          { section: 'air', batch: 'MV-26998', row: 5, values: { K: '7' }, formulas: {} },
        ],
      },
    })
    await renderPage()
    const batchButton = [...container.querySelectorAll('button')].find(button => button.textContent === 'MV-26999')
    expect(batchButton).toBeDefined()
    act(() => batchButton?.click())
    await act(async () => {})
    const processTab = [...document.querySelectorAll<HTMLElement>('[role="tab"]')].find(tab => tab.textContent === '过程记录')
    expect(processTab).toBeDefined()
    act(() => processTab?.click())
    await act(async () => {})
    const fermentation = document.querySelector('[role="img"][aria-label="发酵罐 空气流量实测曲线"]')
    expect(JSON.parse(fermentation?.getAttribute('data-points') ?? '[]').slice(0, 4))
      .toEqual([null, 0, null, 12.5])
  })

  it('opens the batch review without changing the existing process details', async () => {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    actions.getMvFermentationDetails.mockResolvedValue({ code: 200, data: { batches: [
      { batch_no: 'MV-26999', members: [], actual: { dump_date: '2026-12-04' } },
    ] } })
    actions.getMvWorkbookSnapshot.mockResolvedValue({ code: 200, data: { version: 'v1', integrity_revision: 0,
      url: 'https://test.feishu.cn/sheets/Test', app_id: 'cli_test',
      integrity_rules: { delay_days: 0, sheets: { summary: { required: true, max_rows: 0 } } },
      rows: [{ section: 'air', batch: 'MV-26999', row: 4, values: { J: '0' }, formulas: {} }],
      sheets: [{ section: 'air', title: '空气流量', url: 'https://test.feishu.cn/sheets/Test?sheet=Air', headers: [] }],
    } })
    await renderPage()
    expect(container.textContent).toContain('待补充 1')
    const review = [...container.querySelectorAll('button')].find(button => button.textContent === '待补充')
    expect(review).toBeDefined()
    await act(async () => review?.click())
    expect(document.body.textContent).toContain('MV-26999 · 数据核对')
    expect(document.body.textContent).toContain('缺工作表')
    const original = [...document.querySelectorAll('a')].find(a => a.href.endsWith('&range=A4'))
    expect(original).toBeDefined()
  })

  it('surfaces a failed fermentation request', async () => {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    actions.getMvFermentationDetails.mockResolvedValue({ code: 503, message: '来源暂不可用' })
    await renderPage()
    expect(container.textContent).toContain('来源暂不可用')
  })
})
