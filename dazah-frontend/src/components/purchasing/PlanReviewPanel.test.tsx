/* @vitest-environment happy-dom */
/**
 * 申购单预审面板：上传/链接触发预审、结论表渲染、回填下载与失败提示。
 */
/* eslint-disable @typescript-eslint/no-explicit-any */

import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { PlanReviewPanel } from './PlanReviewPanel'

const actions = vi.hoisted(() => ({
  previewPlanReview: vi.fn(),
  downloadPlanReview: vi.fn(),
}))

vi.mock('@/actions/purchasing', () => actions)

const previewOk = {
  ok: true,
  data: {
    code: 200,
    message: 'success',
    data: {
      file_name: '申购单.xlsx',
      sheet_name: '五金',
      header_row: 1,
      rows: [
        {
          row_number: 2,
          material_code: '51019228',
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
          issues: ['公称压力 PN（也可写 MPa/公斤）'],
          suggestion: '公称压力 PN（也可写 MPa/公斤）',
          notes: [],
        },
      ],
      skipped_rows: 0,
      counts: { skip: 1, ok: 0, warn: 1, bad: 0 },
    },
    meta: null,
  },
}

function buildFile(name = '申购单.xlsx'): File {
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

function render() {
  act(() => {
    root.render(
      <App>
        <PlanReviewPanel />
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
  if (!('ResizeObserver' in globalThis)) {
    ;(globalThis as any).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  }
})

beforeEach(() => {
  actions.previewPlanReview.mockReset()
  actions.downloadPlanReview.mockReset()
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

describe('PlanReviewPanel', () => {
  it('shows the usage notes before any upload', () => {
    render()
    const text = container.textContent ?? ''
    expect(text).toContain('飞书电子表格链接')
    expect(text).toContain('仅审核阀门与法兰')
    expect(text).toContain('预审回填.xlsx')
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('previews on upload and renders row conclusions', async () => {
    actions.previewPlanReview.mockResolvedValue(previewOk)
    render()
    triggerUpload(buildFile())
    await flush()

    expect(actions.previewPlanReview).toHaveBeenCalledTimes(1)
    const text = container.textContent ?? ''
    expect(text).toContain('五金')
    expect(text).toContain('通过·直接下单')
    expect(text).toContain('缺项')
    expect(text).toContain('51019228')
    expect(text).toContain('通过 1 · 需补 1 · 不通过 0')
    expect(text).toContain('公称压力 PN（也可写 MPa/公斤）')
  })

  it('renders result table without the removed suspected-code column', async () => {
    actions.previewPlanReview.mockResolvedValue(previewOk)
    render()
    triggerUpload(buildFile())
    await flush()

    const headers = [...container.querySelectorAll('.ant-table-thead th')].map(
      (th) => th.textContent ?? '',
    )
    expect(headers).toContain('行号')
    expect(headers).toContain('缺项/问题')
    expect(headers).toContain('建议写法')
    expect(headers).not.toContain('疑似编码')
  })

  it('reports preview failure through message', async () => {
    actions.previewPlanReview.mockResolvedValue({
      ok: false,
      message: '无法识别物料编码列和物料名称列，请检查表头',
      reference: undefined,
    })
    render()
    triggerUpload(buildFile('坏表.xlsx'))
    await flush()
    expect(container.textContent).not.toContain('下载预审回填表')
  })

  it('downloads the filled workbook after review', async () => {
    actions.previewPlanReview.mockResolvedValue(previewOk)
    actions.downloadPlanReview.mockResolvedValue({
      ok: true,
      filename: '申购单-预审回填.xlsx',
      base64: Buffer.from([1, 2, 3]).toString('base64'),
    })
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('下载预审回填表')
    await flush()
    expect(actions.downloadPlanReview).toHaveBeenCalledTimes(1)
    const sent = actions.downloadPlanReview.mock.calls[0][0] as FormData
    expect(sent.get('file')).toBeInstanceOf(File)
  })

  it('reports download failure through message', async () => {
    actions.previewPlanReview.mockResolvedValue(previewOk)
    actions.downloadPlanReview.mockResolvedValue({
      ok: false,
      message: '预审回填表下载失败',
    })
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('下载预审回填表')
    await flush()
    expect(actions.downloadPlanReview).toHaveBeenCalledTimes(1)
  })

  it('previews by feishu sheet link', async () => {
    actions.previewPlanReview.mockResolvedValue(previewOk)
    render()
    const input = container.querySelector<HTMLInputElement>('input.ant-input')
    expect(input).not.toBeNull()
    const setValue = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      'value',
    )?.set
    await act(async () => {
      setValue!.call(input!, 'https://example.feishu.cn/sheets/IoAbCdEf')
      input!.dispatchEvent(new Event('input', { bubbles: true }))
      await Promise.resolve()
    })
    clickButton('预审该表')
    await flush()
    expect(actions.previewPlanReview).toHaveBeenCalledTimes(1)
    const sent = actions.previewPlanReview.mock.calls[0][0] as FormData
    expect(sent.get('sheet_url')).toBe('https://example.feishu.cn/sheets/IoAbCdEf')
  })

  it('reports non-200 business payload through message and clears preview', async () => {
    actions.previewPlanReview.mockResolvedValue({
      ok: true,
      data: { code: 500, message: '解析引擎异常', data: null, meta: null },
    })
    render()
    triggerUpload(buildFile())
    await flush()

    expect(document.body.textContent).toContain('解析引擎异常')
    expect(container.textContent).not.toContain('下载预审回填表')
  })

  it('reports thrown preview errors through message', async () => {
    actions.previewPlanReview.mockRejectedValue(new Error('网络中断'))
    render()
    triggerUpload(buildFile())
    await flush()

    expect(document.body.textContent).toContain('申购单预审失败，请稍后重试')
    expect(container.textContent).not.toContain('下载预审回填表')
  })

  it('rejects unsupported file extensions before previewing', async () => {
    render()
    triggerUpload(buildFile('申请书.pdf'))
    await flush()

    expect(document.body.textContent).toContain('仅支持 .xls / .xlsx 表格')
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('rejects oversized files before previewing', async () => {
    render()
    const oversized = new File([new Uint8Array(21 * 1024 * 1024)], '申购单.xlsx')
    triggerUpload(oversized)
    await flush()

    expect(document.body.textContent).toContain('表格不能超过')
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('requires a sheet link before link preview', async () => {
    render()
    clickButton('预审该表')
    await flush()

    expect(document.body.textContent).toContain('请先粘贴飞书电子表格链接')
    expect(actions.previewPlanReview).not.toHaveBeenCalled()
  })

  it('reports download throwing through message', async () => {
    actions.previewPlanReview.mockResolvedValue(previewOk)
    actions.downloadPlanReview.mockRejectedValue(new Error('网络中断'))
    render()
    triggerUpload(buildFile())
    await flush()
    clickButton('下载预审回填表')
    await flush()

    expect(document.body.textContent).toContain('预审回填表下载失败，请稍后重试')
  })
})
