/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BatchStatusTable from './BatchStatusTable'
import type { BoardBatch, BoardTank } from '@/types/production'

const tankRow = (tank_no: string, batch_no: string | null): BoardTank => ({
  tank_no,
  status: 'running',
  batch_no,
  inoculate_at: null,
  cultured_hours: null,
  cycle_hours: null,
  dump_at: null,
  note: null,
})

/** L-苯丙氨酸在途批：已进 304A 发酵罐 */
function faBatch(overrides: Partial<BoardBatch> = {}): BoardBatch {
  return {
    batch_no: 'FA26322',
    group_id: null,
    steps: ['seed', 'ferment', 'dump'],
    stage: 'ferment',
    abandoned: false,
    abandon_reason: null,
    anomalies: [],
    seed: { tank_no: '201A', plan_at: '2026-12-05T20:00:00', actual_at: null },
    seed2: null,
    ferment: { tank_no: '304A', plan_at: '2026-12-06T21:00:00', actual_at: null },
    turn: null,
    dump: { tank_no: '304A', plan_at: '2026-12-09T10:00:00', actual_at: null },
    cultured_hours: 14,
    cycle_hours: 61,
    maintenance: null,
    action_tank_no: '304A',
    tank: tankRow('304A', 'FA26322'),
    confirm_batch_no: 'FA26322',
    actions: { confirm_inoculation: true, mark_maintenance: true, release_maintenance: false },
    ...overrides,
  }
}

/** 美伐他汀两批一组：接种、移种、倒罐、放罐安排相同，只有倒罐前的发酵罐不同 */
function mvPair(): BoardBatch[] {
  const shared: Partial<BoardBatch> = {
    group_id: 'g0',
    steps: ['seed', 'ferment', 'turn', 'dump'],
    stage: 'ferment',
    abandoned: false,
    abandon_reason: null,
    anomalies: [],
    seed: { tank_no: '201A', plan_at: '2026-12-06T11:00:00', actual_at: null },
    seed2: null,
    turn: { tank_no: '301A', plan_at: '2026-12-10T23:00:00', actual_at: null },
    dump: { tank_no: '301A', plan_at: '2026-12-13T20:00:00', actual_at: null },
    cultured_hours: 22,
    cycle_hours: 173,
    maintenance: null,
    confirm_batch_no: 'MV-26117/118',
    actions: { confirm_inoculation: true, mark_maintenance: true, release_maintenance: false },
  }
  return [
    faBatch({
      ...shared,
      batch_no: 'MV-26117',
      ferment: { tank_no: '304B', plan_at: '2026-12-07T16:00:00', actual_at: null },
      action_tank_no: '304B',
      tank: tankRow('304B', 'MV-26117'),
    }),
    faBatch({
      ...shared,
      batch_no: 'MV-26118',
      ferment: { tank_no: '306B', plan_at: '2026-12-07T16:00:00', actual_at: null },
      action_tank_no: '306B',
      tank: tankRow('306B', 'MV-26118'),
    }),
  ]
}

describe('BatchStatusTable', () => {
  let root: Root
  let container: HTMLDivElement
  const props = {
    isCurrent: true,
    canOperate: true,
    canDelete: true,
    onConfirmInoculation: vi.fn<(batch: BoardBatch) => void>(),
    onMarkMaintenance: vi.fn<(batch: BoardBatch) => void>(),
    onReleaseMaintenance: vi.fn<(batch: BoardBatch) => void>(),
  }
  const tick = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms))

  beforeEach(() => {
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    props.onConfirmInoculation.mockReset()
    props.onMarkMaintenance.mockReset()
    props.onReleaseMaintenance.mockReset()
  })
  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  async function render(batches: BoardBatch[], overrides: Partial<typeof props> = {}) {
    await act(async () => {
      root.render(
        <ConfigProvider theme={{ token: { motion: false } }}>
          <App>
            <BatchStatusTable {...props} {...overrides} batches={batches} />
          </App>
        </ConfigProvider>,
      )
      await tick()
    })
  }
  // 横向滚动时表头单独成表：只取数据行（ant-table-row）
  const rows = () => [...container.querySelectorAll('tbody tr.ant-table-row')]
  const cells = (index: number) => [...rows()[index]!.querySelectorAll('td')]
  const headers = () => [...container.querySelectorAll('thead th')].map((th) => th.textContent)
  const button = (testId: string) =>
    container.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)!
  const confirmBtn = () => button('batch-confirm-inoculation')
  const maintenanceBtn = () => button('batch-maintenance')

  it('renders one row per batch with stage, tanks and times', async () => {
    await render([
      faBatch({ batch_no: 'FA26323', stage: 'seed', cultured_hours: 15, confirm_batch_no: null }),
      faBatch(),
    ])
    expect(rows()).toHaveLength(2)
    expect(headers()).toEqual([
      '批号', '当前阶段', '种子罐', '接种时间', '发酵罐', '移种时间',
      '已培养', '计划总周期', '预估放罐', '备注', '操作',
    ])
    const text = container.textContent || ''
    expect(text).toContain('FA26323')
    expect(text).toContain('FA26322')
    expect(text).toContain('201A')
    expect(text).toContain('12-05 20:00')
    expect(text).toContain('304A')
    expect(text).toContain('12-06 21:00')
    expect(text).toContain('14h')
    expect(text).toContain('61h')
    expect(text).toContain('12-09 10:00')
  })

  it('highlights the current stage and marks the pending batch', async () => {
    await render([
      faBatch({ batch_no: 'FA26323', stage: 'seed', cultured_hours: 15 }),
      faBatch(),
      faBatch({
        batch_no: 'FA26324', stage: null, cultured_hours: null, action_tank_no: '303A',
        ferment: { tank_no: '303A', plan_at: '2026-12-08T21:00:00', actual_at: null },
        actions: { confirm_inoculation: false, mark_maintenance: true, release_maintenance: false },
      }),
    ])
    const steps = [...container.querySelectorAll('[data-testid="batch-stage-steps"]')]
    // 走到哪一步哪一步加粗：种子阶段的加粗“种子”，发酵阶段的加粗“发酵”
    expect(steps[0]!.querySelector('strong')?.textContent).toBe('种子')
    expect(steps[1]!.querySelector('strong')?.textContent).toBe('发酵')
    // 还没接种：没有加粗项，标明“待接种”
    expect(steps[2]!.querySelector('strong')).toBeNull()
    expect(steps[2]!.textContent).toContain('（待接种）')
    expect(steps[2]!.textContent).toContain('种子 › 发酵 › 放罐')
    // 还没接种：已培养显示占位
    expect(cells(2)[6]!.textContent).toBe('—')
  })

  it('shows actual times with the 实 mark', async () => {
    await render([
      faBatch({
        ferment: { tank_no: '304A', plan_at: '2026-12-06T21:00:00', actual_at: '2026-12-06T23:30:00' },
        cultured_hours: 12,
      }),
    ])
    const transfer = cells(0).find((td) => td.textContent?.includes('12-06 23:30'))
    expect(transfer).toBeTruthy()
    expect(transfer!.querySelector('[data-testid="actual-time-mark"]')).toBeTruthy()
    // 已确认过的行按钮语义改为“改移种时间”
    expect(confirmBtn().getAttribute('aria-label')).toBe('改移种时间')
  })

  it('strikes through an abandoned batch and shows the reason', async () => {
    await render([
      faBatch({
        abandoned: true,
        abandon_reason: '镜检染菌，弃种',
        actions: { confirm_inoculation: false, mark_maintenance: false, release_maintenance: false },
      }),
    ])
    expect(container.querySelector('del')?.textContent).toBe('FA26322')
    const stage = cells(0)[1]!
    expect(stage.textContent).toContain('弃种')
    expect(stage.textContent).toContain('镜检染菌，弃种')
    expect(confirmBtn().disabled).toBe(true)
    expect(maintenanceBtn().disabled).toBe(true)
  })

  it('merges paired rows into centered cells and keeps batch numbers separate', async () => {
    await render(mvPair())
    expect(rows()).toHaveLength(2)
    // 两行各自有批号、倒罐前的发酵罐、操作；其余列（含已培养）合并成一格跨两行
    expect(cells(0)).toHaveLength(12)
    expect(cells(1)).toHaveLength(3)
    expect(cells(0)[0]!.getAttribute('rowspan')).toBeNull()
    expect(cells(0)[1]!.getAttribute('rowspan')).toBe('2')
    expect(cells(0)[1]!.textContent).toContain('种子 › 发酵 › 倒罐 › 放罐')
    expect(cells(1).map((td) => td.textContent)).toEqual(['MV-26118', '306B', ''])
    expect(cells(1)[2]!.querySelector('[data-testid="batch-confirm-inoculation"]')).toBeTruthy()
    expect(cells(0)[7]!.getAttribute('rowspan')).toBe('2')
    expect(headers()).toEqual([
      '批号', '当前阶段', '种子罐', '接种时间', '发酵罐（倒罐前）', '移种时间',
      '倒罐后', '已培养', '计划总周期', '预估放罐', '备注', '操作',
    ])
    expect(cells(0)[6]!.getAttribute('rowspan')).toBe('2')
    expect(cells(0)[6]!.textContent).toBe('301A 12-10 23:00')
  })

  it('merges a pair that dumps from its own tanks (no turn)', async () => {
    const direct = {
      group_id: 'g1',
      steps: ['seed', 'ferment', 'dump'],
      stage: 'seed',
      turn: null,
      dump: { tank_no: '304B', plan_at: '2026-12-19T16:00:00', actual_at: null },
      confirm_batch_no: null,
    } satisfies Partial<BoardBatch>
    await render([
      faBatch({
        ...direct,
        batch_no: 'MV-26117',
        seed: { tank_no: '401B', plan_at: '2026-12-06T11:00:00', actual_at: null },
        ferment: { tank_no: '304B', plan_at: '2026-12-08T16:00:00', actual_at: null },
        action_tank_no: '304B',
        tank: tankRow('304B', 'MV-26117'),
      }),
      faBatch({
        ...direct,
        batch_no: 'MV-26118',
        seed: { tank_no: '401B', plan_at: '2026-12-06T11:00:00', actual_at: null },
        ferment: { tank_no: '306B', plan_at: '2026-12-08T16:00:00', actual_at: null },
        // 放罐罐号各批不同：放罐一列只显示时刻，不影响合并
        dump: { tank_no: '306B', plan_at: '2026-12-19T16:00:00', actual_at: null },
        action_tank_no: '306B',
        tank: tankRow('306B', 'MV-26118'),
      }),
    ])
    // 没有倒罐一列：共 11 列，第二行只剩批号、发酵罐、操作 3 格
    expect(cells(0)).toHaveLength(11)
    expect(cells(1)).toHaveLength(3)
    expect(cells(0)[1]!.getAttribute('rowspan')).toBe('2')
    expect(cells(0)[8]!.textContent).toBe('12-19 16:00')
  })

  it('keeps both rows separate when one batch of a pair is abandoned', async () => {
    const [first, second] = mvPair()
    await render([
      first,
      { ...second, abandoned: true, abandon_reason: '染菌' },
    ])
    expect(cells(0)).toHaveLength(12)
    expect(cells(1)).toHaveLength(12)
    expect(cells(1)[1]!.textContent).toContain('弃种')
  })

  it('lists maintenance and other anomaly tags in the note column', async () => {
    await render([
      faBatch({
        maintenance: { tank_no: '304A', note: '检修：更换轴封，预计12-09恢复' },
        anomalies: [
          { anomaly_type: 'delayed', type_label: '延后', reason: '等料' },
          { anomaly_type: 'contamination', type_label: '染菌', reason: '取样异常' },
        ],
      }),
    ])
    const note = cells(0)[9]!.textContent || ''
    expect(note).toContain('检修：更换轴封，预计12-09恢复')
    expect(note).toContain('延后：等料')
    expect(note).toContain('染菌：取样异常')
  })

  it('runs the row actions through icon-only buttons with accessible names', async () => {
    const [batch] = mvPair()
    await render([batch])
    expect(confirmBtn().textContent).toBe('')
    expect(confirmBtn().getAttribute('aria-label')).toBe('确认移种')
    expect(maintenanceBtn().textContent).toBe('')
    expect(maintenanceBtn().getAttribute('aria-label')).toBe('标记检修：304B')
    await act(async () => {
      confirmBtn().click()
      await tick()
    })
    expect(props.onConfirmInoculation).toHaveBeenCalledWith(batch)
    await act(async () => {
      maintenanceBtn().click()
      await tick()
    })
    expect(props.onMarkMaintenance).toHaveBeenCalledWith(batch)
  })

  it('switches the maintenance button to release for a tank under maintenance', async () => {
    const [batch] = mvPair()
    await render([
      {
        ...batch,
        stage: 'turn',
        action_tank_no: '301A',
        tank: { ...tankRow('301A', 'MV-26117'), status: 'maintenance' },
        maintenance: { tank_no: '301A', note: '检修：更换轴封' },
        confirm_batch_no: null,
        actions: { confirm_inoculation: false, mark_maintenance: false, release_maintenance: true },
      },
    ])
    expect(confirmBtn().disabled).toBe(true)
    expect(confirmBtn().getAttribute('aria-label')).toBe('确认移种（进罐当天可用）')
    expect(maintenanceBtn().disabled).toBe(false)
    expect(maintenanceBtn().getAttribute('aria-label')).toBe('解除检修：301A')
    await act(async () => {
      maintenanceBtn().click()
      await tick()
    })
    expect(props.onReleaseMaintenance).toHaveBeenCalled()
    expect(props.onMarkMaintenance).not.toHaveBeenCalled()
  })

  it('disables actions for a historical period or missing permission', async () => {
    await render([faBatch()], { isCurrent: false })
    expect(confirmBtn().disabled).toBe(true)
    expect(maintenanceBtn().disabled).toBe(true)
    expect(confirmBtn().getAttribute('aria-label')).toBe('确认移种（历史周期只读）')

    await render([faBatch()], { isCurrent: true, canOperate: false })
    expect(confirmBtn().disabled).toBe(true)
    expect(confirmBtn().getAttribute('aria-label')).toBe('确认移种（需要操作权限）')
    expect(maintenanceBtn().getAttribute('aria-label')).toBe('标记检修：304A（需要操作权限）')
  })

  it('explains a disabled action on hover', async () => {
    await render([faBatch({ stage: 'seed', actions: { confirm_inoculation: false, mark_maintenance: true, release_maintenance: false } })])
    // 禁用的按钮不响应鼠标：提示挂在外层，悬浮仍能看到原因
    const wrapper = confirmBtn().parentElement!
    expect(wrapper.tagName).toBe('SPAN')
    await act(async () => {
      wrapper.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 200))
    })
    expect(document.querySelector('[role="tooltip"]')?.textContent).toBe(
      '确认移种（进罐当天可用）',
    )
  })

  it('shows the function name on hover for an enabled action', async () => {
    await render([faBatch()])
    await act(async () => {
      maintenanceBtn().dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 200))
    })
    expect(document.querySelector('[role="tooltip"]')?.textContent).toBe('标记检修：304A')
  })

  it('adds the secondary seed columns for three-level products', async () => {
    await render([
      faBatch({
        steps: ['seed', 'seed2', 'ferment', 'dump'],
        stage: 'seed2',
        seed: { tank_no: '101', plan_at: '2026-12-04T08:00:00', actual_at: null },
        seed2: { tank_no: '201', plan_at: '2026-12-05T08:00:00', actual_at: null },
        ferment: { tank_no: '301', plan_at: '2026-12-06T20:00:00', actual_at: null },
        dump: { tank_no: '301', plan_at: '2026-12-12T10:00:00', actual_at: null },
        action_tank_no: '301',
        cultured_hours: 4,
      }),
    ])
    expect(headers()).toEqual([
      '批号', '当前阶段', '一级种子罐', '接种时间', '二级种子罐', '进罐时间',
      '发酵罐', '移种时间', '已培养', '计划总周期', '预估放罐', '备注', '操作',
    ])
    const stage = cells(0)[1]!.textContent || ''
    expect(stage).toContain('一级种子 › 二级种子 › 发酵 › 放罐')
    expect(cells(0)[2]!.textContent).toBe('101')
    expect(cells(0)[4]!.textContent).toBe('201')
    expect(cells(0)[5]!.textContent).toBe('12-05 08:00')
  })

  it('shows the empty state when no batch is in progress', async () => {
    await render([])
    expect(container.textContent).toContain('当前没有在途批次')
  })
})
