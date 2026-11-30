/* @vitest-environment happy-dom */
/**
 * 五金计划库存核对页：真实 antd 渲染，mock 核对与下载入口，验证汇总表、
 * 建议采购数量、红底行、失败反馈与结果下载。
 */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { HardwarePlanCheckClient } from './HardwarePlanCheckClient'

const actions = vi.hoisted(() => ({
  checkHardwarePlanStock: vi.fn(),
  downloadHardwarePlanResult: vi.fn(),
}))

vi.mock('@/actions/purchasing', () => actions)

const IN_STOCK_ROW_SELECTOR = 'tr.hardware-plan-in-stock-row'

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function mockMatchMedia() {
  window.matchMedia =
    window.matchMedia ??
    ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
}

function mockResizeObserver() {
  if (!('ResizeObserver' in globalThis)) {
    Object.defineProperty(globalThis, 'ResizeObserver', {
      value: ResizeObserverStub,
      configurable: true,
      writable: true,
    })
  }
}

function group(
  rowNumber: number,
  overrides: Record<string, unknown>,
) {
  return {
    material_code: `5101922${rowNumber}`,
    material_name: `物料${rowNumber}`,
    specs: [],
    unit: '套',
    requested_quantity: '10',
    departments: ['污水处理车间'],
    row_numbers: [rowNumber],
    stock_locations: [],
    stock_total: null,
    stock_unit: '套',
    stock_status: 'no_stock',
    suggested_purchase: '10',
    stock_remark: '无库存，建议按计划采购 10套',
    matched_code: `5101922${rowNumber}`,
    match_type: 'code',
    ...overrides,
  }
}

function planResponse(overrides: Record<string, unknown> = {}) {
  return {
    ok: true,
    data: {
      code: 200,
      message: 'success',
      data: {
        file_name: '12月计划.xlsx',
        sheet_name: '五金',
        title: '2026年12月各部门五金申购计划汇总',
        period: '2026-12',
        recognized_by: 'rule',
        rows: [
          group(1, {
            stock_status: 'enough',
            stock_total: '20',
            suggested_purchase: '0',
            stock_remark: '有库存：101-2车间 20把（合计 20把）；库存充足，无需采购',
            departments: ['污水处理车间', '动力科'],
          }),
          group(2, {
            stock_status: 'partial',
            stock_total: '3',
            suggested_purchase: '7',
            stock_remark: '有库存：103车间 3套（合计 3套）；库存不足，建议采购 7套',
          }),
          group(3, {
            stock_status: 'unit_mismatch',
            suggested_purchase: '4',
            stock_remark:
              '有库存：201-2车间 12片（库存单位与计划单位不一致，无法抵扣，请人工核对）',
          }),
          group(4, {
            material_code: '',
            match_type: null,
            matched_code: null,
            stock_status: 'unverified',
            stock_remark: '未核对：无物料编码，建议按计划采购 6个',
          }),
        ],
        total_rows: 7,
        group_count: 4,
        enough_groups: 1,
        partial_groups: 1,
        no_stock_groups: 0,
        unit_mismatch_groups: 1,
        unverified_groups: 1,
        stock_synced_at: '2026-11-30T00:18:00Z',
        unsynced_locations: [],
        ...overrides,
      },
      meta: null,
    },
  }
}

function expectedSyncedTime() {
  const synced = new Date('2026-11-30T00:18:00Z')
  const pad = (part: number) => String(part).padStart(2, '0')
  return `${synced.getFullYear()}-${pad(synced.getMonth() + 1)}-${pad(
    synced.getDate(),
  )} ${pad(synced.getHours())}:${pad(synced.getMinutes())}`
}

function buildPlanFile(name = '12月计划.xlsx', size = 3): File {
  const file = new File([new Uint8Array(size)], name, {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

let container: HTMLDivElement
let root: Root

beforeAll(() => {
  mockMatchMedia()
  mockResizeObserver()
})

beforeEach(() => {
  actions.checkHardwarePlanStock.mockReset()
  actions.downloadHardwarePlanResult.mockReset()
  actions.checkHardwarePlanStock.mockResolvedValue(planResponse())
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => {
    root.unmount()
  })
  container.remove()
})

function render() {
  act(() => {
    root.render(<App>{<HardwarePlanCheckClient />}</App>)
  })
}

function triggerUpload(file: File) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')
  expect(input).not.toBeNull()
  Object.defineProperty(input!, 'files', { value: [file] })
  act(() => {
    input!.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

async function flush(times = 3) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      await Promise.resolve()
    })
  }
}

function buttonWith(label: string) {
  return Array.from(container.querySelectorAll('button')).find((item) =>
    item.textContent?.includes(label),
  )
}

describe('HardwarePlanCheckClient', () => {
  it('uploads the plan once and renders the grouped summary table', async () => {
    render()
    expect(container.textContent).toContain('点击或拖拽五金月计划到此处')

    triggerUpload(buildPlanFile())
    await flush()

    expect(actions.checkHardwarePlanStock).toHaveBeenCalledTimes(1)
    const sent = actions.checkHardwarePlanStock.mock.calls[0][0] as FormData
    expect(sent.get('file')).toBeInstanceOf(File)
    const text = container.textContent ?? ''
    // 汇总视图的关键列
    expect(text).toContain('物料编码')
    expect(text).toContain('合计请购数量')
    expect(text).toContain('申购部门')
    expect(text).toContain('建议采购数量')
    expect(text).toContain('库存情况')
    // 汇总行与状态标签
    expect(text).toContain('污水处理车间、动力科')
    expect(text).toContain('库存充足')
    expect(text).toContain('部分库存')
    expect(text).toContain('单位不一致')
    expect(text).toContain('未核对')
    // 库存抵扣结论写进说明文字
    expect(text).toContain('库存不足，建议采购 7套')
    expect(text).toContain('无需采购')
    // 有库存的行（充足 + 部分）标红
    expect(container.querySelectorAll(IN_STOCK_ROW_SELECTOR)).toHaveLength(2)
  })

  it('summarizes detail rows, groups and the stock data time', async () => {
    render()
    triggerUpload(buildPlanFile())
    await flush()

    expect(container.textContent).toContain(
      `明细 7 行，汇总 4 项（库存充足 1、部分采购 1、无库存 0、单位不一致 1、未核对 1）；库存数据截至 ${expectedSyncedTime()}`,
    )
  })

  it('lists warehouse locations that are not synced yet', async () => {
    actions.checkHardwarePlanStock.mockResolvedValue(
      planResponse({ unsynced_locations: ['热动站', '仓库'] }),
    )
    render()
    triggerUpload(buildPlanFile())
    await flush()

    expect(container.textContent).toContain('未同步地点：热动站、仓库')
  })

  it('rejects unsupported and oversized files before calling the action', async () => {
    render()
    triggerUpload(buildPlanFile('计划.csv'))
    triggerUpload(buildPlanFile('计划.xlsm'))
    triggerUpload(buildPlanFile('超大.xlsx', 21 * 1024 * 1024))
    await flush()

    expect(actions.checkHardwarePlanStock).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('请上传 xlsx 或 xls 格式的五金月计划')
    expect(document.body.textContent).toContain('表格不能超过 20MB')
    expect(container.textContent).not.toContain('库存情况')
  })

  it('keeps the failure reason on the page and offers a retry', async () => {
    actions.checkHardwarePlanStock.mockResolvedValueOnce({
      ok: false,
      message: '仓储五金库存尚未同步，请先在仓储模块完成五金库存同步',
    })
    render()
    triggerUpload(buildPlanFile())
    await flush()

    expect(document.body.textContent).toContain('仓储五金库存尚未同步')
    // 失败原因常驻在容器里（红色文字），不只是会消失的弹出提示
    expect(container.textContent).toContain('仓储五金库存尚未同步')
    expect(container.querySelector('.text-\\[var\\(--color-error\\)\\]')).not.toBeNull()
    const retry = buttonWith('重新核对')
    expect(retry).toBeDefined()
    expect(buttonWith('下载核对结果')).toBeUndefined()

    await act(async () => {
      retry?.click()
      await Promise.resolve()
    })
    await flush()

    expect(actions.checkHardwarePlanStock).toHaveBeenCalledTimes(2)
    expect(container.textContent).toContain('汇总 4 项')
  })

  it('downloads the annotated workbook through the result action', async () => {
    const createObjectURL = vi.fn(() => 'blob:mock')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(globalThis.URL, 'createObjectURL', {
      value: createObjectURL,
      configurable: true,
      writable: true,
    })
    Object.defineProperty(globalThis.URL, 'revokeObjectURL', {
      value: revokeObjectURL,
      configurable: true,
      writable: true,
    })
    actions.downloadHardwarePlanResult.mockResolvedValue({
      ok: true,
      filename: '核对_12月计划.xlsx',
      base64: 'UEsDBA==',
    })
    render()
    triggerUpload(buildPlanFile())
    await flush()

    const download = buttonWith('下载核对结果')
    expect(download).toBeDefined()
    await act(async () => {
      download?.click()
      await Promise.resolve()
    })
    await flush()

    expect(actions.downloadHardwarePlanResult).toHaveBeenCalledTimes(1)
    const sent = actions.downloadHardwarePlanResult.mock.calls[0][0] as FormData
    expect(sent.get('file')).toBeInstanceOf(File)
    expect(createObjectURL).toHaveBeenCalled()
    // 下载失败时原因留在页面上
  })

  it('shows the download failure on the page', async () => {
    actions.downloadHardwarePlanResult.mockResolvedValue({
      ok: false,
      message: '老版 .xls 无法原样导出，请用 Excel 另存为 .xlsx 后重新上传',
    })
    render()
    triggerUpload(buildPlanFile())
    await flush()

    await act(async () => {
      buttonWith('下载核对结果')?.click()
      await Promise.resolve()
    })
    await flush()

    expect(document.body.textContent).toContain('老版 .xls 无法原样导出')
    expect(container.textContent).toContain('老版 .xls 无法原样导出')
  })

  it('reports an unexpected check failure without a retry loop', async () => {
    actions.checkHardwarePlanStock.mockRejectedValueOnce(new Error('boom'))
    render()
    triggerUpload(buildPlanFile())
    await flush()

    expect(document.body.textContent).toContain('库存核对未完成，请稍后重试')
    expect(container.textContent).not.toContain('库存情况')
  })

  it('treats a success payload without a result as a failure', async () => {
    actions.checkHardwarePlanStock.mockResolvedValueOnce({
      ok: true,
      data: { code: 200, message: 'success', data: null },
    })
    render()
    triggerUpload(buildPlanFile())
    await flush()

    expect(document.body.textContent).toContain('库存核对结果无法解析')
    expect(container.textContent).not.toContain('库存情况')
  })
})
