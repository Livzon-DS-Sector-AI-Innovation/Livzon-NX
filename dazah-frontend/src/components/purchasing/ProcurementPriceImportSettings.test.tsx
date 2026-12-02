/* @vitest-environment happy-dom */
/**
 * 采购设置页历史价格导入：预览渲染、年度补选与导入结果。
 */
/* eslint-disable @typescript-eslint/no-explicit-any */

import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { ProcurementPriceImportSettings } from './ProcurementPriceImportSettings'

const actions = vi.hoisted(() => ({
  previewPriceHistoryImport: vi.fn(),
  importPriceHistory: vi.fn(),
}))

vi.mock('@/actions/purchasing', () => actions)

const previewResponse = {
  code: 200,
  message: 'success',
  data: {
    file_name: '2024年采购明细.xlsx',
    total_records: 1,
    ai_used: false,
    estimated_new: 1,
    estimated_update: 0,
    skipped_sheets: [],
    sheets: [
      {
        sheet_name: 'Sheet1',
        header_row: 1,
        recognized_by: 'rules',
        columns: { material_code: 1, material_name: 2, quantity: 3, unit_price: 4 },
        headers: ['物料编码', '物料名称', '数量', '单价'],
        year: 2024,
        record_count: 1,
        samples: [
          {
            material_code: '51019228',
            material_name: '机封,109-18',
            unit: '套',
            unit_price: '30.5',
            quantity: '8',
            amount: '244.0',
          },
        ],
      },
    ],
  },
  meta: null,
}

const previewWithoutYear = {
  ...previewResponse,
  data: {
    ...previewResponse.data,
    sheets: [
      {
        ...previewResponse.data.sheets[0],
        year: null,
        record_count: 0,
        samples: [],
      },
    ],
  },
}

function buildFile(name = '2024年采购明细.xlsx'): File {
  return new File([new Uint8Array(3)], name)
}

let container: HTMLDivElement
let root: Root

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
    ;(globalThis as any).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  }
}

function render(ui: ReactNode = <ProcurementPriceImportSettings />) {
  act(() => {
    root.render(<App>{ui}</App>)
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

function clickButton(label: string) {
  const button = Array.from(container.querySelectorAll('button')).find(
    (item) => item.textContent?.includes(label),
  )
  expect(button).not.toBeUndefined()
  act(() => {
    button!.click()
  })
}

beforeAll(() => {
  mockMatchMedia()
  mockResizeObserver()
})

beforeEach(() => {
  actions.previewPriceHistoryImport.mockReset()
  actions.importPriceHistory.mockReset()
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

describe('ProcurementPriceImportSettings', () => {
  it('previews on upload and renders sheet layout', async () => {
    actions.previewPriceHistoryImport.mockResolvedValue({
      ok: true,
      data: previewResponse,
    })
    render()
    triggerUpload(buildFile())
    await flush()

    expect(actions.previewPriceHistoryImport).toHaveBeenCalledTimes(1)
    const sent = actions.previewPriceHistoryImport.mock.calls[0][0] as FormData
    expect(sent.get('file')).toBeInstanceOf(File)

    const text = container.textContent ?? ''
    expect(text).toContain('Sheet1')
    expect(text).toContain('表头识别')
    expect(text).toContain('2024 年')
    expect(text).toContain('物料编码')
    expect(text).toContain('单价 → 第 4 列 单价')
    expect(text).toContain('51019228')
    expect(text).toContain('预计新增 1')
    clickButton('确认导入')
    // 年度齐全时导入可用但本用例未 mock 导入结果
  })

  it('requires a year for unrecognized sheets before importing', async () => {
    actions.previewPriceHistoryImport.mockResolvedValue({
      ok: true,
      data: previewWithoutYear,
    })
    render()
    triggerUpload(buildFile('采购明细.xlsx'))
    await flush()

    expect(container.textContent).toContain('未识别年度')
    clickButton('确认导入')
    await flush()
    // 未选年度时导入不会被调用
    expect(actions.importPriceHistory).not.toHaveBeenCalled()

    // 选择年度后触发导入
    actions.importPriceHistory.mockResolvedValue({
      ok: true,
      result: {
        file_name: '采购明细.xlsx',
        total_records: 1,
        inserted: 1,
        updated: 0,
        anomaly_flagged: true,
        ai_used: false,
        sheets: [],
        skipped_sheets: [],
      },
    })
    const combo = container.querySelector('.ant-select')
    expect(combo).not.toBeNull()
    await act(async () => {
      combo!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await Promise.resolve()
    })
    await flush()
    const option = Array.from(document.querySelectorAll('.ant-select-item-option')).find(
      (item) => item.textContent === '2023年',
    )
    expect(option).not.toBeUndefined()
    await act(async () => {
      option!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await Promise.resolve()
    })
    await flush()
    clickButton('确认导入')
    await flush()
    expect(actions.importPriceHistory).toHaveBeenCalledTimes(1)
    const sent = actions.importPriceHistory.mock.calls[0][0] as FormData
    const plan = JSON.parse(String(sent.get('sheet_plan')))
    expect(plan[0].year).toBe(2023)
    expect(container.textContent).toContain('新增 1')
  })

  it('reports preview failure through message', async () => {
    actions.previewPriceHistoryImport.mockResolvedValue({
      ok: false,
      message: '未能从表格中识别出价格数据，请检查表头',
      reference: undefined,
    })
    render()
    triggerUpload(buildFile('坏表.xlsx'))
    await flush()
    expect(container.textContent).not.toContain('确认导入')
  })

  it('reports preview rejection through message', async () => {
    actions.previewPriceHistoryImport.mockRejectedValue(new Error('network'))
    render()
    triggerUpload(buildFile('断网.xlsx'))
    await flush()
    expect(container.textContent).not.toContain('确认导入')
  })

  it('rejects non-spreadsheet uploads before previewing', async () => {
    render()
    triggerUpload(buildFile('说明.csv'))
    await flush()
    expect(actions.previewPriceHistoryImport).not.toHaveBeenCalled()

    const oversize = new File([new Uint8Array(26 * 1024 * 1024)], '大表.xlsx')
    triggerUpload(oversize)
    await flush()
    expect(actions.previewPriceHistoryImport).not.toHaveBeenCalled()
  })

  it('reports import failure through message', async () => {
    actions.previewPriceHistoryImport.mockResolvedValue({
      ok: true,
      data: previewResponse,
    })
    actions.importPriceHistory.mockResolvedValue({
      ok: false,
      message: '历史价格导入失败：AI 服务尚未配置',
    })
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('确认导入')
    await flush()
    expect(actions.importPriceHistory).toHaveBeenCalledTimes(1)
    expect(container.textContent).not.toContain('已导入')
  })

  it('reports import rejection through message', async () => {
    actions.previewPriceHistoryImport.mockResolvedValue({
      ok: true,
      data: previewResponse,
    })
    actions.importPriceHistory.mockRejectedValue(new Error('network'))
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('确认导入')
    await flush()
    expect(actions.importPriceHistory).toHaveBeenCalledTimes(1)
    expect(container.textContent).not.toContain('已导入')
  })
})
