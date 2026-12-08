/* @vitest-environment happy-dom */
/**
 * 补价+预审合并面板：一次上传双解析、两半独立失败互不影响、各自下载与飞书链接仅预审。
 */
/* eslint-disable @typescript-eslint/no-explicit-any */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { MaterialPriceFillReviewPanel } from './MaterialPriceFillReviewPanel'

const actions = vi.hoisted(() => ({
  previewMaterialPriceFill: vi.fn(),
  downloadFillReview: vi.fn(),
  previewPlanReview: vi.fn(),
}))

vi.mock('@/actions/purchasing', () => actions)

const fillPreviewOk = {
  code: 200,
  message: 'success',
  meta: null,
  data: {
    mapping: {
      sheet_name: 'Sheet1',
      header_row: 1,
      code_column: 1,
      name_column: 2,
      price_column: 4,
      quantity_column: null,
      amount_column: null,
      unit_column: 3,
      workbook_digest: 'digest-1',
    },
    sheet_names: ['Sheet1'],
    mapping_issue: null,
    total_rows: 2,
    matched_rows: 1,
    unmatched_rows: 1,
    headers: ['物料编码', '物料名称', '单位', '单价'],
    rows: [
      {
        row_number: 2,
        material_code: '51012345',
        material_name: '不锈钢球阀',
        matched_code: '51012345',
        material_unit: '个',
        unit: '个',
        unit_price: '36.00',
        source: 'live',
        message: '',
      },
      {
        row_number: 3,
        material_code: '',
        material_name: '神秘物料',
        matched_code: null,
        material_unit: '个',
        unit: '',
        unit_price: null,
        source: 'unmatched',
        message: '编码与名称均未匹配到价格',
      },
    ],
  },
}

const reviewPreviewOk = {
  ok: true,
  data: {
    code: 200,
    message: 'success',
    meta: null,
    data: {
      file_name: '申购单.xlsx',
      sheet_name: '五金',
      header_row: 1,
      rows: [
        {
          row_number: 2,
          material_code: '51012345',
          material_name: '不锈钢球阀',
          spec: 'Q11F DN25 PN16 RF 304 HG',
          unit: '个',
          category: 'valve',
          conclusion: 'skip',
          issues: [],
          suggestion: '',
          notes: [],
        },
        {
          row_number: 3,
          material_code: '',
          material_name: '气动球阀',
          spec: 'DN50',
          unit: '',
          category: 'valve',
          conclusion: 'warn',
          issues: ['公称压力 PN（如 PN16/公称压力16/1.6MPa）'],
          suggestion: '公称压力 PN（如 PN16/公称压力16/1.6MPa）',
          notes: [],
        },
      ],
      skipped_rows: 0,
      counts: { skip: 1, ok: 0, warn: 1, bad: 0 },
    },
  },
}

function buildFile(name = '申购单.xlsx', size = 1024): File {
  return new File([new Uint8Array(size)], name)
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

function render() {
  act(() => {
    root.render(
      <App>
        <MaterialPriceFillReviewPanel />
      </App>,
    )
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

async function flush(times = 4) {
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
  actions.previewMaterialPriceFill.mockReset()
  actions.downloadFillReview.mockReset()
  actions.previewPlanReview.mockReset()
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

describe('MaterialPriceFillReviewPanel', () => {
  it('shows the usage notes before any upload', () => {
    render()
    const text = container.textContent ?? ''
    expect(text).toContain('同时进行补价匹配与阀门法兰预审')
    expect(text).toContain('补价预审_')
    expect(actions.previewMaterialPriceFill).not.toHaveBeenCalled()
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('runs both fill and review previews on one upload', async () => {
    actions.previewMaterialPriceFill.mockResolvedValue(fillPreviewOk)
    actions.previewPlanReview.mockResolvedValue(reviewPreviewOk)
    render()
    triggerUpload(buildFile())
    await flush()

    expect(actions.previewMaterialPriceFill).toHaveBeenCalledTimes(1)
    expect(actions.previewPlanReview).toHaveBeenCalledTimes(1)
    const text = container.textContent ?? ''
    // 补价与预审合并为一张结果表；预审只保留缺项/问题列
    expect(container.querySelectorAll('.ant-table').length).toBe(1)
    expect(text).toContain('已匹配')
    expect(text).toContain('实时入库')
    expect(text).toContain('编码与名称均未匹配到价格')
    expect(text).toContain('通过 1 · 需补 1 · 不通过 0')
    expect(text).toContain('公称压力 PN（如 PN16/公称压力16/1.6MPa）')
    expect(text).not.toContain('通过·直接下单')
  })

  it('keeps review results when fill preview fails', async () => {
    actions.previewMaterialPriceFill.mockResolvedValue({
      code: 422,
      message: '请指定物料列与单价列',
      data: null,
      meta: null,
    })
    actions.previewPlanReview.mockResolvedValue(reviewPreviewOk)
    render()
    triggerUpload(buildFile())
    await flush()

    expect(actions.previewPlanReview).toHaveBeenCalledTimes(1)
    const text = container.textContent ?? ''
    expect(text).toContain('通过 1 · 需补 1 · 不通过 0')
    expect(text).not.toContain('已匹配')
    // 预审半边成功、补价半边失败：生成按钮禁用（缺映射）
    const generateButton = Array.from(container.querySelectorAll('button')).find(
      (item) => item.textContent?.includes('生成并下载'),
    )
    expect(generateButton).not.toBeUndefined()
    expect(generateButton!.disabled).toBe(true)
  })

  it('keeps fill results when review preview fails', async () => {
    actions.previewMaterialPriceFill.mockResolvedValue(fillPreviewOk)
    actions.previewPlanReview.mockResolvedValue({
      ok: false,
      message: '无法识别物料编码列和物料名称列，请检查表头',
    })
    render()
    triggerUpload(buildFile())
    await flush()

    expect(actions.previewMaterialPriceFill).toHaveBeenCalledTimes(1)
    const text = container.textContent ?? ''
    expect(text).toContain('已匹配')
    expect(text).toContain('实时入库')
    // 预审半边失败：生成按钮常驻但禁用，表格只出补价行
    const generateButton = Array.from(container.querySelectorAll('button')).find(
      (item) => item.textContent?.includes('生成并下载'),
    )
    expect(generateButton).not.toBeUndefined()
    expect(generateButton!.disabled).toBe(true)
  })

  it('rejects unsupported file extensions before previewing', async () => {
    render()
    triggerUpload(buildFile('申请书.pdf'))
    await flush()

    expect(document.body.textContent).toContain('仅支持 .xlsx / .xlsm 表格')
    expect(actions.previewMaterialPriceFill).not.toHaveBeenCalled()
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('rejects oversized files before previewing', async () => {
    render()
    triggerUpload(buildFile('申购单.xlsx', 21 * 1024 * 1024))
    await flush()

    expect(document.body.textContent).toContain('表格不能超过')
    expect(actions.previewMaterialPriceFill).not.toHaveBeenCalled()
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('downloads one combined workbook with prices and review conclusions', async () => {
    actions.previewMaterialPriceFill.mockResolvedValue(fillPreviewOk)
    actions.previewPlanReview.mockResolvedValue(reviewPreviewOk)
    actions.downloadFillReview.mockResolvedValue({
      ok: true,
      filename: '补价预审_申购单.xlsx',
      contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      base64: Buffer.from([1, 2, 3]).toString('base64'),
      filledCount: 1,
    })
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('生成并下载')
    await flush()

    expect(actions.downloadFillReview).toHaveBeenCalledTimes(1)
    const sent = actions.downloadFillReview.mock.calls[0][0] as FormData
    expect(sent.get('file')).toBeInstanceOf(File)
    expect(sent.get('only_blank')).toBe('true')
    expect(sent.get('mapping')).toContain('workbook_digest')
  })

  it('reports combined download failure through message', async () => {
    actions.previewMaterialPriceFill.mockResolvedValue(fillPreviewOk)
    actions.previewPlanReview.mockResolvedValue(reviewPreviewOk)
    actions.downloadFillReview.mockResolvedValue({
      ok: false,
      message: '生成失败',
    })
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('生成并下载')
    await flush()

    expect(actions.downloadFillReview).toHaveBeenCalledTimes(1)
  })

  it('reports thrown preview errors through message', async () => {
    actions.previewMaterialPriceFill.mockRejectedValue(new Error('网络中断'))
    actions.previewPlanReview.mockRejectedValue(new Error('网络中断'))
    render()
    triggerUpload(buildFile())
    await flush()

    expect(document.body.textContent).not.toContain('下载预审回填表')
  })
})
