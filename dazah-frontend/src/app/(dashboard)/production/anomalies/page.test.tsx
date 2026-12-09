/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import dayjs from 'dayjs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({
  getScheduleAnomalies: vi.fn(),
  createScheduleAnomaly: vi.fn(),
  updateScheduleAnomaly: vi.fn(),
  voidScheduleAnomaly: vi.fn(),
  getScheduleDailySummary: vi.fn(),
  getScheduleTodos: vi.fn(),
  dismissScheduleNote: vi.fn(),
  restoreScheduleNote: vi.fn(),
  dismissScheduleChange: vi.fn(),
  restoreScheduleChange: vi.fn(),
}))

vi.mock('@/actions/production', () => actions)

vi.mock('@/components/production/board-nav-blocks', () => ({
  default: () => <div data-testid="board-nav-blocks" />,
}))

const anomalyResponse = (rows: Record<string, unknown>[]) => ({
  code: 200,
  message: 'success',
  data: rows,
  meta: { page: 1, page_size: 20, total: rows.length },
})

const sampleRow = {
  id: 'a1b2c3d4',
  product_code: 'FA',
  batch_no: 'FA26314',
  tank_no: '202A',
  stage: 'seed',
  stage_label: '种子',
  anomaly_type: 'reseeded',
  anomaly_type_label: '补种',
  event_date: '2026-11-28',
  reason: '移种延后，原接种作废',
  remark: null,
  created_by_name: '标记人甲',
  updated_by_name: null,
  voided_at: null,
  void_reason: null,
  created_at: '2026-11-28T09:00:00+08:00',
  updated_at: '2026-11-28T09:00:00+08:00',
}

const dailyOverview = {
  code: 200,
  message: 'success',
  data: {
    product_code: 'FA',
    date_from: '2026-12-01',
    date_to: '2026-12-07',
    plan_uploaded_at: '2026-12-06T08:00:00+08:00',
    days: [
      {
        date: '2026-12-04',
        status: 'blank',
        status_label: '无安排',
        events: [],
        changes: [],
        anomalies: [],
      },
      {
        date: '2026-12-05',
        status: 'pending',
        status_label: '待补录',
        events: [
          {
            stage: 'ferment',
            stage_label: '发酵',
            batch_no: 'FA26314',
            tank_no: '303A',
            planned_time: '21:00',
            change_kind: 'removed',
            change_label: '减批',
            moved_from: null,
            actual_inoculated_at: null,
            actual_dumped_at: null,
            yield_kg: null,
          },
        ],
        changes: [
          {
            id: 'change-1',
            event_date: '2026-12-05',
            stage: 'ferment',
            stage_label: '发酵',
            batch_no: 'FA26314',
            tank_no: '303A',
            change_kind: 'removed',
            change_label: '减批',
            new_tank_no: null,
            old_at: '2026-12-05T21:00:00',
            new_at: null,
            explained: false,
            restored: false,
            recorded_at: '2026-12-05T18:00:00+08:00',
            recorded_by_name: '排产员',
          },
        ],
        anomalies: [],
      },
      {
        date: '2026-12-06',
        status: 'explained',
        status_label: '已说明',
        events: [
          {
            stage: 'ferment',
            stage_label: '发酵',
            batch_no: 'FA26315',
            tank_no: '302A',
            planned_time: '22:00',
            change_kind: 'moved',
            change_label: '调整',
            moved_from: null,
            actual_inoculated_at: '2026-12-06T22:10:00+08:00',
            actual_dumped_at: null,
            yield_kg: null,
          },
        ],
        changes: [
          {
            id: 'change-2',
            event_date: '2026-12-06',
            stage: 'ferment',
            stage_label: '发酵',
            batch_no: 'FA26315',
            tank_no: '302A',
            change_kind: 'moved',
            change_label: '调整',
            new_tank_no: null,
            old_at: '2026-12-06T21:00:00',
            new_at: '2026-12-06T22:00:00',
            explained: true,
            restored: false,
            recorded_at: '2026-12-06T18:00:00+08:00',
            recorded_by_name: '排产员',
          },
        ],
        anomalies: [
          {
            ...sampleRow,
            id: 'anomaly-2',
            batch_no: 'FA26315',
            stage: 'ferment',
            stage_label: '发酵',
            anomaly_type: 'delayed',
            anomaly_type_label: '延后',
            event_date: '2026-12-06',
            reason: '等料',
          },
        ],
      },
      {
        date: '2026-12-07',
        status: 'normal',
        status_label: '正常',
        events: [
          {
            stage: 'ferment',
            stage_label: '发酵',
            batch_no: 'FA26316',
            tank_no: '304A',
            planned_time: '21:00',
            change_kind: null,
            change_label: null,
            moved_from: null,
            actual_inoculated_at: null,
            actual_dumped_at: null,
            // 安排日已过却没有实际记录
            actual_missing: true,
            yield_kg: null,
          },
        ],
        changes: [],
        anomalies: [],
      },
    ],
    summary: {
      status_counts: { pending: 1, explained: 1, registered: 0, normal: 0, blank: 1 },
      pending_days: 1,
      change_count: 2,
      anomaly_count: 1,
    },
  },
}

/** 没有待处理事项（默认）：汇总上方不出待处理区块 */
const emptyTodos = {
  code: 200,
  message: 'success',
  data: {
    product_code: 'FA',
    drafts: [],
    changes: [],
    missing: [],
    summary: {
      draft_count: 0,
      dismissed_draft_count: 0,
      change_count: 0,
      missing_count: 0,
    },
  },
}

const noteDraft = {
  note_key: 'note-1',
  text: '303A异常，5号减一批查罐',
  event_date: '2025-12-05',
  tank_no: '303A',
  stage: null,
  stage_label: null,
  cut_count: 1,
  status: 'pending',
  status_label: '待确认',
}

/** 一条待补录原因的变动（与汇总里 12-05 那一行是同一处） */
const todoChange = {
  id: 'change-1',
  event_date: '2026-12-05',
  stage: 'ferment',
  stage_label: '发酵',
  batch_no: 'FA26314',
  tank_no: '303A',
  change_kind: 'removed',
  change_label: '减批',
  new_tank_no: null,
  old_at: '2026-12-05T21:00:00',
  new_at: null,
  explained: false,
  restored: false,
  repeat: 1,
  recorded_at: '2026-12-05T18:00:00+08:00',
  recorded_by_name: null,
  source_label: '自动同步',
}

const todosWith = (overrides: Record<string, unknown>) => ({
  code: 200,
  message: 'success',
  data: { ...emptyTodos.data, ...overrides },
})

/** 确认气泡里的按钮渲染在页面容器之外 */
function popoverButton(text: string): HTMLButtonElement | null {
  return (
    Array.from(
      document.querySelectorAll<HTMLButtonElement>('.ant-popconfirm button, .ant-popover button'),
    ).find((btn) => btn.textContent?.replace(/\s/g, '') === text) ?? null
  )
}

import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'
import { useAuthStore } from '@/stores/auth'
import ProductionAnomaliesPage from './page'

let root: Root
let container: HTMLElement

async function renderPage() {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root.render(
      <App>
        <ProductionAnomaliesPage />
      </App>,
    )
  })
  await act(async () => {
    await new Promise((r) => setTimeout(r, 30))
  })
}

/** React 受控输入必须走原型 setter + input 事件才能被状态层感知 */
async function setNativeValue(element: HTMLElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    element instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype,
    'value',
  )?.set
  await act(async () => {
    setter?.call(element, value)
    element.dispatchEvent(new Event('input', { bubbles: true }))
    await new Promise((r) => setTimeout(r, 30))
  })
}

function buttonByText(text: string): HTMLButtonElement | null {
  const buttons = Array.from(container.querySelectorAll('button'))
  return buttons.find((btn) => btn.textContent?.replace(/\s/g, '')?.includes(text)) ?? null
}

/** 切到「异常记录」页签（默认页签是按日期汇总） */
async function openLedger() {
  const tab = Array.from(container.querySelectorAll('[role="tab"]')).find(
    (item) => item.textContent?.replace(/\s/g, '') === '异常记录',
  ) as HTMLElement | undefined
  expect(tab).toBeTruthy()
  await act(async () => {
    tab!.click()
    await new Promise((r) => setTimeout(r, 40))
  })
}

/** 在登记弹窗里选异常类型：点开第一个下拉（异常类型），再点对应选项 */
async function pickAnomalyType(modal: Element, label: string) {
  const select = modal.querySelector('.ant-select')
  expect(select).not.toBeNull()
  await act(async () => {
    ;(select as HTMLElement).dispatchEvent(
      new MouseEvent('mousedown', { bubbles: true }),
    )
    await new Promise((r) => setTimeout(r, 30))
  })
  const option = Array.from(
    document.querySelectorAll('.ant-select-item-option'),
  ).find((item) => item.textContent === label)
  expect(option).not.toBeNull()
  await act(async () => {
    ;(option as HTMLElement).dispatchEvent(
      new MouseEvent('mousedown', { bubbles: true }),
    )
    ;(option as HTMLElement).dispatchEvent(
      new MouseEvent('click', { bubbles: true }),
    )
    await new Promise((r) => setTimeout(r, 30))
  })
}

function modalButton(modal: Element, text: string): HTMLButtonElement | null {
  return (
    Array.from(modal.querySelectorAll('button')).find(
      (btn) => btn.textContent?.replace(/\s/g, '') === text,
    ) ?? null
  )
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

beforeEach(() => {
  setProductionAdminForTest()
  Object.values(actions).forEach((mock) => mock.mockClear())
  actions.getScheduleAnomalies.mockResolvedValue(anomalyResponse([sampleRow]))
  actions.createScheduleAnomaly.mockResolvedValue({
    code: 200,
    message: '异常已登记',
    data: sampleRow,
  })
  actions.updateScheduleAnomaly.mockResolvedValue({
    code: 200,
    message: '异常已更新',
    data: sampleRow,
  })
  actions.voidScheduleAnomaly.mockResolvedValue({
    code: 200,
    message: '异常已作废',
    data: { ...sampleRow, voided_at: '2026-12-07T10:00:00+08:00', void_reason: '登记重复' },
  })
  actions.getScheduleDailySummary.mockResolvedValue(dailyOverview)
  actions.getScheduleTodos.mockResolvedValue(emptyTodos)
  actions.dismissScheduleNote.mockResolvedValue({
    code: 200,
    message: '已忽略该备注',
    data: null,
  })
  actions.restoreScheduleNote.mockResolvedValue({
    code: 200,
    message: '已恢复该备注',
    data: null,
  })
  actions.dismissScheduleChange.mockResolvedValue({
    code: 200,
    message: '已标记为不用处理',
    data: null,
  })
  actions.restoreScheduleChange.mockResolvedValue({
    code: 200,
    message: '已撤销标记',
    data: null,
  })
})

afterEach(() => {
  // 先卸载再清登录态：否则登录态变化会触发一次 act 之外的页面更新
  act(() => root.unmount())
  container.remove()
  clearProductionAuthForTest()
  vi.restoreAllMocks()
})

describe('排产异常记录页 · 按日期汇总', () => {
  it('默认展示按日期汇总：每天的状态、安排、变动与异常登记', async () => {
    await renderPage()
    expect(actions.getScheduleDailySummary).toHaveBeenCalledWith(
      expect.objectContaining({ product: 'FA' }),
    )
    const text = container.textContent ?? ''
    expect(text).toContain('待补录')
    expect(text).toContain('已说明')
    expect(text).toContain('无安排')
    expect(text).toContain('FA26314')
    expect(text).toContain('未补录原因')
    expect(text).toContain('等料')
    expect(text).toContain('延后')
    // 汇总条：待补录天数、变动数、异常条数
    expect(text).toContain('待补录 1 天')
    expect(text).toContain('排产变动 2 处')
    expect(text).toContain('异常登记 1 条')
    // 实际进罐：按批号对上的实际移种时刻（时刻跟随运行环境时区，用同样的方式求期望值）
    expect(text).toContain(
      dayjs('2026-12-06T22:10:00+08:00').format('MM-DD HH:mm'),
    )
    // 安排日已过却没有实际记录：标成"未录入"；已取消的安排不标，所以只出现一次
    expect(text.match(/未录入/g)).toHaveLength(1)
    // 默认不加载台账
    expect(actions.getScheduleAnomalies).not.toHaveBeenCalled()
  })

  it('点"补录原因"带着日期和批号打开登记弹窗，登记后刷新汇总', async () => {
    await renderPage()
    actions.getScheduleDailySummary.mockClear()
    const registerButton = buttonByText('补录原因')
    expect(registerButton).not.toBeNull()
    await act(async () => {
      registerButton!.click()
      await new Promise((r) => setTimeout(r, 40))
    })
    const modal = document.querySelector('.ant-modal')
    expect(modal).not.toBeNull()
    const inputs = Array.from(modal!.querySelectorAll('input'))
    // 发生日期、批号已按待补录的那一行带好
    const dateInput = inputs.find((input) => input.value.includes('2026-12-05'))
    expect(dateInput).toBeTruthy()
    const batchInput = inputs.find((input) => input.value === 'FA26314')
    expect(batchInput).toBeTruthy()
    const textAreas = Array.from(modal!.querySelectorAll('textarea'))
    await setNativeValue(textAreas[0] as HTMLElement, '303A 检修')
    await pickAnomalyType(modal!, '减批')
    const okButton = modalButton(modal!, '登记')
    expect(okButton).not.toBeNull()
    await act(async () => {
      okButton!.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.createScheduleAnomaly).toHaveBeenCalledWith(
      expect.objectContaining({
        product_code: 'FA',
        event_date: '2026-12-05',
        batch_no: 'FA26314',
        stage: 'ferment',
        anomaly_type: 'reduced',
        reason: '303A 检修',
      }),
    )
    // 登记成功后汇总重新拉取（登记前清零，登记后恰一次）
    expect(actions.getScheduleDailySummary).toHaveBeenCalledTimes(1)
  })

  it('勾选"只看待补录"后只显示待补录的日子', async () => {
    await renderPage()
    const checkboxes = Array.from(container.querySelectorAll('input[type="checkbox"]'))
    const pendingOnly = checkboxes.find(
      (input) => input.closest('label')?.textContent?.includes('只看待补录'),
    ) as HTMLElement | undefined
    expect(pendingOnly).toBeTruthy()
    await act(async () => {
      ;(pendingOnly as HTMLElement).click()
      await new Promise((r) => setTimeout(r, 30))
    })
    const text = container.textContent ?? ''
    expect(text).toContain('FA26314')
    expect(text).not.toContain('FA26315')
  })

  it('没有待处理事项时，汇总上方不显示待处理区块', async () => {
    await renderPage()
    expect(actions.getScheduleTodos).toHaveBeenCalledWith('FA')
    expect(container.querySelector('[data-testid="schedule-todo-panel"]')).toBeNull()
  })

  it('待确认的减批备注列在汇总上方，登记时带着日期、罐号、减批和备注原文', async () => {
    actions.getScheduleTodos.mockResolvedValue(todosWith({ drafts: [noteDraft] }))
    await renderPage()
    const panel = container.querySelector('[data-testid="schedule-todo-panel"]')
    expect(panel?.textContent).toContain('待确认的备注')
    expect(panel?.textContent).toContain('303A异常，5号减一批查罐')

    await act(async () => {
      buttonByText('登记异常')!.click()
      await wait(40)
    })
    const modal = document.querySelector('.ant-modal')
    const values = Array.from(modal!.querySelectorAll('input, textarea')).map(
      (element) => (element as HTMLInputElement).value,
    )
    // 日期、罐号、原因都按这条备注带好
    expect(values).toContain('2025-12-05')
    expect(values).toContain('303A')
    expect(values).toContain('303A异常，5号减一批查罐')

    // 类型不用再选：直接点"登记"就能提交（没选类型会被必填校验拦下）
    actions.getScheduleDailySummary.mockClear()
    actions.getScheduleTodos.mockClear()
    await act(async () => {
      modalButton(modal!, '登记')!.click()
      await wait(60)
    })
    expect(actions.createScheduleAnomaly).toHaveBeenCalledWith(
      expect.objectContaining({
        product_code: 'FA',
        event_date: '2025-12-05',
        tank_no: '303A',
        anomaly_type: 'reduced',
        reason: '303A异常，5号减一批查罐',
        // 带上备注标识：后端据此把这条备注记为已确认
        note_key: 'note-1',
      }),
    )
    // 登记后汇总和待处理事项一起刷新
    expect(actions.getScheduleDailySummary).toHaveBeenCalledTimes(1)
    expect(actions.getScheduleTodos).toHaveBeenCalledTimes(1)
  })

  it('忽略备注要先确认；确认后调用忽略接口，这条备注不再提示', async () => {
    actions.getScheduleTodos.mockResolvedValue(todosWith({ drafts: [noteDraft] }))
    await renderPage()
    await act(async () => {
      buttonByText('忽略')!.click()
      await wait(200)
    })
    expect(actions.dismissScheduleNote).not.toHaveBeenCalled()
    const ok = popoverButton('忽略')
    expect(ok).toBeTruthy()

    await act(async () => {
      ok!.click()
      await wait(60)
    })
    expect(actions.dismissScheduleNote).toHaveBeenCalledWith({
      product: 'FA',
      note_key: 'note-1',
      text: '303A异常，5号减一批查罐',
    })
    expect(document.body.textContent).toContain('已忽略该备注')
    expect(actions.getScheduleTodos).toHaveBeenCalledTimes(2)
  })

  it('已忽略的备注收在折叠区，展开后可以恢复', async () => {
    actions.getScheduleTodos.mockResolvedValue(
      todosWith({ drafts: [{ ...noteDraft, status: 'dismissed', status_label: '已忽略' }] }),
    )
    await renderPage()
    expect(container.textContent).toContain('已忽略的备注')
    // 折叠着：不显示备注原文，也不提供"登记异常"
    expect(container.textContent).not.toContain('303A异常，5号减一批查罐')
    expect(buttonByText('登记异常')).toBeNull()

    const header = container.querySelector('.ant-collapse-header') as HTMLElement
    await act(async () => {
      header.click()
      await wait(200)
    })
    expect(container.textContent).toContain('303A异常，5号减一批查罐')
    await act(async () => {
      buttonByText('恢复')!.click()
      await wait(60)
    })
    expect(actions.restoreScheduleNote).toHaveBeenCalledWith('FA', 'note-1')
  })

  it('待处理的变动列出来源；"不用处理"要先确认，确认后调用标记接口', async () => {
    actions.getScheduleTodos.mockResolvedValue(todosWith({ changes: [todoChange] }))
    await renderPage()
    const panel = container.querySelector('[data-testid="schedule-todo-panel"]')
    expect(panel?.textContent).toContain('待处理的变动')
    expect(panel?.textContent).toContain('自动同步')

    await act(async () => {
      buttonByText('不用处理')!.click()
      await wait(200)
    })
    expect(actions.dismissScheduleChange).not.toHaveBeenCalled()
    const ok = popoverButton('不用处理')
    expect(ok).toBeTruthy()
    await act(async () => {
      ok!.click()
      await wait(60)
    })
    expect(actions.dismissScheduleChange).toHaveBeenCalledWith('FA', 'change-1')
    expect(document.body.textContent).toContain('已标记为不用处理')
  })

  it('汇总里已标记"不用处理"的变动不再算待补录，可以撤销', async () => {
    const [blank, pending, ...rest] = dailyOverview.data.days
    const dismissedDay = {
      ...pending,
      status: 'normal',
      status_label: '正常',
      changes: [{ ...pending.changes[0], dismissed: true }],
    }
    actions.getScheduleDailySummary.mockResolvedValue({
      ...dailyOverview,
      data: { ...dailyOverview.data, days: [blank, dismissedDay, ...rest] },
    })
    await renderPage()
    const row = Array.from(container.querySelectorAll('tbody tr.ant-table-row')).find(
      (tr) => tr.textContent?.includes('FA26314'),
    )
    expect(row?.textContent).toContain('不用处理')
    expect(row?.textContent).not.toContain('未补录原因')
    expect(row?.textContent).not.toContain('补录原因')

    const undo = Array.from(row!.querySelectorAll('button')).find(
      (btn) => btn.textContent === '撤销',
    )
    expect(undo).toBeTruthy()
    actions.getScheduleDailySummary.mockClear()
    await act(async () => {
      undo!.click()
      await wait(60)
    })
    expect(actions.restoreScheduleChange).toHaveBeenCalledWith('FA', 'change-1')
    expect(actions.getScheduleDailySummary).toHaveBeenCalledTimes(1)
  })
})

describe('排产异常记录页 · 异常记录台账', () => {
  it('加载后展示异常列表（类型标签、阶段、批号、登记人）', async () => {
    await renderPage()
    await openLedger()
    expect(actions.getScheduleAnomalies).toHaveBeenCalledWith(
      expect.objectContaining({ product: 'FA', page: 1, page_size: 20 }),
    )
    const text = container.textContent ?? ''
    expect(text).toContain('FA26314')
    expect(text).toContain('补种')
    expect(text).toContain('种子')
    expect(text).toContain('标记人甲')
    expect(text).toContain('共 1 条')
  })

  it('点击查询按筛选参数重新拉取', async () => {
    await renderPage()
    await openLedger()
    actions.getScheduleAnomalies.mockClear()
    const inputs = Array.from(container.querySelectorAll('input'))
    const batchInput = inputs.find((input) => input.placeholder === '批号')
    expect(batchInput).not.toBeNull()
    await setNativeValue(batchInput as HTMLElement, 'FA26315')
    const queryButton = buttonByText('查询')
    expect(queryButton).not.toBeNull()
    await act(async () => {
      queryButton!.click()
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(actions.getScheduleAnomalies).toHaveBeenCalledWith(
      expect.objectContaining({ product: 'FA', batch_no: 'FA26315' }),
    )
  })

  it('点击重置后按空筛选重新拉取，而不是带着旧条件（回归）', async () => {
    await renderPage()
    await openLedger()
    const inputs = Array.from(container.querySelectorAll('input'))
    const batchInput = inputs.find((input) => input.placeholder === '批号')
    expect(batchInput).not.toBeNull()
    await setNativeValue(batchInput as HTMLElement, 'FA26315')
    const queryButton = buttonByText('查询')
    expect(queryButton).not.toBeNull()
    await act(async () => {
      queryButton!.click()
      await new Promise((r) => setTimeout(r, 30))
    })
    actions.getScheduleAnomalies.mockClear()

    const resetButton = buttonByText('重置')
    expect(resetButton).not.toBeNull()
    await act(async () => {
      resetButton!.click()
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(actions.getScheduleAnomalies).toHaveBeenCalledWith({
      product: 'FA',
      page: 1,
      page_size: 20,
      batch_no: undefined,
      anomaly_type: undefined,
      date_from: undefined,
      date_to: undefined,
      include_voided: false,
    })
    expect(batchInput?.value).toBe('')
  })

  it('登记异常不必填批号，提交成功后刷新列表', async () => {
    await renderPage()
    await openLedger()
    actions.createScheduleAnomaly.mockClear()
    const registerButton = buttonByText('登记异常')
    expect(registerButton).not.toBeNull()
    await act(async () => {
      registerButton!.click()
      await new Promise((r) => setTimeout(r, 30))
    })
    const modal = document.querySelector('.ant-modal')
    expect(modal).not.toBeNull()
    // 只填原因和类型，不填批号也能提交
    const textAreas = Array.from(modal!.querySelectorAll('textarea'))
    await setNativeValue(textAreas[0] as HTMLElement, '3 号罐检修，当天不进罐')
    await pickAnomalyType(modal!, '减批')
    const okButton = modalButton(modal!, '登记')
    expect(okButton).not.toBeNull()
    await act(async () => {
      okButton!.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.createScheduleAnomaly).toHaveBeenCalledTimes(1)
    expect(actions.createScheduleAnomaly).toHaveBeenCalledWith(
      expect.objectContaining({
        product_code: 'FA',
        batch_no: null,
        anomaly_type: 'reduced',
        reason: '3 号罐检修，当天不进罐',
      }),
    )
    // 成功后列表重新拉取
    expect(actions.getScheduleAnomalies).toHaveBeenCalled()
  })

  it('修改异常：带出原值，保存后调用修改接口并刷新', async () => {
    await renderPage()
    await openLedger()
    const editButton = buttonByText('修改')
    expect(editButton).not.toBeNull()
    await act(async () => {
      editButton!.click()
      await new Promise((r) => setTimeout(r, 30))
    })
    const modal = document.querySelector('.ant-modal')
    expect(modal).not.toBeNull()
    expect(modal!.textContent).toContain('修改异常')
    const batchInput = Array.from(modal!.querySelectorAll('input')).find(
      (input) => input.value === 'FA26314',
    )
    expect(batchInput).toBeTruthy()
    const reasonArea = Array.from(modal!.querySelectorAll('textarea'))[0] as HTMLElement
    expect((reasonArea as HTMLTextAreaElement).value).toBe('移种延后，原接种作废')
    await setNativeValue(reasonArea, '移种延后一天')
    const saveButton = modalButton(modal!, '保存')
    expect(saveButton).not.toBeNull()
    await act(async () => {
      saveButton!.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.updateScheduleAnomaly).toHaveBeenCalledWith(
      'a1b2c3d4',
      expect.objectContaining({
        event_date: '2026-11-28',
        batch_no: 'FA26314',
        tank_no: '202A',
        stage: 'seed',
        anomaly_type: 'reseeded',
        reason: '移种延后一天',
      }),
    )
    expect(actions.createScheduleAnomaly).not.toHaveBeenCalled()
  })

  it('作废异常：说明对象与影响、必须填原因，确认后调用作废接口', async () => {
    await renderPage()
    await openLedger()
    const voidButton = buttonByText('作废')
    expect(voidButton).not.toBeNull()
    await act(async () => {
      voidButton!.click()
      await new Promise((r) => setTimeout(r, 30))
    })
    const modal = document.querySelector('.ant-modal')
    expect(modal).not.toBeNull()
    // 二次确认写明对象（日期、类型、批号）和影响
    expect(modal!.textContent).toContain('2026-11-28')
    expect(modal!.textContent).toContain('补种')
    expect(modal!.textContent).toContain('FA26314')
    expect(modal!.textContent).toContain('不能恢复')
    // 没填原因时确认按钮不可点
    const confirmButton = modalButton(modal!, '确认作废')
    expect(confirmButton).not.toBeNull()
    expect(confirmButton!.disabled).toBe(true)
    const reasonArea = modal!.querySelector('textarea') as HTMLElement
    await setNativeValue(reasonArea, '登记重复')
    expect(confirmButton!.disabled).toBe(false)
    await act(async () => {
      confirmButton!.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.voidScheduleAnomaly).toHaveBeenCalledWith('a1b2c3d4', '登记重复')
    expect(actions.getScheduleAnomalies).toHaveBeenCalled()
  })

  it('勾选"含已作废"后按包含已作废重新拉取', async () => {
    await renderPage()
    await openLedger()
    actions.getScheduleAnomalies.mockClear()
    const checkbox = Array.from(container.querySelectorAll('input[type="checkbox"]')).find(
      (input) => input.closest('label')?.textContent?.includes('含已作废'),
    ) as HTMLElement | undefined
    expect(checkbox).toBeTruthy()
    await act(async () => {
      ;(checkbox as HTMLElement).click()
      await new Promise((r) => setTimeout(r, 30))
    })
    expect(actions.getScheduleAnomalies).toHaveBeenCalledWith(
      expect.objectContaining({ include_voided: true }),
    )
  })

  it('已作废的记录标出"已作废"且不再提供修改、作废', async () => {
    actions.getScheduleAnomalies.mockResolvedValue(
      anomalyResponse([
        {
          ...sampleRow,
          voided_at: '2026-12-07T10:00:00+08:00',
          void_reason: '登记重复',
          updated_by_name: '质量员',
          updated_at: '2026-12-07T10:00:00+08:00',
        },
      ]),
    )
    await renderPage()
    await openLedger()
    const text = container.textContent ?? ''
    expect(text).toContain('已作废')
    // 最后修改人及其日期（时刻按浏览器时区显示，测试环境不做断言）
    expect(text).toContain('质量员 12-07')
    expect(buttonByText('修改')).toBeNull()
    expect(buttonByText('作废')).toBeNull()
  })
})

describe('排产异常记录页 · 权限', () => {
  it('无查询权限时显示权限提示', async () => {
    clearProductionAuthForTest()
    await renderPage()
    const text = container.textContent ?? ''
    expect(text).toContain('未获得异常记录查看权限')
    expect(actions.getScheduleAnomalies).not.toHaveBeenCalled()
    expect(actions.getScheduleDailySummary).not.toHaveBeenCalled()
  })

  it('导出单独授权：有操作权限但没有导出权限时，两个页签都不显示导出', async () => {
    useAuthStore.getState().setUser({
      id: 'operator',
      name: '排产员',
      role: 'user',
      permissions: [],
      page_permissions: [
        {
          page_key: 'production:anomalies',
          module_code: 'production',
          source: 'user',
          permissions: ['access', 'query', 'operate'],
          sensitive_actions: [],
          data_scope: { scope_type: 'all' },
        },
      ],
    })
    await renderPage()
    // 有操作权限：补录原因的入口照常，只是不能导出
    expect(buttonByText('补录原因')).not.toBeNull()
    expect(container.querySelector('[data-testid="daily-export"]')).toBeNull()
    await openLedger()
    expect(container.querySelector('[data-testid="anomaly-ledger-export"]')).toBeNull()
  })

  it('给了导出权限后，按日期汇总与异常记录都能导出；汇总导出带着当前产品和日期范围', async () => {
    useAuthStore.getState().setUser({
      id: 'operator',
      name: '排产员',
      role: 'user',
      permissions: [],
      page_permissions: [
        {
          page_key: 'production:anomalies',
          module_code: 'production',
          source: 'user',
          permissions: ['access', 'query', 'operate'],
          sensitive_actions: ['sensitive_export'],
          data_scope: { scope_type: 'all' },
        },
      ],
    })
    await renderPage()
    const dailyExport = container.querySelector(
      '[data-testid="daily-export"]',
    ) as HTMLAnchorElement | null
    expect(dailyExport).not.toBeNull()
    const href = dailyExport?.getAttribute('href') ?? ''
    expect(href).toContain('/schedule-anomalies/daily/export?')
    expect(href).toContain('product=FA')
    expect(href).toMatch(/date_from=\d{4}-\d{2}-\d{2}/)
    expect(href).toMatch(/date_to=\d{4}-\d{2}-\d{2}/)
    await openLedger()
    expect(container.querySelector('[data-testid="anomaly-ledger-export"]')).not.toBeNull()
  })
})
