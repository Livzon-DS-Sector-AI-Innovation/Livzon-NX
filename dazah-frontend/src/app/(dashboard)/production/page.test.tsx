/* @vitest-environment happy-dom */

import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({
  getFermentationBoard: vi.fn(),
  getFlBoard: vi.fn(),
  markTankMaintenance: vi.fn(),
  removeTankMaintenance: vi.fn(),
  uploadScheduleExcel: vi.fn(),
  getScheduleExcelArchives: vi.fn(),
  getScheduleExcelArchive: vi.fn(),
  deleteScheduleExcelArchive: vi.fn(),
  getFermentationBatchActuals: vi.fn(),
  upsertFermentationBatchActual: vi.fn(),
  deleteFermentationBatchActual: vi.fn(),
  setFermentationMonthCapacity: vi.fn(),
  getPlans: vi.fn(),
  getProductionSummary: vi.fn(),
  getSalesPlanDetails: vi.fn(),
  getProductionLineStatus: vi.fn(),
  setProductionLineStatus: vi.fn(),
  getLineHaltEvents: vi.fn(),
  getProductionBoardPreferences: vi.fn(),
  saveProductionBoardPreferences: vi.fn(),
  getScheduleAnomalies: vi.fn(),
  createScheduleAnomaly: vi.fn(),
  updateScheduleAnomaly: vi.fn(),
  voidScheduleAnomaly: vi.fn(),
  getScheduleDailySummary: vi.fn(),
}))

vi.mock('@/actions/production', () => actions)

const routerMock = vi.hoisted(() => ({ push: vi.fn() }))
vi.mock('next/navigation', () => ({
  usePathname: () => location.pathname,
  useSearchParams: () => new URLSearchParams(location.search),
  useRouter: () => routerMock,
}))

// 捕获传给图表组件的 option：变更行覆盖率要求 tooltip formatter 等
// 交互回调在测试中真实执行，仅靠 JSON 快照覆盖不到
const chartCaptured = vi.hoisted(() => ({ options: [] as Array<Record<string, unknown>> }))

vi.mock('echarts-for-react/lib/core', async () => {
  // 纯 JSON 快照式的 mock 校验不了 option 合法性（曾放过 markLine 非法
  // 数据项式：单对象 coord/coord2，浏览器端 ECharts 直接抛错白屏），
  // 故 mock 内用真实 echarts SSR 渲染一遍，非法 option 让测试直接失败
  const echarts = await import('echarts/core')
  const { SVGRenderer } = await import('echarts/renderers')
  echarts.use([SVGRenderer])
  const validateOption = (option: unknown) => {
    if (option == null) return
    const chart = echarts.init(null, null, {
      renderer: 'svg',
      ssr: true,
      width: 800,
      height: 400,
    })
    try {
      chart.setOption(option as never)
    } finally {
      chart.dispose()
    }
  }
  return {
    default: ({ option }: { option?: unknown }) => {
      validateOption(option)
      chartCaptured.options.push(option as Record<string, unknown>)
      return createElement('pre', null, JSON.stringify(option ?? {}))
    },
  }
})


// 认证 store：默认管理员；工段矩阵使用页面实际数据范围。
const authStore = vi.hoisted(() => {
  const state = {
    user: {
      id: 'u-test',
      name: '测试用户',
      role: 'admin' as string,
      permissions: ['*'] as string[],
      page_permissions: [] as Array<{ page_key: string; permissions: Array<'access' | 'query' | 'operate'>; data_scope: { scope_type: string }; visible_sections?: string[] | null }>,
    },
  }
  return {
    state,
    useAuthStore: (selector: (s: typeof state) => unknown) => selector(state),
  }
})
vi.mock('@/stores/auth', () => authStore)

import ProductionHomePage from './page'
import { PageViewState } from '@/components/shared/PageViewState'
import { FA_EXTRACTION_PAGE_KEY, FA_FERMENTATION_PAGE_KEY } from '@/lib/production-workbench'

const faStageGrant = (page_key: string): typeof authStore.state.user.page_permissions[number] => ({
  page_key, permissions: ['access', 'query'], data_scope: { scope_type: 'all' },
})
import { useProductContextStore } from '@/stores/product-context'
import type { BoardBatch, BoardTank } from '@/types/production'

const BOARD = {
  now: '2026-09-08T12:00:00',
  period: { start: '2026-08-27', end: '2026-09-26', label: '8月27日～9月26日' },
  is_current_period: true,
  month_planned_capacity_kg: 930000,
  extract_finished_inbound_kg: null,
  kpis: {
    month_planned: 31,
    month_done_planned: 10,
    done_with_yield: 9,
    yield_pending: 1,
    month_done_yield_kg: 298531.0,
    running: 2,
    pending: 19,
    plan_capacity: null,
    contam_count: null,
    contam_rate: null,
    avg_yield_rate: null,
    utilization: null,
    avg_batch_yield: null,
    qualify_rate: null,
  },
  tanks: [
    {
      tank_no: '302A',
      status: 'running',
      batch_no: 'FA26234',
      inoculate_at: '2026-09-06T21:00:00',
      cultured_hours: 39,
      cycle_hours: 72,
      dump_at: '2026-09-09T10:00:00',
      note: '距放罐约 46h',
    },
    {
      tank_no: '303A',
      status: 'idle',
      batch_no: null,
      inoculate_at: null,
      cultured_hours: null,
      cycle_hours: 72,
      dump_at: null,
      note: '等待排产',
    },
    {
      tank_no: '304A',
      status: 'maintenance',
      batch_no: null,
      inoculate_at: null,
      cultured_hours: null,
      cycle_hours: 72,
      dump_at: null,
      note: '检修：滤芯更换',
    },
  ],
  recent: [
    {
      batch_no: 'FA26231',
      dump_date: '2026-09-06',
      tank_no: '303A',
      yield_kg: null,
      extract_kg: 88.0,
      batch_yield_rate: null,
      yield_rate: null,
      result: '计划放罐',
    },
  ],
  trend: null,
  dumped_batches: [
    { batch_no: 'FA26231', dump_date: '2026-09-08', dump_plan_at: '2026-09-08T10:00:00' },
    { batch_no: 'FA26230', dump_date: '2026-09-07', dump_plan_at: '2026-09-07T10:00:00' },
  ],
  extraction_ledger: [
    {
      batch_no: 'FA26233',
      dump_date: '2026-09-10',
      yield_kg: 32569.5,
      extract_kg: null,
    },
    {
      batch_no: 'FA26232',
      dump_date: '2026-09-09',
      yield_kg: 31058.32,
      extract_kg: 28100,
    },
  ],
  extraction: {
    ferment_total_kg: 298531.0,
    extract_total_kg: 265000.0,
    ferment_batches: 9,
    extract_batches: 8,
    rate_realtime: 88.8,
    rate_paired: 90.2,
  },
  alerts: [
    { level: 'info', text: '待接种批次 FA26235 今日 20:00 进种子罐（202A）' },
  ],
  maintenance: [],
}

function batchTank(tank_no: string, batch_no: string | null, status: BoardTank['status'] = 'running'): BoardTank {
  return {
    tank_no,
    status,
    batch_no,
    inoculate_at: null,
    cultured_hours: null,
    cycle_hours: null,
    dump_at: null,
    note: null,
  }
}

/** 看板按批号（批次实时状态）：后端给出时间线数据时的一个在途批 */
function boardBatch(overrides: Partial<BoardBatch> = {}): BoardBatch {
  return {
    batch_no: 'FA26234',
    group_id: null,
    steps: ['seed', 'ferment', 'dump'],
    stage: 'ferment',
    abandoned: false,
    abandon_reason: null,
    anomalies: [],
    seed: { tank_no: '201A', plan_at: '2026-09-06T21:00:00', actual_at: null },
    seed2: null,
    ferment: { tank_no: '302A', plan_at: '2026-09-06T21:00:00', actual_at: null },
    turn: null,
    dump: { tank_no: '302A', plan_at: '2026-09-09T10:00:00', actual_at: null },
    cultured_hours: 39,
    cycle_hours: 72,
    maintenance: null,
    action_tank_no: '302A',
    tank: batchTank('302A', 'FA26234'),
    confirm_batch_no: 'FA26234',
    actions: { confirm_inoculation: true, mark_maintenance: true, release_maintenance: false },
    ...overrides,
  }
}

describe('ProductionHomePage (fermentation board)', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    // Plan labels and board data use the same fixed September fixture month.
    vi.setSystemTime(new Date('2026-09-08T12:00:00'))
    authStore.state.user.role = 'admin'
    authStore.state.user.permissions = ['*']
    authStore.state.user.page_permissions = []
    actions.saveProductionBoardPreferences.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: BOARD,
    })
    // 看板偏好默认：与组件默认一致（不触发额外渲染分支）
    actions.getProductionBoardPreferences.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { avg_pilot_incl: true, avg_note: '含中试' },
    })
    // FL 视图默认空看板：未同步时不渲染批次表格（FL 分支用例自行覆盖数据态）
    actions.getFlBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        month: '2026-09',
        batch_prefix: 'FL-2609',
        is_current_month: true,
        period: {
          start: '2026-08-27',
          end: '2026-09-26',
          label: '8月27日～9月26日',
        },
        planned_kg: null,
        planned_batches: 0,
        inbound_batches: 0,
        inbound_kg: null,
        completion_rate: null,
        in_progress_count: 0,
        progress: {
          by_batches: { inbound: 0, in_progress: 0, not_started: 0 },
          by_kg: { completed_kg: null, planned_kg: null },
        },
        flow: [],
        month_batches: [],
        recent_completed: [],
        generated_at: '2026-09-22T08:00:00',
      },
    })
    // 生产计划默认无数据：提炼计划产量卡显示"待更新"占位
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [],
      meta: { total: 0 },
    })
    // 汇总视图：生产汇总默认空数据
    actions.getProductionSummary.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { rows: [], period: null },
    })
    // 产销计划卡：默认无销售计划数据
    actions.getSalesPlanDetails.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [],
      meta: { total: 0 },
    })
    // 产线停产状态：默认全部生产中
    actions.getProductionLineStatus.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { halted: [] },
    })
    actions.setProductionLineStatus.mockResolvedValue({
      code: 200,
      message: '已标记为停产中',
      data: { product_code: 'FA', halted: true },
    })
    actions.getLineHaltEvents.mockResolvedValue({ code: 200, data: { events: [] } })
    // 产线异常台账：默认空列表
    actions.getScheduleAnomalies.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [],
      meta: { page: 1, page_size: 20, total: 0 },
    })
    // 产品 Tab 复位为默认值，避免用例间状态串扰
    useProductContextStore.setState({ productCode: 'FA' })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    vi.clearAllMocks()
    window.localStorage.clear()
    vi.useRealTimers()
  })

  async function render() {
    act(() => {
      root.render(<App><ProductionHomePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
  }

  describe('概览入口与页面记忆', () => {
    afterEach(() => {
      sessionStorage.clear()
      history.replaceState(null, '', '/')
    })

    async function enter(path: string) {
      act(() => root.render(null))
      history.replaceState(null, '', path)
      await act(async () => {
        root.render(<App><PageViewState><ProductionHomePage /></PageViewState></App>)
      })
    }

    it('首次进入打开生产汇总，不请求单产品看板', async () => {
      await enter('/production')
      expect(container.textContent).toContain('生产汇总')
      expect(new URLSearchParams(location.search).get('product')).toBe('SUMMARY')
      expect(actions.getProductionSummary).toHaveBeenCalled()
      expect(actions.getFermentationBoard).not.toHaveBeenCalled()
    })

    it('保留上次选择的产品与月份，带产品的链接优先', async () => {
      await enter('/production?product=MC&month=2026-08')
      expect(container.textContent).toContain('霉酚酸生产线')
      await enter('/production')
      expect(container.textContent).toContain('霉酚酸生产线')
      expect(new URLSearchParams(location.search).get('month')).toBe('2026-08')
      await enter('/production?product=FA')
      expect(container.textContent).toContain('L-苯丙氨酸生产线')
      await act(async () => container.querySelector<HTMLElement>('[data-testid="nav-block:SUMMARY"]')?.click())
      await enter(location.href)
      expect(container.textContent).toContain('生产汇总')
    })
  })

  it('links to the selected product in the authorized insight workbench', async () => {
    useProductContextStore.setState({ productCode: 'MV' })
    await render()
    const link = container.querySelector<HTMLAnchorElement>('a[href^="/production/insights"]')
    expect(link && new URL(link.href).searchParams.get('scope')).toBe('103/MV')
  })

  it('renders the board header, kpis and tank table', async () => {
    await render()
    expect(actions.getFermentationBoard).toHaveBeenCalled()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('L-苯丙氨酸生产线')
    expect(text).toContain('生产周期 8月27日～9月26日')
    expect(text).toContain('本月计划批次')
    expect(text).toContain('31')
    expect(text).toContain('302A')
    expect(text).toContain('FA26234')
    expect(text).toContain('运行中')
    expect(text).toContain('检修维护')
    // KPI 精简：已完成卡两栏，右侧已完成产能；口径文字已删除
    expect(text).toContain('达成率 32%')
    expect(text).not.toContain('按计划放罐时间+2h口径')
    expect(text).toContain('已完成产能')
    expect(text).toContain('298,531.00 kg')
    // 产能达成率 = 已完成产能 / 计划产能（298531/930000 ≈ 32.1%），在右栏产能值下方
    expect(text).toContain('产能达成率 32.10%')
    expect(text).not.toContain('（298,531.00 kg/930,000 kg）')
    expect(text).not.toContain('染菌数｜染菌率')
    // 理论批次卡：一天一批，截至今天（随运行日期浮动）、已完成÷理论=设备利用率
    expect(text).toContain('理论批次')
    expect(text).toContain('设备利用率')
    expect(text).toMatch(/截至 \d{2}-\d{2} · 按排产计划/)
    expect(text).toContain('实际已放罐 9 ÷ 应放罐 10')
    expect(text).toMatch(/设备利用率\s*\n?\s*\d+(\.\d+)?%/)
    expect(text).not.toContain('当前运行批次')
    expect(text).not.toContain('待启动排产批次')
    // 产量达成率与上方产能一致，批数显示已录产量的 9 批。
    const gauge = container.querySelector('[role="progressbar"][aria-label="产量达成率"]')
    expect(gauge?.getAttribute('aria-valuetext')).toContain('32.1%')
    expect(container.querySelector('[data-testid="batch-seg-done"]')?.closest('li')?.textContent).toContain('9 批')
    expect(text).not.toContain('已放罐 10/31')
    expect(text).toContain('298,531.00 kg')
    // 右侧计划产能：未设置显示 --，有设置显示 kg
    expect(text).toContain('本月计划产能')
    expect(container.textContent || '').toContain('--')
    // 顶部按业务名称打开批次产量
    const historyBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.trim() === '批次产量',
    )
    expect(historyBtn).toBeTruthy()
  })

  it('renders the production chart card and empty hint', async () => {
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('单批产量')
    expect(text).toContain('暂无产量记录，可在右上角「批次产量」中录入')
  })

  it('林可保留批次产量但不提供不支持的飞书填报管理', async () => {
    useProductContextStore.setState({ productCode: 'LN' })
    actions.getFermentationBatchActuals.mockResolvedValue({ code: 200, data: [] })
    await render()
    expect(container.textContent).toContain('盐酸林可霉素生产线')
    const button = Array.from(container.querySelectorAll('button')).find(b => b.textContent?.trim() === '批次产量')
    await act(async () => button?.click())
    const drawer = document.querySelector('.ant-drawer')
    expect(drawer?.textContent).toContain('批次产量')
    expect(drawer?.textContent).not.toContain('产量填报管理')
  })

  it('opens the history drawer and lists batch actuals', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({
      code: 200,
      data: [
        {
          id: 'a-1',
          tank_no: '303A',
          batch_no: 'FA26231',
          dump_date: '2026-09-08',
          yield_kg: 100,
          remark: '染菌批',
        },
        // 确认移种预建的空记录：抽屉不渲染该行，下拉保留该批次（录入即覆盖）
        {
          id: 'a-blank',
          tank_no: '304A',
          batch_no: 'FA26230',
          dump_date: null,
          yield_kg: null,
          remark: null,
        },
      ],
    })
    // 下拉多一个倒罐复合批选项，验证置顶与「倒罐对」标注
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        dumped_batches: [
          { batch_no: 'MV-26087/088', dump_date: '2026-09-06', dump_plan_at: '2026-09-06T10:00:00' },
          ...BOARD.dumped_batches,
        ],
      },
    })
    await render()
    const historyBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.trim() === '批次产量',
    ) as HTMLElement
    await act(async () => {
      historyBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const drawerText = document.body.textContent || ''
    expect(document.querySelector('.ant-drawer-title')?.textContent).toBe('批次产量')
    expect(drawerText).toContain('产量填报管理')
    expect(drawerText).toContain('FA26231')
    // 抽屉表含罐号列
    expect(drawerText).toContain('罐号')
    // 列表展示备注
    expect(drawerText).toContain('染菌批')
    // 空记录行（FA26230）不再渲染
    const drawerRows = Array.from(
      document.body.querySelectorAll('.ant-drawer tbody tr'),
    )
    expect(
      drawerRows.find((r) => r.textContent?.includes('FA26230')),
    ).toBeUndefined()
    const addBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent?.includes('录入批次产量'),
    ) as HTMLElement | undefined
    expect(addBtn).toBeTruthy()
    await act(async () => {
      addBtn!.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(document.body.textContent || '').toContain('录入批次产量')

    // 批号下拉：倒罐复合批置顶；空记录批次保留（录入即覆盖）；
    // 已实质录入（有放罐日期/产量）的批次排除
    const selector = document.body.querySelector('.ant-modal .ant-select') as HTMLElement
    await act(async () => {
      selector.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 120))
    })
    const options = Array.from(
      document.body.querySelectorAll('.ant-select-item-option'),
    )
    expect(options[0]?.textContent).toContain('倒罐对 · MV-26087/088')
    const optionText = document.body.textContent || ''
    expect(optionText).toContain('FA26230（2026-09-07）')
    expect(optionText).not.toContain('FA26231（2026-09-08）')

    // 选中批次后自动带出排产放罐时刻（含默认 10:00 时分）
    const option = Array.from(document.body.querySelectorAll('.ant-select-item-option')).find(
      (o) => o.textContent?.includes('FA26230'),
    ) as HTMLElement
    await act(async () => {
      option.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const inputValues = Array.from(document.querySelectorAll('.ant-modal input')).map(
      (i) => (i as HTMLInputElement).value,
    )
    expect(inputValues).toContain('2026-09-07 10:00')
  })

  it('hides in-progress rows and tags yield-pending rows in the history drawer', async () => {
    // 确认移种预建的未放罐记录（全空）不再显示（从录入下拉补录）；
    // 已放罐未录产量的行保留并带「待录产量」标签
    actions.getFermentationBatchActuals.mockResolvedValue({
      code: 200,
      data: [
        {
          id: 'a-done',
          tank_no: '303A',
          batch_no: 'FA26231',
          dump_date: '2026-09-08',
          yield_kg: 100,
          remark: null,
        },
        {
          id: 'a-pending',
          tank_no: '302A',
          batch_no: 'FA26233',
          dump_date: '2026-09-09',
          yield_kg: null,
          remark: null,
        },
        {
          id: 'a-running',
          tank_no: '304A',
          batch_no: 'FA26235',
          dump_date: null,
          yield_kg: null,
          remark: null,
        },
      ],
    })
    await render()
    const historyBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.trim() === '批次产量',
    ) as HTMLElement
    await act(async () => {
      historyBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const drawerText = document.body.textContent || ''
    // 说明文字：未放罐批次走下拉补录的新指引
    expect(drawerText).toContain('从「录入批次产量」下拉选择补录')
    // 空记录行不再渲染（未放罐批次从下拉补录）
    const rows = Array.from(
      document.body.querySelectorAll('.ant-drawer tbody tr'),
    )
    const rowText = (batch: string) =>
      rows.find((r) => r.textContent?.includes(batch))?.textContent ?? ''
    expect(rowText('FA26235')).toBe('')
    expect(rowText('FA26233')).toContain('待录产量')
    // 已完成记录无状态标签
    expect(rowText('FA26231')).not.toContain('未放罐')
    expect(rowText('FA26231')).not.toContain('待录产量')
  })

  it('renders recent planned batches and the alert ticker', async () => {
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('最近完成批次')
    expect(text).toContain('FA26231')
    expect(text).toContain('待接种批次 FA26235')
  })

  function pendingBoard() {
    let finish: (value: unknown) => void = () => {}
    const request = new Promise((resolve) => { finish = resolve })
    actions.getFermentationBoard.mockReturnValueOnce(request)
    return finish
  }

  it('isolates the board while switching products and ignores a late response', async () => {
    await render()
    expect(container.textContent).toContain('待接种批次 FA26235')
    const finishLv = pendingBoard()
    await act(async () => useProductContextStore.setState({ productCode: 'LV' }))
    expect(actions.getFermentationBoard).toHaveBeenLastCalledWith(undefined, 'LV')
    expect(container.textContent).toContain('看板加载中')
    expect(container.textContent).not.toMatch(/FA2623|8月27日～9月26日|车间运行正常/)

    actions.getFermentationBoard.mockResolvedValueOnce({
      code: 200, data: null, message: '霉酚酸排产尚未上传',
    })
    await act(async () => useProductContextStore.setState({ productCode: 'MC' }))
    await act(async () => finishLv({ code: 200, data: null, message: '洛伐他汀排产尚未上传' }))
    expect(container.textContent).toContain('霉酚酸排产尚未上传')
    expect(container.textContent).not.toContain('洛伐他汀排产尚未上传')
  })

  it('isolates the board on a failed product switch and allows retry', async () => {
    await render()
    actions.getFermentationBoard.mockRejectedValueOnce(new Error('network down'))
    await act(async () => useProductContextStore.setState({ productCode: 'LV' }))
    expect(container.textContent).toContain('看板数据加载失败')
    expect(container.textContent).not.toMatch(/FA2623|8月27日～9月26日|车间运行正常/)
    actions.getFermentationBoard.mockResolvedValueOnce({
      code: 200, data: { ...BOARD, alerts: [{ level: 'info', text: '洛伐他汀最新播报' }] },
    })
    await act(async () => {
      Array.from(container.querySelectorAll('button')).find((b) => b.textContent === '立即刷新')?.click()
    })
    expect(container.textContent).toContain('洛伐他汀最新播报')
    expect(container.textContent).not.toContain('看板数据加载失败')
  })

  it('isolates the board from slower overlapping refreshes', async () => {
    const finish = pendingBoard()
    await render()
    await act(async () => {
      Array.from(container.querySelectorAll('button')).find((b) => b.textContent === '立即刷新')?.click()
    })
    expect(container.textContent).toContain('待接种批次 FA26235')
    await act(async () => finish({ code: 500, data: null, message: '旧请求失败' }))
    expect(container.textContent).not.toContain('旧请求失败')
  })

  function tankTableBatchCells(): string[] {
    const table = Array.from(document.body.querySelectorAll('table')).find((t) =>
      t.textContent?.includes('当前批次号'),
    )
    expect(table).toBeTruthy()
    return Array.from(table!.querySelectorAll('tbody tr')).map(
      (row) => row.querySelectorAll('td')[2]?.textContent ?? '',
    )
  }

  it('sorts tank rows by the batch number tail ascending', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        tanks: [
          {
            tank_no: '302A',
            status: 'running',
            batch_no: 'FA26234',
            inoculate_at: '2026-09-06T21:00:00',
            cultured_hours: 39,
            cycle_hours: 61,
            dump_at: '2026-09-11T10:00:00',
            note: '距放罐约 47h',
          },
          {
            tank_no: '303A',
            status: 'dumping',
            batch_no: 'FA26232',
            inoculate_at: '2026-09-06T21:00:00',
            cultured_hours: 61,
            cycle_hours: 61,
            dump_at: '2026-09-09T10:00:00',
            note: '放罐中（预计43min后结束）',
          },
          {
            tank_no: '304A',
            status: 'idle',
            batch_no: null,
            inoculate_at: null,
            cultured_hours: null,
            cycle_hours: null,
            dump_at: null,
            note: '等待排产',
          },
        ],
  recent: [
    {
      batch_no: 'FA26231',
      dump_date: '2026-09-08',
      tank_no: '303A',
      yield_kg: null,
      remark: null,
      yield_rate: null,
      result: '计划放罐',
    },
  ],
      },
    })
    await render()
    // 按移种时间排序：232/234 同移种时间(9/6 21:00)退回批号尾序 → 232 → 234；
    // 凑数的已放罐行（无移种时间）与无批号罐置末尾
    expect(tankTableBatchCells()).toEqual(['FA26232', 'FA26234', 'FA26231', '-'])
    // 已放罐行备注为固定完成话术
    const tankTable = Array.from(document.body.querySelectorAll('table')).find((t) =>
      t.textContent?.includes('当前批次号'),
    )
    expect(tankTable).toBeTruthy()
    const notes = Array.from(
      tankTable!.querySelectorAll('tbody tr td:nth-child(8)'),
    ).map((td) => td.textContent)
    // 已放罐行备注为固定完成话术
    expect(notes).toContain('该罐本批次放罐作业完成')
  })

  it('shows the backend hint when no archive covers today', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: '排产表未覆盖当前日期，请上传当前扎帐周期的排产 Excel',
      data: null,
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('排产表未覆盖当前日期')
  })

  it('shows a load failure hint when the board request rejects', async () => {
    actions.getFermentationBoard.mockRejectedValue(new Error('network down'))
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('看板数据加载失败')
  })

  it('shows the production-sales plan card in summary view', async () => {
    useProductContextStore.setState({ productCode: 'SUMMARY' })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('产销计划')
    expect(text).toContain('暂无销售计划数据，请先完成飞书同步设置并同步')
  })

  it('hides revoked product tabs and sales plan card', async () => {
    authStore.state.user.role = 'user'
    authStore.state.user.permissions = []
    authStore.state.user.page_permissions = [{ page_key: 'production:overview',
      permissions: ['access', 'query'], data_scope: { scope_type: 'all' },
      visible_sections: ['MC'] }]
    useProductContextStore.setState({ productCode: 'SUMMARY' })
    await render()
    expect(container.querySelector('[data-testid="nav-block:MC"]')).toBeTruthy()
    expect(container.querySelector('[data-testid="nav-block:FA"]')).toBeNull()
    expect(container.textContent).not.toContain('产销计划')
    expect(actions.getSalesPlanDetails).not.toHaveBeenCalled()
  })

  it('renders the FL batch-flow view instead of the fermentation board', async () => {
    actions.getFlBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        month: '2026-09',
        batch_prefix: 'FL-2609',
        is_current_month: true,
        period: {
          start: '2026-08-27',
          end: '2026-09-26',
          label: '8月27日～9月26日',
        },
        planned_kg: 7000,
        planned_batches: 3,
        inbound_batches: 8,
        inbound_kg: 15840,
        completion_rate: 226.29,
        in_progress_count: 1,
        progress: {
          by_batches: { inbound: 2, in_progress: 1, not_started: 0 },
          by_kg: { completed_kg: 15840, planned_kg: 7000 },
        },
        flow: [
          {
            batch_no: 'FL-2609003',
            seq: 3,
            order_date: '2026-09-21',
            pick_date: '2026-09-21',
            charge_date: '2026-09-21',
            charge_time: '8:00~10:00',
            mix_date: null,
            mix_time: null,
            spec: null,
            pack_date: null,
            pack_time: null,
            inspection_date: null,
            planned_inbound_date: '2026-09-22',
            actual_inbound_date: null,
            stage_key: 'charge',
            stage_label: '投料',
            state: 'confirm_pending',
            state_label: '待入库确认',
            source_table: '9月排产',
            elapsed_days: 1,
          },
        ],
        month_batches: [],
        recent_completed: [],
        generated_at: '2026-09-22T08:53:00',
      },
    })
    useProductContextStore.setState({ productCode: 'FL' })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    // FL 独立视图：标题 + 批次工序看板（入库确认为准）
    expect(text).toContain('2%氟苯尼考预混剂生产线')
    expect(text).toContain('工序流转实时状态')
    expect(text).toContain('FL-2609003')
    expect(text).toContain('待入库确认')
    expect(text).toContain('226.29%')
    expect(text).toContain('计划批次')
    // 来源角标存在
    expect(
      container.querySelectorAll('[data-testid="fl-source-mark"]').length,
    ).toBeGreaterThanOrEqual(6)
    // 发酵模块与排产存档告警全部不出现，也不拉发酵看板
    expect(text).not.toContain('发酵罐实时状态')
    expect(text).not.toContain('本月发酵进度')
    expect(text).not.toContain('排产 Excel')
    expect(actions.getFermentationBoard).not.toHaveBeenCalled()
    // 月份参数随运行日期浮动，仅断言按概览当月取数一次
    expect(actions.getFlBoard).toHaveBeenCalledTimes(1)
    // FL 无发酵产量历史入口
    const historyBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.trim() === '批次产量',
    )
    expect(historyBtn).toBeFalsy()
  })

  it('collapses the board into a halt placeholder when the line is halted', async () => {
    actions.getProductionLineStatus.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { halted: ['FA'] },
    })
    await render()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    // 占位态：整页显示停产提示，看板卡片收起（标题卡按设计保留）
    expect(text).toContain('该产品生产线停产中')
    expect(text).not.toContain('本月计划批次')
    expect(text).not.toContain('立即刷新')
    // 状态下拉显示停产中
    const select = container.querySelector('[data-testid="line-status-select"]')
    expect(select?.textContent).toContain('停产中')
  })

  it('keeps the halt confirm dialog closed by default with no stray countdown', async () => {
    await render()
    const bodyText = document.body.textContent || ''
    // 确认框默认关闭；未发起切换时不出现停产/恢复确认文案
    expect(bodyText).not.toContain('确认停产')
    expect(bodyText).not.toContain('确认恢复生产')
  })

  it('renders placeholder cards with plan yield when no archive covers the period', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: '排产表未覆盖当前日期，请上传当前扎帐周期的排产 Excel',
      data: null,
    })
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'p-1',
          workshop: '103发酵车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 790000,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
      ],
      meta: { total: 1 },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    // 无存档：后端提示降级为警示条，但卡片框架照常渲染
    expect(text).toContain('排产表未覆盖当前日期')
    expect(text).toContain('发酵本月计划批次')
    expect(text).toContain('提炼计划产量')
    expect(text).toContain('本月发酵进度')
    // 发酵侧数值走空值兜底（"--"），不再整页替换为空态
    expect(text).toContain('--')
    // 提炼计划产量卡照常出飞书计划数
    expect(text).toContain('790,000')
    expect(text).toContain('103发酵车间 L-苯丙氨酸')
    // 成品入库副文案提示先上传排产，而不是"数据源待接入"
    expect(text).toContain('上传排产后按周期统计')
    expect(text).not.toContain('数据源待接入')
  })

  it('shows unified-period inbound and plan rate on the uncovered skeleton', async () => {
    // 无排产存档的未覆盖骨架：发酵段空值兜底，提炼入库按统一扎帐周期返回
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: '尚未上传覆盖 2026-09-18 所在扎帐周期的排产 Excel',
      data: {
        covered: false,
        now: '2026-09-18T12:00:00',
        period: {
          start: '2026-08-27',
          end: '2026-09-26',
          label: '8月27日～9月26日',
        },
        kpis: null,
        is_current_period: true,
        month_planned_capacity_kg: null,
        extract_finished_inbound_kg: 7920,
        tanks: [],
        recent: [],
        trend: null,
        dumped_batches: [],
        extraction: null,
        alerts: [],
        maintenance: [],
      },
    })
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'p-ty',
          workshop: '102-2车间',
          product_name: 'L-色氨酸',
          plan_date: '2026-09-01',
          planned_yield: 60000,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
      ],
      meta: { total: 1 },
    })
    await render()
    // 切到 L-色氨酸 Tab（无排产存档的新产品，走统一周期兜底；
    // FL 氟苯尼考已改为独立批次工序视图，不再走该骨架）
    const tyTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === 'L-色氨酸',
    ) as HTMLElement
    expect(tyTab).toBeTruthy()
    await act(async () => {
      tyTab.click()
      await new Promise((r) => setTimeout(r, 150))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    // 未覆盖警示条保留，看板标题用全名
    expect(text).toContain('尚未上传覆盖 2026-09-18 所在扎帐周期的排产 Excel')
    expect(text).toContain('L-色氨酸生产线')
    // 提炼入库按统一扎帐周期出数，完成率 = 7920 ÷ 60000
    expect(text).toContain('7,920')
    expect(text).toContain('13.20%')
    expect(text).toContain('60,000')
    expect(text).not.toContain('上传排产后按周期统计')
    // 切回 FA，避免产品上下文泄漏到后续用例
    const faTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === 'L-苯丙氨酸',
    ) as HTMLElement
    await act(async () => {
      faTab.click()
      await new Promise((r) => setTimeout(r, 120))
    })
  })

  it('renders the uncovered skeleton without period when viewing a future month', async () => {
    // 切到未来扎帐周期且无排产（如洛伐 10 月）：骨架 period 为 null、
    // is_current_period=false，页面不得崩溃（曾因 board?.period.end 抛
    // TypeError 落入整页错误边界）
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: '尚未上传覆盖 2026-10-15 所在扎帐周期的排产 Excel',
      data: {
        covered: false,
        now: '2026-09-23T12:00:00',
        period: null,
        kpis: null,
        is_current_period: false,
        month_planned_capacity_kg: null,
        extract_finished_inbound_kg: null,
        tanks: [],
        recent: [],
        trend: null,
        dumped_batches: [],
        extraction: null,
        extraction_ledger: [],
        alerts: [],
        maintenance: [],
      },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('尚未上传覆盖 2026-10-15 所在扎帐周期的排产 Excel')
    // 历史回看兜底：无周期时"截至"标签留空而不是渲染出 undefined/NaN
    expect(text).not.toContain('undefined')
    expect(text).not.toContain('NaN')
  })

  it('hints to upload or mark halt when uncovered and running', async () => {
    // 未标停产：保留"尚未上传"提示并引导设置停产
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: '尚未上传覆盖 2026-10-15 所在扎帐周期的排产 Excel',
      data: {
        covered: false,
        now: '2026-09-23T12:00:00',
        period: null,
        kpis: null,
        is_current_period: false,
        month_planned_capacity_kg: null,
        extract_finished_inbound_kg: null,
        tanks: [],
        recent: [],
        trend: null,
        dumped_batches: [],
        extraction: null,
        extraction_ledger: [],
        alerts: [],
        maintenance: [],
      },
    })
    actions.getProductionLineStatus.mockResolvedValue({
      code: 200,
      data: { halted: [], latest_events: {} },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('尚未上传覆盖 2026-10-15 所在扎帐周期的排产 Excel')
    expect(text).toContain('如该产线实际已停产，可将产线状态标记为停产')
    expect(text).not.toContain('车间运行正常')
  })

  it('states the line is halted instead of asking for upload', async () => {
    // 已标停产：看板整块收起为停产占位，不再出现"尚未上传"提示
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: '尚未上传覆盖 2026-10-15 所在扎帐周期的排产 Excel',
      data: {
        covered: false,
        now: '2026-09-23T12:00:00',
        period: null,
        kpis: null,
        is_current_period: false,
        month_planned_capacity_kg: null,
        extract_finished_inbound_kg: null,
        tanks: [],
        recent: [],
        trend: null,
        dumped_batches: [],
        extraction: null,
        extraction_ledger: [],
        alerts: [],
        maintenance: [],
      },
    })
    actions.getProductionLineStatus.mockResolvedValue({
      code: 200,
      data: { halted: ['FA'], latest_events: {} },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('该产品生产线停产中')
    expect(text).not.toContain('尚未上传覆盖')
    expect(text).not.toContain('如该产线实际已停产')
  })

  it('opens the standalone halt history modal from the title card entry', async () => {
    actions.getLineHaltEvents.mockResolvedValue({
      code: 200,
      data: {
        events: [
          {
            product_code: 'FA',
            halted: true,
            reason: '检修',
            operator_name: '王五',
            created_at: '2026-09-23T09:00:00',
          },
          {
            product_code: 'FA',
            halted: false,
            reason: null,
            operator_name: '王五',
            created_at: '2026-09-20T15:00:00',
          },
        ],
      },
    })
    await render()
    const entry = container.querySelector(
      '[data-testid="halt-history-entry"]',
    ) as HTMLElement
    expect(entry).toBeTruthy()
    await act(async () => {
      entry.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('停产历史')
    expect(text).toContain('2026-09-23 09:00　停产 · 检修 · 王五')
    expect(text).toContain('2026-09-20 15:00　复产 · 王五')
    // 只读查看，不触发状态切换请求
    expect(actions.setProductionLineStatus).not.toHaveBeenCalled()
  })

  it.each([true, false])('opens the floating anomaly ledger and respects export permissions (admin=%s)', async (admin) => {
    if (!admin) {
      authStore.state.user.role = 'user'
      authStore.state.user.permissions = []
      authStore.state.user.page_permissions = [{
        page_key: 'production:overview', permissions: ['access', 'query', 'operate'],
        visible_sections: ['FA'], data_scope: { scope_type: 'all' },
      }, faStageGrant(FA_FERMENTATION_PAGE_KEY)]
    }
    await render()
    const entry = container.querySelector(
      '[data-testid="anomaly-ledger-entry"]',
    ) as HTMLElement
    expect(entry).toBeTruthy()
    expect(entry.textContent).toBe('异常台账')
    await act(async () => {
      entry.click()
      await new Promise((r) => setTimeout(r, 300))
    })
    // 悬浮大卡片：台账拉取当前产线异常，卡片标题/登记按钮/空态出现在弹层中
    expect(actions.getScheduleAnomalies).toHaveBeenCalledWith(
      expect.objectContaining({ product: 'FA', page: 1, page_size: 20 }),
    )
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('L-苯丙氨酸异常台账')
    expect(text).toContain('登记异常')
    expect(Boolean(document.querySelector('[data-testid="anomaly-ledger-export"]'))).toBe(admin)
    expect(text).toContain('当前筛选无异常记录')
    // 按钮文案保持不变（收起靠关闭弹层，不切换文案）
    expect(entry.textContent).toBe('异常台账')
  })

  it('re-fetches the anomaly ledger each time the floating card is reopened', async () => {
    // 回归：悬浮卡关闭后内容一直留着，重开看到的是上次打开时的旧列表
    await render()
    const entry = container.querySelector(
      '[data-testid="anomaly-ledger-entry"]',
    ) as HTMLElement
    await act(async () => {
      entry.click()
      await new Promise((r) => setTimeout(r, 300))
    })
    expect(actions.getScheduleAnomalies).toHaveBeenCalled()
    const card = Array.from(document.querySelectorAll('.ant-modal')).find((modal) =>
      modal.textContent?.includes('异常台账'),
    ) as HTMLElement | undefined
    expect(card).toBeTruthy()
    await act(async () => {
      ;(card!.querySelector('.ant-modal-close') as HTMLElement).click()
      await new Promise((r) => setTimeout(r, 150))
    })
    // happy-dom 不触发动画结束事件，且关闭动画靠定时器推进、耗时随页面大小浮动：
    // 分步等到动画进入"进行中"，再手动补发结束事件，关闭流程才走得完（内容被销毁）
    const leaving = () => document.querySelectorAll('.ant-modal.ant-zoom-leave-active')
    for (let attempt = 0; attempt < 10 && leaving().length === 0; attempt += 1) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    await act(async () => {
      leaving().forEach((node) => {
        node.dispatchEvent(new Event('animationend'))
        node.dispatchEvent(new Event('transitionend'))
      })
      await new Promise((r) => setTimeout(r, 300))
    })
    // 关闭后内容已销毁（不再残留上次的台账）
    expect((document.body.textContent || '').includes('登记异常')).toBe(false)

    actions.getScheduleAnomalies.mockClear()
    await act(async () => {
      entry.click()
      await new Promise((r) => setTimeout(r, 300))
    })
    // 重开时重新拉取当前产线的异常记录
    expect(actions.getScheduleAnomalies).toHaveBeenCalledWith(
      expect.objectContaining({ product: 'FA', page: 1, page_size: 20 }),
    )
  })

  it('keeps the selected month independent per product tab', async () => {
    // FA 切到 2026-03 后切 MC：MC 仍是当月；切回 FA 仍显示 2026-03——
    // 各视图（产品 Tab / 汇总）月份互不联动，会话内各自记忆
    actions.getFermentationBoard.mockImplementation(async (date?: string) => ({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        period: date
          ? { start: '2026-02-27', end: '2026-03-26', label: '2月27日～3月26日' }
          : BOARD.period,
        is_current_period: !date,
      },
    }))
    await render()
    const pickerInput = () =>
      document.querySelector('.ant-picker input') as HTMLInputElement
    // 在 FA 上通过键盘输入选 2026-03（面板在 jsdom 中不可交互，走输入回车路径）
    const nativeSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      'value',
    )?.set
    await act(async () => {
      pickerInput().focus()
      nativeSetter?.call(pickerInput(), '2026-03')
      pickerInput().dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 100))
    })
    await act(async () => {
      pickerInput().dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(pickerInput().value).toBe('2026-03')
    // 切到 MC：应显示当月（2026-09），不受 FA 的 2026-03 影响
    const mcTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === '霉酚酸',
    ) as HTMLElement
    await act(async () => {
      mcTab.click()
      await new Promise((r) => setTimeout(r, 150))
    })
    expect(pickerInput().value).toBe('2026-09')
    // 切回 FA：仍记住 2026-03
    const faTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === 'L-苯丙氨酸',
    ) as HTMLElement
    await act(async () => {
      faTab.click()
      await new Promise((r) => setTimeout(r, 150))
    })
    expect(pickerInput().value).toBe('2026-03')
    // 复位产品 Tab，避免影响后续用例
    await act(async () => {
      mcTab.click()
      await new Promise((r) => setTimeout(r, 120))
    })
  })

  it('shows and edits the month planned capacity', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { ...BOARD, month_planned_capacity_kg: 930000 },
    })
    actions.setFermentationMonthCapacity.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('930,000 kg')
    // 打开编辑弹窗并保存
    const editBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.getAttribute('title') === '设置本月计划产能',
    ) as HTMLElement
    expect(editBtn).toBeTruthy()
    await act(async () => {
      editBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const okBtn = Array.from(
      document.body.querySelectorAll('.ant-modal-footer button'),
    ).find((b) => b.classList.contains('ant-btn-primary')) as HTMLElement
    await act(async () => {
      okBtn.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.setFermentationMonthCapacity).toHaveBeenCalledWith(930000, 'FA')
  })

  it('marks a tank under maintenance and refreshes the board', async () => {
    actions.markTankMaintenance.mockResolvedValue({ code: 200, message: 'success', data: null })
    await render()
    const markBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('标记检修')) as HTMLElement | undefined
    expect(markBtn).toBeTruthy()
    await act(async () => { markBtn!.click(); await new Promise((r) => setTimeout(r, 80)) })
    // 未填写原因时先提示且不提交
    const emptyOk = Array.from(document.body.querySelectorAll('.ant-modal-footer button')).find((b) => b.classList.contains('ant-btn-primary')) as HTMLElement | undefined
    await act(async () => { emptyOk!.click(); await new Promise((r) => setTimeout(r, 80)) })
    expect(actions.markTankMaintenance).not.toHaveBeenCalled()
    const reasonInput = Array.from(document.body.querySelectorAll('input')).find((i) => (i as HTMLInputElement).placeholder?.includes('检修原因')) as HTMLInputElement | undefined
    expect(reasonInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
      setter?.call(reasonInput!, '滤芯更换')
      reasonInput!.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    const okBtn = Array.from(document.body.querySelectorAll('.ant-modal-footer button')).find((b) => b.classList.contains('ant-btn-primary')) as HTMLElement | undefined
    await act(async () => { okBtn!.click(); await new Promise((r) => setTimeout(r, 200)) })
    expect(actions.markTankMaintenance).toHaveBeenCalledWith('302A', '滤芯更换', null)
    expect(actions.getFermentationBoard).toHaveBeenCalledTimes(2)
    expect(document.body.textContent || '').toContain('302A 已标记检修')
  })

  it('releases a maintenance tank and refreshes the board', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        maintenance: [{ id: 'm-1', tank_no: '304A', reason: '滤芯更换', started_at: '2026-09-08T08:00:00' }],
      },
    })
    actions.removeTankMaintenance.mockResolvedValue({ code: 200, message: 'success', data: null })
    await render()
    const releaseBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('解除检修')) as HTMLElement | undefined
    expect(releaseBtn).toBeTruthy()
    await act(async () => { releaseBtn!.click(); await new Promise((r) => setTimeout(r, 200)) })
    expect(actions.removeTankMaintenance).toHaveBeenCalledWith('m-1')
    expect(actions.getFermentationBoard).toHaveBeenCalledTimes(2)
    expect(document.body.textContent || '').toContain('304A 已解除检修')
  })

  it.each([
    ['MV', 'mevastatin'],
    ['LV', 'lovastatin'],
  ] as const)('opens %s batches directly from the production overview', async (product, productPath) => {
    act(() => useProductContextStore.setState({ productCode: product }))
    const batchNo = `${product}-26089`
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      data: { ...BOARD, batch_timeline: true, batches: [boardBatch({ batch_no: batchNo })] },
    })
    await render()
    const path = `/production/batches/data/${productPath}`
    expect(container.querySelector(`a[href="${path}?batch=${batchNo}"]`)?.textContent).toBe(batchNo)
    expect(container.querySelector(`a[href="${path}"]`)?.textContent).toContain('发酵批次详情')
  })

  it('renders the per-batch output chart with average line', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        trend: { batches: ['FA26229', 'FA26230'], outputs: [31000, 30500] },
      },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('FA26229')
    expect(text).toContain('平均产量 30750.00 kg')
    // 含中试口径切换仅多拉（DR）需要：FA 视图不渲染切换按钮与后缀输入
    expect(container.querySelectorAll('.anticon-swap').length).toBe(0)
    expect(container.querySelectorAll('input[placeholder="标签后缀"]').length).toBe(0)
  })

  it('renders composite pair bracket for turned statin dumps', async () => {
    // 倒罐复合批：一条总量录入 → 后端展开为两根均摊柱 + 复合组信息，
    // 图上以横跨托架标注放罐大罐与合计总量
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        trend: {
          batches: ['MV-26063', 'MV-26069', 'MV-26070'],
          outputs: [800, 1200, 1200],
          composite_groups: [
            {
              batch_nos: ['MV-26069', 'MV-26070'],
              tank_no: '301A',
              total_kg: 2400,
            },
          ],
        },
      },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('MV-26069')
    expect(text).toContain('MV-26070')
    // 托架标注：大罐 + 合计总量
    expect(text).toContain('301A · 合计 2,400 kg')
    // 托架抬到柱顶上方半格（1200 → 1450，分度 500），两端短竖线落回柱顶
    expect(text).toContain('"coord":[1,1450]')
    expect(text).toContain('"coord":[1,1200]')
    // 平均线按均摊柱均值（(800+1200+1200)/3 ≈ 1066.67）
    expect(text).toContain('平均产量 1066.67 kg')
    // MV 无中试概念：不渲染含中试口径切换入口
    expect(container.querySelectorAll('.anticon-swap').length).toBe(0)
    // 悬浮提示：复合组子批追加两批合计与放罐大罐；普通批与空参数不追加
    const trendOption = [...chartCaptured.options]
      .reverse()
      .find(
        (o) =>
          typeof (o as { tooltip?: { formatter?: unknown } }).tooltip?.formatter ===
          'function',
      ) as
      | {
          tooltip: {
            formatter: (
              params: Array<{ name?: string; value?: number | string; marker?: string }>,
            ) => string
          }
        }
      | undefined
    expect(trendOption).toBeTruthy()
    const formatter = trendOption!.tooltip.formatter
    const grouped = formatter([{ name: 'MV-26069', value: 1200, marker: '●' }])
    expect(grouped).toContain('MV-26069：1200 kg')
    expect(grouped).toContain(
      '两批 MV-26069/MV-26070 合计 2,400 kg（301A 放罐，柱高为均摊值）',
    )
    const plain = formatter([{ name: 'MV-26063', value: 800 }])
    expect(plain).toContain('MV-26063：800 kg')
    expect(plain).not.toContain('两批')
    expect(formatter([])).toBe('')
  })

  it('loads per-user preferences and persists caliber changes', async () => {
    // 服务端记忆了该账户的偏好：不含中试口径 + 自定义后缀；
    // 口径切换入口仅 DR 视图渲染，测试切到多拉产线
    useProductContextStore.setState({ productCode: 'DR' })
    actions.getProductionBoardPreferences.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { avg_pilot_incl: false, avg_note: '大罐均值口径' },
    })
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        trend: {
          batches: ['DR-2617', 'DR-26035'],
          outputs: [100.5, 88.0],
          avg_yield_kg: 124.25,
          avg_yield_kg_excl_pilot: 94.25,
        },
      },
    })
    await render()
    const bodyText = () => (container.textContent || '') + (document.body.textContent || '')
    // 载入即应用：不含中试口径（无后缀、输入框隐藏），且不回写保存
    expect(bodyText()).toContain('平均产量 94.25 kg')
    expect(container.querySelectorAll('input[placeholder="标签后缀"]').length).toBe(0)
    expect(actions.saveProductionBoardPreferences).not.toHaveBeenCalled()
    // 切回含中试：防抖 600ms 后保存到账户偏好；CI 慢机事件循环可能
    // 拉长定时器触发，轮询等待保存调用而非固定时长等待
    const swapBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.querySelector('.anticon-swap'),
    ) as HTMLElement
    await act(async () => {
      swapBtn.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    for (
      let i = 0;
      i < 40 && actions.saveProductionBoardPreferences.mock.calls.length === 0;
      i++
    ) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    expect(actions.saveProductionBoardPreferences).toHaveBeenCalledWith({
      avg_pilot_incl: true,
      avg_note: '大罐均值口径',
    })
    // 应用含中试口径后，后缀用账户保存的文字
    expect(bodyText()).toContain('平均产量 124.25 kg（大罐均值口径）')
  })

  it('toggles the average caliber and edits the incl-pilot suffix note', async () => {
    // 口径切换入口仅 DR 视图渲染，测试切到多拉产线
    useProductContextStore.setState({ productCode: 'DR' })
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        trend: {
          batches: ['DR-2617', 'DR-26035'],
          outputs: [100.5, 88.0],
          avg_yield_kg: 124.25,
          avg_yield_kg_excl_pilot: 94.25,
        },
      },
    })
    await render()
    const bodyText = () => (container.textContent || '') + (document.body.textContent || '')
    // 默认含中试：标签带默认后缀，且提供可编辑后缀输入框
    expect(bodyText()).toContain('平均产量 124.25 kg（含中试）')
    const swapBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.querySelector('.anticon-swap'),
    ) as HTMLElement | undefined
    expect(swapBtn).toBeTruthy()
    // 切到不含中试：数值切换、无后缀、输入框隐藏
    await act(async () => { swapBtn!.click(); await new Promise((r) => setTimeout(r, 80)) })
    expect(bodyText()).toContain('平均产量 94.25 kg')
    expect(container.querySelectorAll('input[placeholder="标签后缀"]').length).toBe(0)
    // 切回含中试：输入框恢复，后缀文字可修改
    const swapBack = Array.from(container.querySelectorAll('button')).find((b) =>
      b.querySelector('.anticon-swap'),
    ) as HTMLElement
    await act(async () => { swapBack.click(); await new Promise((r) => setTimeout(r, 80)) })
    const noteInput = container.querySelector('input[placeholder="标签后缀"]') as HTMLInputElement
    expect(noteInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
      setter?.call(noteInput, '试验批摊入')
      noteInput.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(bodyText()).toContain('平均产量 124.25 kg（试验批摊入）')
    // 清空后缀：标签回到无后缀
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
      setter?.call(noteInput, '')
      noteInput.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(bodyText()).toContain('平均产量 124.25 kg')
    expect(bodyText()).not.toContain('（试验批摊入）')
  })

  async function openHistoryDrawer() {
    const historyBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.trim() === '批次产量',
    ) as HTMLElement
    await act(async () => {
      historyBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
  }

  function modalOkBtn(): HTMLElement {
    const btn = Array.from(
      document.body.querySelectorAll('.ant-modal-footer button'),
    ).find((b) => b.classList.contains('ant-btn-primary')) as HTMLElement | undefined
    expect(btn).toBeTruthy()
    return btn!
  }

  function modalCancelBtn(): HTMLElement {
    const btn = Array.from(
      document.body.querySelectorAll('.ant-modal-footer button'),
    ).find((b) => (b.textContent || '').replace(/\s/g, '') === '取消') as HTMLElement | undefined
    expect(btn).toBeTruthy()
    return btn!
  }

  it('records a batch actual from the dumped list and refreshes', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({ code: 200, data: [] })
    actions.upsertFermentationBatchActual.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    await render()
    await openHistoryDrawer()
    const addBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent?.includes('录入批次产量'),
    ) as HTMLElement
    await act(async () => {
      addBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 未选批次时先提示且不提交
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(actions.upsertFermentationBatchActual).not.toHaveBeenCalled()
    expect(document.body.textContent || '').toContain('请填写批次号')
    // 选择已放罐批次（自动带出计划放罐日期）后保存
    const selector = document.body.querySelector('.ant-modal .ant-select') as HTMLElement
    await act(async () => {
      selector.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 120))
    })
    const option = Array.from(document.body.querySelectorAll('.ant-select-item-option')).find(
      (o) => o.textContent?.includes('FA26230'),
    ) as HTMLElement
    await act(async () => {
      option.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.upsertFermentationBatchActual).toHaveBeenCalledWith(
      {
        batch_no: 'FA26230',
        expected_version: 'new',
        // 单一「放罐时间」控件：选批次默认带出排产放罐时刻，未改动直接保存
        dump_date: '2026-09-07',
        dumped_at: '2026-09-07T10:00:00',
        yield_kg: null,
        remark: null,
      },
      'FA',
    )
    expect(document.body.textContent || '').toContain('已保存批次产量')
  })

  it('edits an existing batch actual', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({
      code: 200,
      data: [
        {
          id: 'a-1',
          batch_no: 'FA26231',
          version: 'a-1@revision',
          dump_date: '2026-09-08',
          dumped_at: '2026-09-08T09:30:00',
          yield_kg: 100,
          remark: '染菌批',
        },
      ],
    })
    actions.upsertFermentationBatchActual.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    await render()
    await openHistoryDrawer()
    const editBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent === '编辑',
    ) as HTMLElement
    await act(async () => {
      editBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(document.body.textContent || '').toContain('编辑批次产量：FA26231')
    // 修改放罐产量与备注
    const yieldInput = Array.from(document.body.querySelectorAll('.ant-modal input')).find(
      (i) => (i as HTMLInputElement).placeholder?.includes('放罐产量'),
    ) as HTMLInputElement
    const textarea = document.body.querySelector('.ant-modal textarea') as HTMLTextAreaElement
    await act(async () => {
      const inputSetter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        'value',
      )?.set
      inputSetter?.call(yieldInput, '105')
      yieldInput.dispatchEvent(new Event('input', { bubbles: true }))
      const textSetter = Object.getOwnPropertyDescriptor(
        window.HTMLTextAreaElement.prototype,
        'value',
      )?.set
      textSetter?.call(textarea, '复检合格')
      textarea.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.upsertFermentationBatchActual).toHaveBeenCalledWith(
      expect.objectContaining({
        batch_no: 'FA26231',
        expected_version: 'a-1@revision',
        yield_kg: 105,
        remark: '复检合格',
        // 放罐时间回填原实际时刻，未改动原样保存
        dump_date: '2026-09-08',
        dumped_at: '2026-09-08T09:30:00',
      }),
      'FA',
    )
  })

  it('deletes a batch actual after confirmation', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({
      code: 200,
      data: [
        { id: 'a-1', batch_no: 'FA26231', dump_date: '2026-09-08', yield_kg: 100, remark: null },
      ],
    })
    actions.deleteFermentationBatchActual.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    await render()
    await openHistoryDrawer()
    const delBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent === '删除',
    ) as HTMLElement
    await act(async () => {
      delBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const confirmBtn = Array.from(
      document.body.querySelectorAll('.ant-modal[role="dialog"] button'),
    ).find((b) => (b.textContent || '').replace(/\s/g, '') === '删除') as HTMLElement
    expect(confirmBtn).toBeTruthy()
    await act(async () => {
      confirmBtn.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.deleteFermentationBatchActual).toHaveBeenCalledWith('a-1')
    expect(document.body.textContent || '').toContain('已删除批次产量记录')
  })

  it('shows error hints when the actuals list fails', async () => {
    actions.getFermentationBatchActuals
      .mockResolvedValueOnce({ code: 500, message: '服务不可用' })
      .mockRejectedValueOnce(new Error('network down'))
    await render()
    const historyBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.trim() === '批次产量',
    ) as HTMLElement
    await act(async () => {
      historyBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 非 200：展示后端 message
    expect(document.body.textContent || '').toContain('服务不可用')
    // 再次打开：请求直接抛错走兜底提示
    await act(async () => {
      historyBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(document.body.textContent || '').toContain('批次产量加载失败')
    expect(actions.getFermentationBatchActuals).toHaveBeenCalledTimes(2)
  })

  it('shows backend messages when save or delete fails', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({
      code: 200,
      data: [
        { id: 'a-2', batch_no: 'FA26230', dump_date: '2026-09-07', yield_kg: 200, remark: null },
      ],
    })
    actions.upsertFermentationBatchActual.mockResolvedValue({
      code: 500,
      message: '批次号不存在',
    })
    actions.deleteFermentationBatchActual.mockResolvedValue({
      code: 500,
      message: '记录已被删除',
    })
    await render()
    await openHistoryDrawer()
    const addBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent?.includes('录入批次产量'),
    ) as HTMLElement
    await act(async () => {
      addBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const selector = document.body.querySelector('.ant-modal .ant-select') as HTMLElement
    await act(async () => {
      selector.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 120))
    })
    const option = Array.from(document.body.querySelectorAll('.ant-select-item-option')).find(
      (o) => o.textContent?.includes('FA26231'),
    ) as HTMLElement
    await act(async () => {
      option.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(document.body.textContent || '').toContain('批次号不存在')
    // 取消录入弹窗后，从列表删除走失败分支
    await act(async () => {
      modalCancelBtn().click()
      await new Promise((r) => setTimeout(r, 250))
    })
    const delBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent === '删除',
    ) as HTMLElement
    expect(delBtn).toBeTruthy()
    await act(async () => {
      delBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const confirmBtn = Array.from(
      document.body.querySelectorAll('.ant-modal[role="dialog"] button'),
    ).find((b) => (b.textContent || '').replace(/\s/g, '') === '删除') as HTMLElement
    expect(confirmBtn).toBeTruthy()
    await act(async () => {
      confirmBtn.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.deleteFermentationBatchActual).toHaveBeenCalledWith('a-2')
    expect(document.body.textContent || '').toContain('记录已被删除')
  })

  it('shows an error when the capacity save fails', async () => {
    actions.setFermentationMonthCapacity.mockResolvedValue({
      code: 500,
      message: '排产表未覆盖当前日期',
    })
    await render()
    const editBtn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.getAttribute('title') === '设置本月计划产能',
    ) as HTMLElement
    await act(async () => {
      editBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(document.body.textContent || '').toContain('排产表未覆盖当前日期')
  })

  it('falls back to empty plan rows when the plan fetch fails', async () => {
    actions.getPlans.mockRejectedValue(new Error('plan service down'))
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('月生产计划待更新')
  })

  it('persists the selected plan row per month into local storage', async () => {
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'pl-1',
          workshop: '203车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 100,
          unit: 'KG',
          actual_completion: 0,
          completion_rate: 0,
          safety_status: '',
          quality_status: '',
          remarks: '',
          source: 'feishu',
        },
        {
          id: 'pl-2',
          workshop: '103发酵车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 200,
          unit: 'KG',
          actual_completion: 0,
          completion_rate: 0,
          safety_status: '',
          quality_status: '',
          remarks: '',
          source: 'feishu',
        },
      ],
    })
    await render()
    // antd v6：选择面为 .ant-select-content，对 Select 根元素派发 mousedown 打开
    const trigger = container.querySelector('.plan-product-select') as HTMLElement
    expect(trigger).toBeTruthy()
    await act(async () => {
      trigger.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 120))
    })
    const dropdown = document.body.querySelector(
      '.ant-select-dropdown:not(.ant-select-dropdown-hidden)',
    ) as HTMLElement
    expect(dropdown).toBeTruthy()
    const option = Array.from(
      dropdown.querySelectorAll('.ant-select-item-option'),
    ).find((o) => o.textContent?.includes('103发酵车间')) as HTMLElement
    expect(option).toBeTruthy()
    await act(async () => {
      option.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      option.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const raw = window.localStorage.getItem('dazah.production.plan-card.selection')
    expect(raw).toBeTruthy()
    const store = JSON.parse(raw || '{}') as Record<string, string>
    const values = Object.values(store)
    expect(values).toContain('103发酵车间|L-苯丙氨酸')
  })

  it('picks a dump date manually in the actual modal', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({ code: 200, data: [] })
    actions.upsertFermentationBatchActual.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    await render()
    await openHistoryDrawer()
    const addBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent?.includes('录入批次产量'),
    ) as HTMLElement
    await act(async () => {
      addBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const selector = document.body.querySelector('.ant-modal .ant-select') as HTMLElement
    await act(async () => {
      selector.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 120))
    })
    const option = Array.from(document.body.querySelectorAll('.ant-select-item-option')).find(
      (o) => o.textContent?.includes('FA26230'),
    ) as HTMLElement
    await act(async () => {
      option.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 手动打开放罐时间面板并改选 9 日（时刻保留默认带出的 10:00）
    const dateInput = Array.from(document.body.querySelectorAll('.ant-modal input')).find(
      (i) => (i as HTMLInputElement).placeholder?.includes('放罐时间'),
    ) as HTMLElement
    // antd：mousedown 需落在 .ant-picker 根元素上才会打开面板
    const pickerRoot = dateInput.closest('.ant-picker') as HTMLElement
    expect(pickerRoot).toBeTruthy()
    await act(async () => {
      dateInput.focus()
      pickerRoot.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      pickerRoot.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const targetCell = Array.from(
      document.body.querySelectorAll('.ant-picker-cell'),
    ).find((c) => c.getAttribute('title') === '2026-09-09') as HTMLElement | undefined
    expect(targetCell).toBeTruthy()
    await act(async () => {
      ;(targetCell!.querySelector('.ant-picker-cell-inner') as HTMLElement | null)?.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 带 showTime 的面板点日期仅选中，需点「确定」应用（时刻保留默认 10:00）
    const okCellBtn = document.body.querySelector(
      '.ant-picker-dropdown .ant-picker-ok button',
    ) as HTMLElement | null
    expect(okCellBtn).toBeTruthy()
    await act(async () => {
      okCellBtn!.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.upsertFermentationBatchActual).toHaveBeenCalledWith(
      expect.objectContaining({
        dump_date: '2026-09-09',
        dumped_at: '2026-09-09T10:00:00',
      }),
      'FA',
    )
  })

  it('switches a line to halted after the confirm countdown', async () => {
    actions.setProductionLineStatus.mockResolvedValue({
      code: 200,
      message: '已标记为停产中',
      data: null,
    })
    await render()
    // 当前产品 MC 的运行/停产切换器（Select）
    const trigger = container.querySelector(
      '[data-testid="line-status-select"]',
    ) as HTMLElement
    expect(trigger).toBeTruthy()
    // 假定时器需在弹窗挂载前接管，倒计时链才会被确定性推进
    vi.useFakeTimers()
    await act(async () => {
      trigger.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await vi.advanceTimersByTimeAsync(120)
    })
    const haltOption = Array.from(
      document.body.querySelectorAll(
        '.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option',
      ),
    ).find((o) => o.textContent?.includes('停产')) as HTMLElement | undefined
    expect(haltOption).toBeTruthy()
    await act(async () => {
      haltOption!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      haltOption!.click()
      await vi.advanceTimersByTimeAsync(120)
    })
    // 确认弹窗：倒计时期间确认按钮禁用
    expect(document.body.textContent || '').toContain('确认（')
    const okBtn = () =>
      Array.from(
        document.body.querySelectorAll('.ant-modal .ant-btn-primary'),
      ).find((b) => !b.hasAttribute('disabled')) as HTMLElement | undefined
    expect(okBtn()).toBeUndefined()
    // 倒计时期间先填原因（必填：不填不能确认）
    const reasonInput = document.body.querySelector(
      '[data-testid="line-status-reason"]',
    ) as HTMLInputElement
    const nativeSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      'value',
    )?.set
    await act(async () => {
      nativeSetter?.call(reasonInput, '季节性停产')
      reasonInput.dispatchEvent(new Event('input', { bubbles: true }))
      await vi.advanceTimersByTimeAsync(100)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100)
    })
    // act 边界每次只放行一拍：循环推进直至倒计时结束（6 拍冗余）
    for (let i = 0; i < 6; i++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1100)
      })
    }
    const ready = okBtn()
    expect(ready).toBeTruthy()
    await act(async () => {
      ready!.click()
      await vi.advanceTimersByTimeAsync(200)
    })
    vi.useRealTimers()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.setProductionLineStatus).toHaveBeenCalledWith(
      true,
      'FA',
      '季节性停产',
    )
    expect(document.body.textContent || '').toContain('已标记为停产中')
  })

  it('shows the halt timeline in the confirm modal', async () => {
    actions.setProductionLineStatus.mockResolvedValue({
      code: 200,
      message: '已标记为停产中',
      data: null,
    })
    actions.getLineHaltEvents.mockResolvedValue({
      code: 200,
      data: {
        events: [
          {
            product_code: 'MC',
            halted: false,
            reason: '检修完成',
            operator_name: '李四',
            created_at: '2026-09-01T10:00:00',
          },
        ],
      },
    })
    await render()
    const trigger = container.querySelector(
      '[data-testid="line-status-select"]',
    ) as HTMLElement
    vi.useFakeTimers()
    await act(async () => {
      trigger.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await vi.advanceTimersByTimeAsync(120)
    })
    const haltOption = Array.from(
      document.body.querySelectorAll(
        '.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option',
      ),
    ).find((o) => o.textContent?.includes('停产')) as HTMLElement
    await act(async () => {
      haltOption.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      haltOption.click()
      await vi.advanceTimersByTimeAsync(120)
    })
    vi.useRealTimers()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 200))
    })
    const bodyText = document.body.textContent || ''
    // 时间线在弹窗内展示（最近事件）
    expect(bodyText).toContain('停产历史')
    expect(bodyText).toContain('2026-09-01 10:00')
    expect(bodyText).toContain('复产 · 检修完成 · 李四')
  })

  it('sends the halt reason with the confirm request', async () => {
    actions.setProductionLineStatus.mockResolvedValue({
      code: 200,
      message: '已标记为停产中',
      data: null,
    })
    await render()
    const trigger = container.querySelector(
      '[data-testid="line-status-select"]',
    ) as HTMLElement
    vi.useFakeTimers()
    await act(async () => {
      trigger.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await vi.advanceTimersByTimeAsync(120)
    })
    const haltOption = Array.from(
      document.body.querySelectorAll(
        '.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option',
      ),
    ).find((o) => o.textContent?.includes('停产')) as HTMLElement
    await act(async () => {
      haltOption.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      haltOption.click()
      await vi.advanceTimersByTimeAsync(120)
    })
    // 倒计时期间先填原因（React 受控输入按原生 setter 触发）
    const reasonInput = document.body.querySelector(
      '[data-testid="line-status-reason"]',
    ) as HTMLInputElement
    expect(reasonInput).toBeTruthy()
    const nativeSetter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      'value',
    )?.set
    await act(async () => {
      nativeSetter?.call(reasonInput, '转产美伐')
      reasonInput.dispatchEvent(new Event('input', { bubbles: true }))
      await vi.advanceTimersByTimeAsync(100)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100)
    })
    for (let i = 0; i < 6; i++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1100)
      })
      const ready = Array.from(
        document.body.querySelectorAll('.ant-modal .ant-btn-primary'),
      ).find((b) => !b.hasAttribute('disabled')) as HTMLElement | undefined
      if (ready) {
        await act(async () => {
          ready.click()
          await vi.advanceTimersByTimeAsync(200)
        })
        break
      }
    }
    vi.useRealTimers()
    await act(async () => {
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.setProductionLineStatus).toHaveBeenCalledWith(
      true,
      'FA',
      '转产美伐',
    )
  })

  it('closes the drawer and modals without saving', async () => {
    actions.getFermentationBatchActuals.mockResolvedValue({ code: 200, data: [] })
    await render()
    await openHistoryDrawer()
    const addBtn = Array.from(document.body.querySelectorAll('.ant-drawer button')).find(
      (b) => b.textContent?.includes('录入批次产量'),
    ) as HTMLElement
    await act(async () => {
      addBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    await act(async () => {
      modalCancelBtn().click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 关闭抽屉
    const drawerClose = document.body.querySelector('.ant-drawer-close') as HTMLElement
    await act(async () => {
      drawerClose.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 产能弹窗：修改数值后取消，不应提交
    const capacityBtn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.getAttribute('title') === '设置本月计划产能',
    ) as HTMLElement
    await act(async () => {
      capacityBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const capacityInput = Array.from(document.body.querySelectorAll('.ant-modal input')).find(
      (i) => (i as HTMLInputElement).placeholder?.includes('本月计划产能'),
    ) as HTMLInputElement
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        'value',
      )?.set
      setter?.call(capacityInput, '950000')
      capacityInput.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    await act(async () => {
      modalCancelBtn().click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(actions.setFermentationMonthCapacity).not.toHaveBeenCalled()
  })

  it('switches period via the month picker and reloads with a located date', async () => {
    await render()
    // 月份选择器：顶部标题栏（L-苯丙氨酸生产线 与 生产周期 标签之间）
    const pickerInput = Array.from(container.querySelectorAll('.ant-picker input')).find(
      (i) => i.closest('.ant-space')?.textContent?.includes('L-苯丙氨酸生产线'),
    ) as HTMLInputElement
    expect(pickerInput).toBeTruthy()
    await act(async () => {
      pickerInput.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      pickerInput.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    // 面板月份格按 Jan~Dec 顺序排列（测试环境无中文 locale），第 8 格 = 8 月
    const monthCells = Array.from(
      document.body.querySelectorAll('.ant-picker-dropdown .ant-picker-cell'),
    )
    expect(monthCells.length).toBeGreaterThanOrEqual(12)
    const augCell = monthCells[7] as HTMLElement
    const callsBefore = actions.getFermentationBoard.mock.calls.length
    await act(async () => {
      augCell.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    const call = actions.getFermentationBoard.mock.calls[callsBefore]
    expect(call?.[0]).toBe('2026-08-15')
  })

  it('renders a read-only view for a historical period', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        is_current_period: false,
        period: { start: '2026-07-27', end: '2026-08-26', label: '7月27日～8月26日' },
      },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    // 历史标记与标题
    expect(text).toContain('历史发酵进度')
    expect(text).toContain('历史周期')
    expect(text).toContain('回到本月')
    // 写操作隐藏：产能编辑与检修按钮均不渲染
    expect(container.querySelector('button[title="设置本月计划产能"]')).toBeFalsy()
    expect(
      Array.from(container.querySelectorAll('button')).some((b) =>
        b.textContent?.includes('标记检修'),
      ),
    ).toBe(false)
  })

  it('hides the extraction card for fermentation-only role', async () => {
    authStore.state.user.role = 'user'
    authStore.state.user.permissions = []
    authStore.state.user.page_permissions = [{ page_key: 'production:overview', permissions: ['access', 'query'], data_scope: { scope_type: 'production_fermentation' } }, faStageGrant(FA_FERMENTATION_PAGE_KEY)]
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { ...BOARD, extraction: null },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼计划产量')
    expect(text).toContain('本月计划批次')
    expect(text).toContain('发酵罐实时状态')
    expect(text).not.toContain('提炼已出成品')
    expect(text).not.toContain('提炼收率（实时）')
    // 待接入占位对发酵岗可见（无敏感数据）
    expect(text).toContain('待接入')
    expect(text).not.toContain('批次台账')
    expect(text).not.toContain('成品日报')
  })

  it('shows only extraction summary for extraction-only role', async () => {
    authStore.state.user.role = 'user'
    authStore.state.user.permissions = []
    authStore.state.user.page_permissions = [{ page_key: 'production:overview', permissions: ['access', 'query'], data_scope: { scope_type: 'production_extraction' } }, faStageGrant(FA_EXTRACTION_PAGE_KEY)]
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        kpis: null,
        tanks: [],
        recent: [],
        trend: null,
        month_planned_capacity_kg: null,
      },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼已出成品（仓储成品入库）')
    expect(text).toContain('数据源待接入')
    // 批次台账/饼状图/成品日报卡片已下线
    expect(text).not.toContain('批次台账')
    expect(text).not.toContain('成品日报')
    // 待接入占位卡对提炼岗可见
    expect(text).toContain('待接入')
    // 发酵模块（KPI/罐状态/图表）对提炼岗不可见
    expect(text).not.toContain('本月计划批次')
    expect(text).not.toContain('发酵罐实时状态')
    expect(text).not.toContain('单批产量')
    expect(text).not.toContain('提炼计划产量')
    expect(text).not.toContain('提炼收率（实时）')
  })

  it('shows the full extraction trio for leadership (both permissions)', async () => {
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼计划产量')
    expect(text).toContain('提炼已出成品')
    // 收率卡已改为占位，不再展示实时/配对口径数值
    expect(text).not.toContain('提炼收率（实时）')
    expect(text).not.toContain('88.8%')
    expect(text).toContain('待接入')
    // 最近完成批次表已移除提炼成品/单批收率列
    expect(text).not.toContain('提炼成品(kg)')
    expect(text).not.toContain('单批收率')
    // 批次台账/成品日报卡片已下线
    expect(text).not.toContain('批次台账')
    expect(text).not.toContain('成品日报')
  })

  it('shows imported FA plan data when the overview and both FA stages are granted', async () => {
    authStore.state.user.role = 'user'
    authStore.state.user.permissions = []
    authStore.state.user.page_permissions = [
      { page_key: 'production:overview', permissions: ['access', 'query', 'operate'], data_scope: { scope_type: 'all' } },
      faStageGrant(FA_FERMENTATION_PAGE_KEY), faStageGrant(FA_EXTRACTION_PAGE_KEY),
    ]
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('本月计划批次')
    expect(text).toContain('发酵罐实时状态')
    expect(text).toContain('提炼计划产量')
  })

  it('shows warehouse inbound total when wired (FA product)', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { ...BOARD, extract_finished_inbound_kg: 410490 },
    })
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'p-rate',
          workshop: '203车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 790000,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
      ],
      meta: { total: 1 },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼已出成品（仓储成品入库）')
    expect(text).toContain('410,490')
    expect(text).toContain('L-苯丙氨酸 · 本月合计(kg)')
    // 右栏完成率 = 410,490 ÷ 790,000，保留两位小数
    expect(text).toContain('完成率')
    expect(text).toContain('51.96%')
    expect(text).toContain('已出成品 ÷ 计划产量')
  })

  it('keeps placeholder text when warehouse inbound is not wired', async () => {
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼已出成品（仓储成品入库）')
    expect(text).toContain('数据源待接入')
    // 已出成品或计划产量缺数据时完成率显示 --
    expect(text).toContain('完成率')
    expect(text).toContain('--')
  })

  it('shows plan yield with workshop-product picker when month plans exist', async () => {
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'p-1',
          workshop: '201-2车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 61000,
          unit: 'KG',
          actual_completion: 6920,
          completion_rate: 0.11,
          remarks: '',
          source: 'feishu',
        },
        {
          id: 'p-2',
          workshop: '101-2发酵车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 30,
          unit: '批',
          actual_completion: 7,
          completion_rate: 0.23,
          remarks: '',
          source: 'feishu',
        },
      ],
      meta: { total: 2 },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼计划产量')
    // 默认选中第一行（201-2车间 L-苯丙氨酸），显示其计划产量与单位
    expect(text).toContain('61,000')
    expect(text).toContain('KG · 9月计划')
    // 下拉选中值带车间+产品（渲染在 Select 文本中）
    expect(text).toContain('201-2车间 L-苯丙氨酸')
    // 月份查询参数随概览自然月
    expect(actions.getPlans).toHaveBeenCalledWith(
      expect.objectContaining({ month: expect.stringMatching(/^\d{4}-\d{2}$/) }),
    )
  })

  it('shows month-pending hint when no plans for the overview month', async () => {
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('提炼计划产量')
    expect(text).toMatch(/\d+月生产计划待更新/)
    // 无计划数据时不显示"单位 · X月计划"取数文案（KPI 卡的"发酵本月计划产能"不受影响）
    expect(text).not.toContain('KG · ')
    expect(text).not.toContain('批 · ')
  })

  it('isolates the plan picker options per product tab', async () => {
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'p-fa',
          workshop: '203车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 790000,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
        {
          id: 'p-mp',
          workshop: '201-2车间',
          product_name: '霉酚酸',
          plan_date: '2026-09-01',
          planned_yield: 61000,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
      ],
      meta: { total: 2 },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    // FA Tab：只显示苯丙氨酸行，霉酚酸行不出现在数值位
    expect(text).toContain('790,000')
    expect(text).not.toContain('61,000')
    // 切到霉酚酸 Tab（导航显示名）：下拉与数值切换为霉酚酸行，互不影响
    const mpTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === '霉酚酸',
    ) as HTMLElement
    expect(mpTab).toBeTruthy()
    await act(async () => {
      mpTab.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const textAfter = (container.textContent || '') + (document.body.textContent || '')
    expect(textAfter).toContain('61,000')
    expect(textAfter).not.toContain('790,000')
    // 切回 FA，避免产品上下文泄漏到后续用例
    const faTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === 'L-苯丙氨酸',
    ) as HTMLElement
    await act(async () => {
      faTab.click()
      await new Promise((r) => setTimeout(r, 120))
    })
  })

  it('does not echo the previous product key while the plan list refetches', async () => {
    // 两个产品的行都在首次返回里（真实同步即全量行），切 Tab 后
    // 的重新拉取延迟返回，制造取数间隙
    const planRows = [
      {
        id: 'p-fa',
        workshop: '203车间',
        product_name: 'L-苯丙氨酸',
        plan_date: '2026-09-01',
        planned_yield: 790000,
        unit: 'KG',
        remarks: '',
        source: 'feishu',
      },
      {
        id: 'p-mp',
        workshop: '201-2车间',
        product_name: '霉酚酸',
        plan_date: '2026-09-01',
        planned_yield: 61000,
        unit: 'KG',
        remarks: '',
        source: 'feishu',
      },
    ]
    const planPayload = {
      code: 200,
      message: 'success',
      data: planRows,
      meta: { total: planRows.length },
    }
    actions.getPlans
      .mockResolvedValueOnce(planPayload)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => setTimeout(() => resolve(planPayload), 300)),
      )
    await render()
    let text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('203车间 L-苯丙氨酸')
    // 切到霉酚酸 Tab：取数间隙内不得回显上一产品的选中行
    // （修复前 Select 会以原值格式短暂显示「203车间|L-苯丙氨酸」）
    const mpTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === '霉酚酸',
    ) as HTMLElement
    expect(mpTab).toBeTruthy()
    await act(async () => {
      mpTab.click()
      await new Promise((r) => setTimeout(r, 80))
    })
    text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).not.toContain('203车间 L-苯丙氨酸')
    expect(text).not.toContain('203车间|L-苯丙氨酸')
    // 重新拉取完成后正常回显霉酚酸行
    await act(async () => {
      await new Promise((r) => setTimeout(r, 400))
    })
    text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('61,000')
    expect(text).toContain('201-2车间 霉酚酸')
    // 切回 FA，避免产品上下文泄漏到后续用例
    const faTab = Array.from(container.querySelectorAll('.rounded-lg')).find(
      (b) => (b.textContent || '').trim() === 'L-苯丙氨酸',
    ) as HTMLElement
    await act(async () => {
      faTab.click()
      await new Promise((r) => setTimeout(r, 120))
    })
  })

  it('restores the remembered plan selection after reload', async () => {
    actions.getPlans.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'p-1',
          workshop: '201-1车间',
          product_name: '洛伐他汀',
          plan_date: '2026-09-01',
          planned_yield: 45200,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
        {
          id: 'p-2',
          workshop: '203车间',
          product_name: 'L-苯丙氨酸',
          plan_date: '2026-09-01',
          planned_yield: 790000,
          unit: 'KG',
          remarks: '',
          source: 'feishu',
        },
      ],
      meta: { total: 2 },
    })
    // 预置本月记忆：上次选的是第二行（203车间 L-苯丙氨酸）
    const month = new Date().toISOString().slice(0, 7)
    window.localStorage.setItem(
      'dazah.production.plan-card.selection',
      JSON.stringify({ [month]: '203车间|L-苯丙氨酸' }),
    )
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    // 恢复记忆行而非默认第一行
    expect(text).toContain('790,000')
    expect(text).toContain('203车间 L-苯丙氨酸')
    expect(text).not.toContain('45,200')
  })

  it('closes the inoculation form on product change without deprecated layout props', async () => {
    await render()
    const errors = vi.spyOn(console, 'error')
    try {
      await act(async () => {
        Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('确认移种'))?.click()
      })
      expect(document.body.textContent).toContain('确认移种：302A')
      await act(async () => useProductContextStore.setState({ productCode: 'LV' }))
      expect(document.body.textContent).not.toContain('确认移种：302A')
      expect(actions.upsertFermentationBatchActual).not.toHaveBeenCalled()
      expect(errors.mock.calls.flat().join(' ')).not.toContain('[antd: Space] `direction` is deprecated')
    } finally {
      errors.mockRestore()
    }
  })

  it('confirms inoculate time from a running tank and refreshes', async () => {
    actions.upsertFermentationBatchActual.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    await render()
    const confirmBtn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('确认移种'),
    ) as HTMLElement | undefined
    expect(confirmBtn).toBeTruthy()
    await act(async () => {
      confirmBtn!.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const bodyText = document.body.textContent || ''
    expect(bodyText).toContain('确认移种：302A')
    expect(bodyText).toContain('批次号：FA26234')
    // 默认当前时刻（分钟精度）直接保存；仅提交批号与实际移种时刻
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.upsertFermentationBatchActual).toHaveBeenCalledTimes(1)
    const [payload, product] = actions.upsertFermentationBatchActual.mock.calls[0]
    expect(payload).toEqual({
      batch_no: 'FA26234',
      inoculated_at: expect.stringMatching(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00$/),
    })
    expect(product).toBe('FA')
    expect(actions.getFermentationBoard).toHaveBeenCalledTimes(2)
    expect(document.body.textContent || '').toContain('302A 已记录实际移种时刻')
  })

  it('hides inoculate confirm for turn-in tanks and dumped rows', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        tanks: [
          ...BOARD.tanks,
          {
            // 他汀倒罐目的罐：移种继承来源批，不提供确认移种
            tank_no: '301A',
            status: 'running',
            batch_no: 'MV-26069/070',
            batch_nos: ['MV-26069', 'MV-26070'],
            turn_in: true,
            inoculate_at: '2026-09-01T16:00:00',
            cultured_hours: 160,
            cycle_hours: 280,
            dump_at: '2026-09-12T16:00:00',
            note: '运行中（09-06 09:00自303B、305B倒罐）',
          },
        ],
      },
    })
    await render()
    const confirmBtns = Array.from(container.querySelectorAll('button')).filter(
      (b) => b.textContent?.includes('确认移种'),
    )
    // 仅常规移种的 302A 提供；301A（turn_in）不提供
    expect(confirmBtns).toHaveLength(1)
  })

  it('shows inoculate confirm on idle tanks scheduled today only', async () => {
    const d = new Date()
    const p = (n: number) => String(n).padStart(2, '0')
    const today = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
    const d2 = new Date(d.getTime() + 24 * 3600 * 1000)
    const tomorrow = `${d2.getFullYear()}-${p(d2.getMonth() + 1)}-${p(d2.getDate())}`
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        tanks: [
          ...BOARD.tanks,
          {
            // 待进罐：排产移种就在今天 → 提前移种可当场确认
            tank_no: '309A',
            status: 'idle',
            batch_no: null,
            batch_nos: ['FA26240'],
            inoculate_at: `${today}T21:00:00`,
            cultured_hours: null,
            cycle_hours: null,
            dump_at: null,
            note: `预计${today.slice(5)} 21:00移种FA26240`,
          },
          {
            // 待进罐：排产移种在明天 → 不提供确认入口
            tank_no: '310A',
            status: 'idle',
            batch_no: null,
            batch_nos: ['FA26241'],
            inoculate_at: `${tomorrow}T21:00:00`,
            cultured_hours: null,
            cycle_hours: null,
            dump_at: null,
            note: `预计${tomorrow.slice(5)} 21:00移种FA26241`,
          },
        ],
      },
    })
    await render()
    const confirmBtns = Array.from(container.querySelectorAll('button')).filter(
      (b) => b.textContent?.includes('确认移种'),
    )
    // 302A（运行中）+ 309A（当天待进罐）；310A（明天）不提供
    expect(confirmBtns).toHaveLength(2)

    // 当天待进罐的确认弹窗取排产批号（batch_no 为空、batch_nos 有值）
    await act(async () => {
      confirmBtns[1]!.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(document.body.textContent || '').toContain('确认移种：309A')
    expect(document.body.textContent || '').toContain('批次号：FA26240')
  })

  it('hides inoculate confirm in past-period read-only view', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { ...BOARD, is_current_period: false },
    })
    await render()
    const buttons = Array.from(container.querySelectorAll('button'))
    expect(buttons.some((b) => b.textContent?.includes('确认移种'))).toBe(false)
    expect(buttons.some((b) => b.textContent?.includes('标记检修'))).toBe(false)
  })

  it('shows actual-time source badge and edit label once confirmed', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        ...BOARD,
        tanks: [
          {
            ...BOARD.tanks[0],
            inoculate_at: '2026-09-06T23:30:00',
            inoculate_plan_at: '2026-09-06T21:00:00',
            inoculate_actual_at: '2026-09-06T23:30:00',
          },
          ...BOARD.tanks.slice(1),
        ],
      },
    })
    await render()
    // 来源角标：移种时间旁的「实」（悬停展示计划/实际/偏差）
    expect(container.querySelector('[data-testid="actual-time-mark"]')).toBeTruthy()
    // 已确认过的行按钮切换为「改移种时间」，检修按钮仍在
    const buttons = Array.from(container.querySelectorAll('button'))
    expect(
      buttons.some((b) => b.textContent?.includes('改移种时间')),
    ).toBe(true)
    expect(buttons.some((b) => b.textContent?.includes('标记检修'))).toBe(true)
  })

  it('does not render actual-time marks when no actual times recorded', async () => {
    await render()
    expect(container.querySelector('[data-testid="actual-time-mark"]')).toBe(null)
  })

  // ---- 批次实时状态：后端给出时间线数据时，罐状态表换成一行一个批号 ----

  function boardWithBatches(batches: BoardBatch[], extra: Record<string, unknown> = {}) {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { ...BOARD, batch_timeline: true, batches, ...extra },
    })
  }

  it('replaces the tank table with the batch timeline and keeps the other cards', async () => {
    boardWithBatches([
      boardBatch({ batch_no: 'FA26235', stage: 'seed', cultured_hours: 16 }),
      boardBatch(),
    ])
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('批次实时状态')
    expect(text).not.toContain('发酵罐实时状态')
    expect(container.querySelector('[data-testid="batch-status-table"]')).toBeTruthy()
    expect(text).toContain('FA26235')
    expect(text).toContain('FA26234')
    // 行尾是两个不带文字的小图标按钮（悬浮才显示功能名）
    const rowButtons = container.querySelectorAll('[data-testid="batch-status-table"] button')
    expect(rowButtons).toHaveLength(4)
    expect([...rowButtons].every((b) => b.textContent === '')).toBe(true)
    // 其他卡片不受影响
    expect(text).toContain('本月计划批次')
    expect(text).toContain('单批产量')
    expect(text).toContain('最近完成批次')
  })

  it('falls back to the tank table when the board has no batch timeline', async () => {
    actions.getFermentationBoard.mockResolvedValue({
      code: 200,
      message: 'success',
      data: { ...BOARD, batch_timeline: false, batches: [] },
    })
    await render()
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('发酵罐实时状态')
    expect(text).not.toContain('批次实时状态')
    expect(container.querySelector('[data-testid="batch-status-table"]')).toBe(null)
  })

  it('confirms inoculation from a batch row with the composite batch number', async () => {
    actions.upsertFermentationBatchActual.mockResolvedValue({
      code: 200,
      message: 'success',
      data: null,
    })
    const pair = {
      group_id: 'g0',
      steps: ['seed', 'ferment', 'turn', 'dump'] as BoardBatch['steps'],
      seed: { tank_no: '201A', plan_at: '2026-09-06T11:00:00', actual_at: null },
      turn: { tank_no: '301A', plan_at: '2026-09-10T23:00:00', actual_at: null },
      dump: { tank_no: '301A', plan_at: '2026-09-13T20:00:00', actual_at: null },
      confirm_batch_no: 'MV-26087/088',
    }
    boardWithBatches([
      boardBatch({
        ...pair,
        batch_no: 'MV-26087',
        ferment: { tank_no: '304B', plan_at: '2026-09-07T16:00:00', actual_at: null },
        action_tank_no: '304B',
        tank: batchTank('304B', 'MV-26087'),
      }),
      boardBatch({
        ...pair,
        batch_no: 'MV-26088',
        ferment: { tank_no: '306B', plan_at: '2026-09-07T16:00:00', actual_at: null },
        action_tank_no: '306B',
        tank: batchTank('306B', 'MV-26088'),
      }),
    ])
    await render()
    const confirmBtns = container.querySelectorAll<HTMLButtonElement>(
      '[data-testid="batch-confirm-inoculation"]',
    )
    expect(confirmBtns).toHaveLength(2)
    await act(async () => {
      confirmBtns[0]!.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    const bodyText = document.body.textContent || ''
    expect(bodyText).toContain('确认移种：304B')
    // 两批一组提交的是复合批号
    expect(bodyText).toContain('批次号：MV-26087/088')
    expect(bodyText).toContain('排产移种时间：09-07 16:00')
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.upsertFermentationBatchActual).toHaveBeenCalledTimes(1)
    const [payload, product] = actions.upsertFermentationBatchActual.mock.calls[0]
    expect(payload).toEqual({
      batch_no: 'MV-26087/088',
      inoculated_at: expect.stringMatching(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00$/),
    })
    expect(product).toBe('FA')
    expect(actions.getFermentationBoard).toHaveBeenCalledTimes(2)
    expect(document.body.textContent || '').toContain('304B 已记录实际移种时刻')
  })

  it('marks the tank of a batch row under maintenance and refreshes', async () => {
    actions.markTankMaintenance.mockResolvedValue({ code: 200, message: 'success', data: null })
    boardWithBatches([boardBatch()])
    await render()
    const markBtn = container.querySelector<HTMLButtonElement>('[data-testid="batch-maintenance"]')!
    expect(markBtn.getAttribute('aria-label')).toBe('标记检修：302A')
    await act(async () => {
      markBtn.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(document.body.textContent || '').toContain('标记检修：302A')
    const reasonInput = Array.from(document.body.querySelectorAll('input')).find(
      (i) => (i as HTMLInputElement).placeholder?.includes('检修原因'),
    ) as HTMLInputElement | undefined
    expect(reasonInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
      setter?.call(reasonInput!, '滤芯更换')
      reasonInput!.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 80))
    })
    await act(async () => {
      modalOkBtn().click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.markTankMaintenance).toHaveBeenCalledWith('302A', '滤芯更换', null)
    expect(actions.getFermentationBoard).toHaveBeenCalledTimes(2)
    expect(document.body.textContent || '').toContain('302A 已标记检修')
  })

  it('releases maintenance from the batch row for the tank it now sits in', async () => {
    boardWithBatches(
      [
        boardBatch({
          batch_no: 'MV-26087',
          stage: 'turn',
          action_tank_no: '301A',
          tank: batchTank('301A', 'MV-26087/088', 'maintenance'),
          maintenance: { tank_no: '301A', note: '检修：更换轴封' },
          confirm_batch_no: null,
          actions: { confirm_inoculation: false, mark_maintenance: false, release_maintenance: true },
        }),
      ],
      {
        maintenance: [
          { id: 'm-9', tank_no: '301A', reason: '更换轴封', started_at: '2026-09-07T08:00:00' },
        ],
      },
    )
    actions.removeTankMaintenance.mockResolvedValue({ code: 200, message: 'success', data: null })
    await render()
    const releaseBtn = container.querySelector<HTMLButtonElement>('[data-testid="batch-maintenance"]')!
    expect(releaseBtn.getAttribute('aria-label')).toBe('解除检修：301A')
    expect(releaseBtn.disabled).toBe(false)
    // 倒罐后不再提供确认移种
    expect(container.querySelector<HTMLButtonElement>('[data-testid="batch-confirm-inoculation"]')!.disabled).toBe(true)
    await act(async () => {
      releaseBtn.click()
      await new Promise((r) => setTimeout(r, 200))
    })
    expect(actions.removeTankMaintenance).toHaveBeenCalledWith('m-9')
    expect(actions.getFermentationBoard).toHaveBeenCalledTimes(2)
    expect(document.body.textContent || '').toContain('301A 已解除检修')
  })

  it('keeps batch row actions read-only for a historical period', async () => {
    boardWithBatches([boardBatch()], { is_current_period: false })
    await render()
    const confirmBtn = container.querySelector<HTMLButtonElement>('[data-testid="batch-confirm-inoculation"]')!
    const maintenanceBtn = container.querySelector<HTMLButtonElement>('[data-testid="batch-maintenance"]')!
    expect(confirmBtn.disabled).toBe(true)
    expect(maintenanceBtn.disabled).toBe(true)
    confirmBtn.click()
    maintenanceBtn.click()
    expect(document.body.textContent || '').not.toContain('确认移种：302A')
    expect(actions.markTankMaintenance).not.toHaveBeenCalled()
  })
})
