/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import dayjs from 'dayjs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ScheduleTodoPanel, { type AnomalyRegisterTarget } from './ScheduleTodoPanel'
import type { ScheduleTodoChange, ScheduleTodoDraft, ScheduleTodoMissing } from '@/types/production'

const draft = (overrides: Partial<ScheduleTodoDraft> = {}): ScheduleTodoDraft => ({
  note_key: 'note-1',
  text: '303A异常，5号减一批查罐',
  event_date: '2025-12-05',
  tank_no: '303A',
  stage: null,
  stage_label: null,
  cut_count: 1,
  status: 'pending',
  status_label: '待确认',
  ...overrides,
})

const change = (overrides: Partial<ScheduleTodoChange> = {}): ScheduleTodoChange => ({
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
  repeat: 2,
  recorded_at: '2026-12-08T01:30:00+08:00',
  recorded_by_name: null,
  source_label: '自动同步',
  ...overrides,
})

const missing = (overrides: Partial<ScheduleTodoMissing> = {}): ScheduleTodoMissing => ({
  event_date: '2026-12-06',
  batch_no: 'FA26315',
  tank_no: '304A',
  planned_time: '21:00',
  ...overrides,
})

let root: Root
let container: HTMLElement

async function renderPanel(
  props: Partial<Parameters<typeof ScheduleTodoPanel>[0]> & { drafts?: ScheduleTodoDraft[] } = {},
) {
  const base = {
    drafts: [] as ScheduleTodoDraft[],
    changes: [] as ScheduleTodoChange[],
    missing: [] as ScheduleTodoMissing[],
    canOperate: true,
    onRegister: vi.fn(),
    onDismissNote: vi.fn(),
    onRestoreNote: vi.fn(),
    onDismissChange: vi.fn(),
    ...props,
  }
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root.render(
      <App>
        <ScheduleTodoPanel {...base} />
      </App>,
    )
  })
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30))
  })
  return base
}

function buttonByText(text: string, scope: ParentNode = container): HTMLButtonElement | null {
  return (
    Array.from(scope.querySelectorAll('button')).find(
      (btn) => btn.textContent?.replace(/\s/g, '') === text,
    ) ?? null
  )
}

async function click(element: HTMLElement | null, wait = 30) {
  expect(element).not.toBeNull()
  await act(async () => {
    element!.click()
    await new Promise((resolve) => setTimeout(resolve, wait))
  })
}

/** 确认类操作（忽略 / 不用处理）先弹出确认气泡，再点气泡里的确认按钮 */
async function confirmPopover(okText: string) {
  const ok = Array.from(document.querySelectorAll('button')).find(
    (btn) => btn.textContent?.replace(/\s/g, '') === okText && !container.contains(btn),
  )
  expect(ok, `气泡里的「${okText}」按钮应已出现`).toBeTruthy()
  await click(ok as HTMLElement, 30)
}

beforeEach(() => {
  document.body.innerHTML = ''
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
  document.querySelectorAll('.ant-popover').forEach((node) => node.remove())
})

describe('ScheduleTodoPanel', () => {
  it('没有任何待处理事项时不渲染', async () => {
    await renderPanel()
    expect(container.querySelector('[data-testid="schedule-todo-panel"]')).toBeNull()
  })

  it('列出待确认的减批备注：日期、罐号、减了几批、原文', async () => {
    await renderPanel({
      drafts: [
        draft(),
        draft({ note_key: 'note-2', text: '302A/304A异常，15.16号减2批查罐拆洗', event_date: '2025-12-15', tank_no: '302A/304A', cut_count: 1 }),
        draft({ note_key: 'note-2', text: '302A/304A异常，15.16号减2批查罐拆洗', event_date: '2025-12-16', tank_no: '302A/304A', cut_count: 1 }),
        draft({ note_key: 'note-3', text: '303A异常，减一批查罐', event_date: null, stage: 'seed', stage_label: '种子', cut_count: null }),
      ],
    })
    const rows = container.querySelectorAll('[data-testid="todo-row"]')
    expect(rows).toHaveLength(4)
    const text = container.textContent ?? ''
    expect(text).toContain('待确认的备注')
    expect(text).toContain('2025-12-05')
    expect(text).toContain('减 1 批')
    expect(text).toContain('303A异常，5号减一批查罐')
    // 同一句备注涉及两天：提醒分别登记
    expect(text).toContain('这条备注涉及 2 天，请分别登记')
    // 读不出日期、分不清几批的：明确写出来，不留空白
    expect(text).toContain('日期待定')
    expect(text).toContain('减批')
    expect(text).toContain('种子')
  })

  it('点「登记异常」把日期、罐号、阶段、减批类型和备注原文带给登记窗口', async () => {
    const props = await renderPanel({ drafts: [draft()] })
    await click(buttonByText('登记异常'))
    expect(props.onRegister).toHaveBeenCalledWith({
      date: '2025-12-05',
      batchNo: null,
      stage: null,
      tankNo: '303A',
      type: 'reduced',
      reason: '303A异常，5号减一批查罐',
      noteKey: 'note-1',
    } satisfies AnomalyRegisterTarget)
  })

  it('「忽略」先确认，确认后才回调；取消不动', async () => {
    const props = await renderPanel({ drafts: [draft()] })
    await click(buttonByText('忽略'), 200)
    expect(props.onDismissNote).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('同一条备注以后换表不再提示')
    await confirmPopover('取消')
    expect(props.onDismissNote).not.toHaveBeenCalled()

    await click(buttonByText('忽略'), 200)
    await confirmPopover('忽略')
    expect(props.onDismissNote).toHaveBeenCalledWith(expect.objectContaining({ note_key: 'note-1' }))
  })

  it('列出待处理的变动：日期、变动、批号、来源与时间；补录原因带批号和阶段', async () => {
    const props = await renderPanel({
      changes: [
        change(),
        change({
          id: 'change-2',
          event_date: '2026-12-06',
          batch_no: 'FA26315',
          change_kind: 'moved',
          change_label: '调整',
          new_tank_no: '302A',
          old_at: '2026-12-06T21:00:00',
          new_at: '2026-12-06T22:00:00',
          repeat: 1,
          recorded_by_name: '排产员',
          source_label: '排产员',
        }),
      ],
    })
    const text = container.textContent ?? ''
    expect(text).toContain('待处理的变动')
    expect(text).toContain('FA26314')
    expect(text).toContain('共 2 处')
    // 换表时间跟随运行环境时区，用同样的方式求期望值
    const clock = (value: string) => dayjs(value).format('MM-DD HH:mm')
    expect(text).toContain(`自动同步 ${clock('2026-12-08T01:30:00+08:00')}`)
    // 调整：原时刻 → 新时刻（改到的罐号）
    expect(text).toContain('12-06 21:00 → 12-06 22:00')
    expect(text).toContain('改到 302A')
    expect(text).toContain(`排产员 ${clock('2026-12-08T01:30:00+08:00')}`)

    await click(buttonByText('补录原因'))
    expect(props.onRegister).toHaveBeenLastCalledWith(
      expect.objectContaining({
        date: '2026-12-05',
        batchNo: 'FA26314',
        stage: 'ferment',
        tankNo: '303A',
        type: 'reduced',
        noteKey: null,
      }),
    )
  })

  it('「不用处理」先确认，确认后才回调', async () => {
    const props = await renderPanel({ changes: [change()] })
    await click(buttonByText('不用处理'), 200)
    expect(props.onDismissChange).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('标记后不再提示补录原因')
    await confirmPopover('不用处理')
    expect(props.onDismissChange).toHaveBeenCalledWith(expect.objectContaining({ id: 'change-1' }))
  })

  it('列出待补录的进罐：批号、罐号、安排时刻；补录原因带发酵阶段', async () => {
    const props = await renderPanel({ missing: [missing(), missing({ batch_no: 'FA26316', tank_no: null, planned_time: null })] })
    const text = container.textContent ?? ''
    expect(text).toContain('待补录的进罐')
    expect(text).toContain('漏录')
    expect(text).toContain('FA26315')
    expect(text).toContain('安排 21:00 进罐，没有进罐记录，也没登记原因')
    // 没写罐号、只有日期的：写明"罐号未定"，不显示空时刻
    expect(text).toContain('罐号未定')
    expect(text).toContain('FA26316')

    await click(buttonByText('补录原因'))
    expect(props.onRegister).toHaveBeenLastCalledWith(
      expect.objectContaining({
        date: '2026-12-06',
        batchNo: 'FA26315',
        stage: 'ferment',
        tankNo: '304A',
        type: null,
        noteKey: null,
      }),
    )
  })

  it('已忽略的备注收在折叠区里，展开后可以恢复', async () => {
    const props = await renderPanel({
      drafts: [draft({ status: 'dismissed', status_label: '已忽略' })],
    })
    // 折叠着：只占一行标题，不再提供"登记异常"
    expect(container.textContent).toContain('已忽略的备注')
    expect(buttonByText('登记异常')).toBeNull()

    await click(container.querySelector('.ant-collapse-header') as HTMLElement, 200)
    expect(container.textContent).toContain('303A异常，5号减一批查罐')

    await click(buttonByText('恢复'))
    expect(props.onRestoreNote).toHaveBeenCalledWith(expect.objectContaining({ note_key: 'note-1' }))
  })

  it('没有操作权限时只列事项，不显示任何操作按钮', async () => {
    await renderPanel({
      canOperate: false,
      drafts: [draft()],
      changes: [change()],
      missing: [missing()],
    })
    expect(container.querySelectorAll('[data-testid="todo-row"]')).toHaveLength(3)
    expect(container.querySelectorAll('button')).toHaveLength(0)
  })
})
