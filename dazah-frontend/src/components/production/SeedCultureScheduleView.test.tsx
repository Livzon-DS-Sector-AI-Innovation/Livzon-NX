/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import SeedCultureScheduleView from './SeedCultureScheduleView'
import { useAuthStore } from '@/stores/auth'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'

const actions = vi.hoisted(() => ({
  getSeedSchedule: vi.fn(),
  generateSeedSchedule: vi.fn(),
}))

vi.mock('@/actions/page-export', () => ({ authorizePageExport: vi.fn().mockResolvedValue(true) }))
vi.mock('@/actions/seed-culture', () => actions)

// 2026-12：105/106 批 → 配 12-01、传 12-02、接种 12-14（440）
const TASKS = [
  {
    id: 't1', product_name: '美伐他汀', task_date: '2026-12-01',
    task_type: 'media', label: '配培养基', batch_no: '105/106', quantity: null,
  },
  {
    id: 't2', product_name: '美伐他汀', task_date: '2026-12-02',
    task_type: 'transfer', label: '传斜面', batch_no: '105/106', quantity: null,
  },
  {
    id: 't3', product_name: '美伐他汀', task_date: '2026-12-14',
    task_type: 'inoculation', label: '种子罐接种', batch_no: 'MV-26105/106',
    quantity: 440,
  },
]

// 追加：12-20 接种 MV-26007（红底系列）、接种量 220（红字）
const EXPORT_TASKS = [
  ...TASKS,
  {
    id: 't4', product_name: '美伐他汀', task_date: '2026-12-18',
    task_type: 'transfer', label: '传斜面', batch_no: '007', quantity: null,
  },
  {
    id: 't5', product_name: '美伐他汀', task_date: '2026-12-20',
    task_type: 'inoculation', label: '种子罐接种', batch_no: 'MV-26007',
    quantity: 220,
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

async function settle(ms = 60) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms))
  })
}

/** 月历数据行的行头（跳过 antd 的测量行） */
function rowHeaders(): string[] {
  return Array.from(document.querySelectorAll('.ant-table-tbody tr'))
    .map((tr) => tr.querySelector('td')?.textContent?.trim() ?? '')
    .filter((text) => ['配', '传', '上', '种子罐', '接种量'].includes(text))
}

describe('SeedCultureScheduleView', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    setProductionAdminForTest()
    // 固定系统时间：视图默认显示"当月"，避免测试随运行日期漂移
    vi.useFakeTimers({ now: new Date('2026-12-15T10:00:00'), toFake: ['Date'] })
  })

  afterEach(() => {
    act(() => root.unmount())
    clearProductionAuthForTest()
    container?.remove()
    vi.restoreAllMocks()
    vi.clearAllMocks()
    vi.useRealTimers()
  })

  it('renders a calendar with template row headers and batch numbers', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: TASKS })
    const mounted = mount()
    root = mounted.root
    container = mounted.container
    await settle()

    // 表头与现场排产模板同款
    expect(document.body.textContent).toContain('2026年12月01日～2026年12月31日103发酵美伐计划')
    expect(rowHeaders()).toEqual(['配', '传', '种子罐', '接种量'])
    // 格内只显示批次号（不带"配/传"前缀）
    expect(document.body.textContent).toContain('105/106')
    expect(document.body.textContent).toContain('MV-26105/106')
    expect(document.body.textContent).toContain('440')
    expect(document.body.textContent).toContain('从排产生成')
    expect(document.body.textContent).toContain('导出Excel')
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
    await settle()
    const btn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('从排产生成'),
    )
    expect(btn).toBeTruthy()
    await act(async () => {
      btn?.click()
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(actions.generateSeedSchedule).toHaveBeenCalledWith('美伐他汀')
    expect(document.body.textContent).toContain('105/106')
  })

  it('labels the transfer row as 上 for 霉酚酸 and explains its own rule', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: [] })
    const mounted = mount('霉酚酸')
    root = mounted.root
    container = mounted.container
    await settle()

    const text = document.body.textContent || ''
    expect(text).toContain('2026年12月01日～2026年12月31日MC菌种排产')
    expect(rowHeaders()).toEqual(['配', '上', '种子罐', '接种量'])
    // 规则注释按品种区分：不出现美伐的"传斜面 = 13 天"
    expect(text).toContain('上摇床 = 接种日期前 2 天')
    expect(text).toContain('两天一配')
    expect(text).not.toContain('传斜面 = 接种日期前 13 天')
  })

  it('checks export separately from generation when the grant changes', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: TASKS })
    const mounted = mount()
    root = mounted.root
    container = mounted.container
    await settle()
    for (const allowed of [false, true, false]) {
      act(() => useAuthStore.getState().setUser({
        id: 'operator', name: '操作员', role: 'user',
        page_permissions: [{
          page_key: 'production:batches:workshop-101-1', module_code: 'production',
          permissions: ['access', 'query', 'operate'], sensitive_actions: allowed ? ['sensitive_export'] : [],
          data_scope: { scope_type: 'all', department_ids: [] }, source: 'role', source_role_names: [],
        }],
      }))
      const buttons = Array.from(container.querySelectorAll('button'))
      expect(buttons.find(b => b.textContent?.includes('导出Excel'))?.disabled).toBe(!allowed)
      expect(buttons.find(b => b.textContent?.includes('从排产生成'))?.disabled).toBe(false)
    }
  })

  it('exports the current month as a styled Excel workbook matching the template', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: EXPORT_TASKS })
    const blobs: Blob[] = []
    let downloadName = ''
    vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
      blobs.push(blob as Blob)
      return 'blob:mock'
    })
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloadName = this.download
    })

    const mounted = mount()
    root = mounted.root
    container = mounted.container
    await settle()
    const btn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('导出Excel'),
    )
    expect(btn).toBeTruthy()
    expect(btn?.disabled).toBe(false)
    await act(async () => {
      btn?.click()
      await vi.waitFor(() => expect(blobs).toHaveLength(1), { timeout: 4000 })
    })

    // 触发了一次下载，文件名 = 模板标题_月份
    expect(blobs).toHaveLength(1)
    expect(downloadName).toBe('103发酵美伐计划_2026-12.xlsx')

    // 用真 ExcelJS 读回，逐项核对内容与样式
    const ExcelJS = await import('exceljs')
    const wb = new ExcelJS.Workbook()
    await wb.xlsx.load(await blobs[0].arrayBuffer())
    const ws = wb.getWorksheet('菌种排产')
    expect(ws).toBeTruthy()

    // 标题：跨整行合并、居中、不加粗
    expect(ws!.getCell('A1').value).toBe('2026年12月01日～2026年12月31日103发酵美伐计划')
    expect(ws!.model.merges).toContain('A1:AF1')
    expect(ws!.getCell('A1').alignment?.horizontal).toBe('center')
    expect(ws!.getCell('A1').alignment?.vertical).toBe('middle')
    expect(ws!.getCell('A1').font?.bold).toBeFalsy()

    // 日期行 1~31（12 月 31 天）与四个行头
    expect(ws!.getCell('B2').value).toBe(1)
    expect(ws!.getCell('AF2').value).toBe(31)
    expect(ws!.getCell('AG2').value).toBeNull()
    expect(['A3', 'A4', 'A5', 'A6'].map((c) => ws!.getCell(c).value)).toEqual([
      '配', '传', '种子罐', '接种量',
    ])

    // 内容落在正确的日期列（列 = 日 + 1）
    expect(ws!.getCell('B3').value).toBe('105/106') // 12-01 配
    expect(ws!.getCell('C4').value).toBe('105/106') // 12-02 传
    expect(ws!.getCell('S4').value).toBe('007') // 12-18 传
    expect(ws!.getCell('O5').value).toBe('MV-26105/106') // 12-14 接种
    expect(ws!.getCell('O6').value).toBe('440')
    expect(ws!.getCell('U5').value).toBe('MV-26007') // 12-20 接种（红底系列）
    expect(ws!.getCell('U6').value).toBe('220')
    // 空白日期格留空
    expect(ws!.getCell('D3').value).toBeNull()

    // 红底白字（MV-26005~008 系列）/ 红字（非 440 接种量）
    const u5fill = ws!.getCell('U5').fill
    if (!u5fill || u5fill.type !== 'pattern') throw new Error('U5 应为 pattern 填充')
    expect(u5fill.fgColor?.argb).toBe('FFE8412F')
    expect(ws!.getCell('U5').font?.color?.argb).toBe('FFFFFFFF')
    const o5fill = ws!.getCell('O5').fill
    if (o5fill && o5fill.type === 'pattern') {
      expect(o5fill.fgColor?.argb).not.toBe('FFE8412F')
    }
    expect(ws!.getCell('U6').font?.color?.argb).toBe('FFE8412F')
    expect(ws!.getCell('O6').font?.color?.argb).not.toBe('FFE8412F')

    // 行高：日期 40 / 配 45 / 传 45 / 种子罐 60 / 接种量 30；列宽统一（已补偿换算差）
    expect([2, 3, 4, 5, 6].map((r) => ws!.getRow(r).height)).toEqual([40, 45, 45, 60, 30])
    expect(ws!.getColumn(1).width).toBe(6.33)
    expect(ws!.getColumn(2).width).toBe(6.33)
    expect(ws!.getColumn(32).width).toBe(6.33)

    // 全部内容上下居中；空白格也有边框
    expect(ws!.getCell('B2').alignment?.vertical).toBe('middle')
    expect(ws!.getCell('A3').alignment?.vertical).toBe('middle')
    expect(ws!.getCell('O6').alignment?.vertical).toBe('middle')
    expect(ws!.getCell('D3').border?.top?.style).toBe('thin')
    expect(ws!.getCell('B3').border?.left?.style).toBe('thin')
    expect(ws!.getCell('B2').border?.top?.style).toBe('thin')
  })

  it('shows a placeholder for products without a template', async () => {
    actions.getSeedSchedule.mockResolvedValue({ code: 200, data: [] })
    const mounted = mount('多拉菌素')
    root = mounted.root
    container = mounted.container
    await settle(40)
    const text = document.body.textContent || ''
    expect(text).toContain('多拉菌素的排产模板暂未接入')
    expect(actions.getSeedSchedule).not.toHaveBeenCalled()
  })
})
