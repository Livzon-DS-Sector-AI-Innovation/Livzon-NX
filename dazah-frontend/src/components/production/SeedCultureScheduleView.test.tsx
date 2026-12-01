/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'

import SeedCultureScheduleView from './SeedCultureScheduleView'

const actions = vi.hoisted(() => ({
  getSeedSchedule: vi.fn(),
  generateSeedSchedule: vi.fn(),
  setSeedScheduleTaskDone: vi.fn(),
}))

vi.mock('@/actions/seed-culture', () => actions)

// 组件默认展示当前月（dayjs().format('YYYY-MM')）的任务，夹具日期必须落在
// 运行当月，否则跨月后（如 12 月跑 11 月夹具）列表为空；用每月都有的 05/06/08。
// 与组件同为本地时区，避免 UTC 换日差。
const now = new Date()
const CURRENT_MONTH = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
const TASKS = [
  {
    id: 't1', product_name: '美伐他汀', task_date: `${CURRENT_MONTH}-05`,
    task_type: 'media', label: '配培养基', batch_no: '105', done: false,
  },
  {
    id: 't2', product_name: '美伐他汀', task_date: `${CURRENT_MONTH}-06`,
    task_type: 'transfer', label: '传斜面', batch_no: '105', done: false,
  },
  {
    id: 't3', product_name: '美伐他汀', task_date: `${CURRENT_MONTH}-08`,
    task_type: 'inoculation', label: '种子罐接种', batch_no: 'MV-26100', done: false,
  },
]

function mount(productName = '美伐他汀') {
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  act(() => {
    root.render(<App><SeedCultureScheduleView productName={productName} /></App>)
  })
  return { root, container }
}

describe('SeedCultureScheduleView', () => {
  let root: Root
  let container: HTMLElement

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    vi.clearAllMocks()
  })

  it('renders task list rows with labels and batches', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: TASKS })
    const mounted = mount()
    root = mounted.root
    container = mounted.container
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = document.body.textContent || ''
    expect(text).toContain('配培养基')
    expect(text).toContain('传斜面')
    expect(text).toContain('种子罐接种')
    expect(text).toContain('105')
    expect(text).toContain('从排产生成')
  })

  it('generate button refreshes the list from the archive', async () => {
    actions.getSeedSchedule
      .mockResolvedValueOnce({ code: 200, data: [] })
      .mockResolvedValue({ code: 200, data: TASKS })
    actions.generateSeedSchedule.mockResolvedValue({
      code: 200, data: { created: 3, kept_done: 0 },
    })
    const mounted = mount()
    root = mounted.root
    container = mounted.container
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const btn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('从排产生成'),
    )
    expect(btn).toBeTruthy()
    await act(async () => {
      btn?.click()
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(actions.generateSeedSchedule).toHaveBeenCalledWith('美伐他汀')
    const text = document.body.textContent || ''
    expect(text).toContain('配培养基')
  })

  it('checking a task calls the done API and updates the row', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: TASKS })
    actions.setSeedScheduleTaskDone.mockResolvedValue({
      code: 200, data: { ...TASKS[0], done: true },
    })
    const mounted = mount()
    root = mounted.root
    container = mounted.container
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const checkbox = container.querySelector(
      'input[type=checkbox]',
    ) as HTMLInputElement
    expect(checkbox).toBeTruthy()
    await act(async () => {
      checkbox.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.setSeedScheduleTaskDone).toHaveBeenCalledWith('t1', true)
  })

  it('shows a placeholder for products without a template', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: [] })
    const mounted = mount('多拉菌素')
    root = mounted.root
    container = mounted.container
    await act(async () => {
      await new Promise((r) => setTimeout(r, 40))
    })
    const text = document.body.textContent || ''
    expect(text).toContain('多拉菌素的排产模板暂未接入')
    expect(actions.getSeedSchedule).not.toHaveBeenCalled()
  })
})
