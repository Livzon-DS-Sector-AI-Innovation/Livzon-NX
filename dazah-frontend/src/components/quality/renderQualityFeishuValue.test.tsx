/* @vitest-environment happy-dom */
import { act, createElement, Fragment } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { renderQualityFeishuValue } from './renderQualityFeishuValue'

type MsgApi = Parameters<typeof renderQualityFeishuValue>[3]

function makeMessage(): MsgApi {
  return {
    error: vi.fn(),
    success: vi.fn(),
    info: vi.fn(),
    warning: vi.fn(),
    loading: vi.fn(),
    open: vi.fn(),
    destroy: vi.fn(),
  } as unknown as MsgApi
}

let container: HTMLDivElement
let root: Root

beforeEach(() => {
  // happy-dom 的 IntersectionObserver 不触发回调；默认 stub 为「立即可见」，
  // 模拟真实浏览器中表格单元格处于视口附近的行为。懒加载专项测试自行覆盖。
  class ImmediateObserver {
    private callback: IntersectionObserverCallback
    constructor(callback: IntersectionObserverCallback) {
      this.callback = callback
    }
    observe(target: Element) {
      this.callback(
        [{ isIntersecting: true } as IntersectionObserverEntry],
        this as unknown as IntersectionObserver,
      )
    }
    disconnect() {}
    unobserve() {}
    takeRecords() {
      return []
    }
    root: Element | null = null
    rootMargin = ''
    thresholds: number[] = []
  }
  vi.stubGlobal('IntersectionObserver', ImmediateObserver)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function renderValue(node: unknown) {
  act(() => root.render(createElement(Fragment, null, node as never)))
}

describe('renderQualityFeishuValue', () => {
  it('renders empty markers as dash', () => {
    renderValue(renderQualityFeishuValue([], {}, 'entity', makeMessage()))
    expect(container.textContent).toBe('-')
    renderValue(renderQualityFeishuValue(null, {}, 'entity', makeMessage()))
    expect(container.textContent).toBe('-')
    renderValue(renderQualityFeishuValue('', {}, 'entity', makeMessage()))
    expect(container.textContent).toBe('-')
  })

  it('renders attachment list as clickable buttons downloading via proxy', async () => {
    const blob = new Blob(['x'], { type: 'image/png' })
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, blob: async () => blob })
    vi.stubGlobal('fetch', fetchMock)
    const createObjectURL = vi.fn(() => 'blob:proxy')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true })
    const openMock = vi.fn()
    vi.stubGlobal('open', openMock)

    const msg = makeMessage()
    renderValue(
      renderQualityFeishuValue(
        [{ name: '检验报告.pdf', file_token: 'ft-1', url: 'blob:direct' }],
        { record_id: 'rec-1' },
        'finish_inspect',
        msg as never,
      ),
    )
    const button = container.querySelector('button')
    expect(button?.textContent).toBe('检验报告.pdf')
    await act(async () => {
      button?.click()
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/inspection/feishu/finish_inspect/records/rec-1/attachments/ft-1/content',
    )
    expect(openMock).toHaveBeenCalledWith('blob:proxy', '_blank')
  })

  it('invokes onAttachmentPreview instead of downloading when provided', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const openMock = vi.fn()
    vi.stubGlobal('open', openMock)
    const onPreview = vi.fn()
    const msg = makeMessage()
    const record = { record_id: 'rec-1' }
    renderValue(
      renderQualityFeishuValue(
        [{ name: '调查报告.docx', file_token: 'ft-9', url: 'blob:direct' }],
        record,
        undefined,
        msg as never,
        { onAttachmentPreview: onPreview },
      ),
    )
    const button = container.querySelector('button')
    expect(button?.textContent).toBe('调查报告.docx')
    await act(async () => {
      button?.click()
    })
    expect(onPreview).toHaveBeenCalledWith({
      record,
      attachment: { name: '调查报告.docx', file_token: 'ft-9', url: 'blob:direct' },
      entityCode: undefined,
    })
    expect(fetchMock).not.toHaveBeenCalled()
    expect(openMock).not.toHaveBeenCalled()
  })

  it('attachment download failure surfaces backend message via toast', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 403,
        json: async () => ({ message: '附件未授权给当前应用' }),
      }),
    )
    const msg = makeMessage()
    renderValue(
      renderQualityFeishuValue(
        [{ name: 'a.pdf', file_token: 'ft-2', url: 'blob:x' }],
        { record_id: 'r2' },
        'ent',
        msg as never,
      ),
    )
    await act(async () => {
      container.querySelector('button')?.click()
    })
    expect(msg.error).toHaveBeenCalledWith('附件未授权给当前应用')
  })

  it('attachment without token falls back to direct url open', async () => {
    const openMock = vi.fn()
    vi.stubGlobal('open', openMock)
    renderValue(
      renderQualityFeishuValue(
        [{ name: 'link.pdf', url: 'https://files.example/a.pdf' }],
        {},
        undefined,
        makeMessage() as never,
      ),
    )
    await act(async () => {
      container.querySelector('button')?.click()
    })
    expect(openMock).toHaveBeenCalledWith(
      'https://files.example/a.pdf',
      '_blank',
      'noopener,noreferrer',
    )
  })

  it('renders person arrays with avatar initials and names', () => {
    renderValue(
      renderQualityFeishuValue(
        [
          { name: '张三', avatar_url: '' },
          { name: '李四' },
        ],
        {},
        'ent',
        makeMessage() as never,
      ),
    )
    expect(container.textContent).toContain('张三')
    expect(container.textContent).toContain('李四')
  })

  it('joins plain scalar arrays with 、', () => {
    renderValue(renderQualityFeishuValue(['A', 'B', 'C'], {}, 'ent', makeMessage() as never))
    expect(container.textContent).toBe('A、B、C')
  })

  it('renders object person by name and link objects as anchors', () => {
    renderValue(renderQualityFeishuValue({ name: '王五' }, {}, 'ent', makeMessage() as never))
    expect(container.textContent).toContain('王五')

    renderValue(
      renderQualityFeishuValue(
        { link: 'https://a.test', text: '公告' },
        {},
        'ent',
        makeMessage() as never,
      ),
    )
    const anchor = container.querySelector('a')
    expect(anchor?.getAttribute('href')).toBe('https://a.test')
    expect(anchor?.textContent).toBe('公告')
  })

  it('stringifies remaining scalar values', () => {
    renderValue(renderQualityFeishuValue(42, {}, 'ent', makeMessage() as never))
    expect(container.textContent).toBe('42')
  })

  it('colorizes 结果判断 conclusion values (合格/不合格) via fieldName', () => {
    const renderFor = (value: unknown) => {
      const msg = makeMessage()
      return renderQualityFeishuValue(value, {}, 'ent', msg as never, { fieldName: '结果判断' })
    }

    renderValue(renderFor('合格'))
    const passTag = container.querySelector('.ant-tag')
    expect(passTag?.textContent).toBe('合格')
    expect(passTag?.className).toContain('ant-tag-success')

    renderValue(renderFor('不合格'))
    const failTag = container.querySelector('.ant-tag')
    expect(failTag?.textContent).toBe('不合格')
    expect(failTag?.className).toContain('ant-tag-error')
  })

  it('leaves non-conclusion 结果判断 values as plain text', () => {
    renderValue(
      renderQualityFeishuValue('异常待复核', {}, 'ent', makeMessage() as never, {
        fieldName: '结果判断',
      }),
    )
    expect(container.textContent).toBe('异常待复核')
    expect(container.querySelector('.ant-tag')).toBeNull()
  })

  it('does not colorize the same scalar value when fieldName differs', () => {
    renderValue(
      renderQualityFeishuValue('合格', {}, 'ent', makeMessage() as never, { fieldName: '批号' }),
    )
    expect(container.textContent).toBe('合格')
    expect(container.querySelector('.ant-tag')).toBeNull()
  })

  it('renders image attachments inline via thumbnail proxy (no download button)', async () => {
    const blob = new Blob(['x'], { type: 'image/jpeg' })
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, blob: async () => blob })
    vi.stubGlobal('fetch', fetchMock)
    const createObjectURL = vi.fn(() => 'blob:proxy')
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })
    const openMock = vi.fn()
    vi.stubGlobal('open', openMock)

    const msg = makeMessage()
    renderValue(
      renderQualityFeishuValue(
        [{ name: '封面.jpeg', file_token: 'ft-qc-1' }],
        { record_id: 'rec-qc-1' },
        undefined,
        msg as never,
        {
          attachmentUrlBuilder: (entityCode, recordId, fileToken) =>
            `/api/v1/quality/validation-qc/records/${recordId}/attachments/${fileToken}/content?year=2026&entity=${entityCode ?? ''}`,
        },
      ),
    )
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    // 列表走缩略图端点（content 后缀替换为 thumbnail，保留 query）
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/validation-qc/records/rec-qc-1/attachments/ft-qc-1/thumbnail?year=2026&entity=',
    )
    expect(createObjectURL).toHaveBeenCalled()
    // 图片内联展示，没有下载按钮、不触发 window.open
    expect(container.querySelector('button')).toBeNull()
    expect(openMock).not.toHaveBeenCalled()
  })

  it('formats DateTime ms values and Checkbox booleans by uiType', () => {
    renderValue(
      renderQualityFeishuValue(
        new Date(2026, 2, 26, 0, 0, 0).getTime(),
        {},
        undefined,
        makeMessage() as never,
        { uiType: 'DateTime' },
      ),
    )
    expect(container.textContent).toBe('2026-03-26')

    renderValue(
      renderQualityFeishuValue('True', {}, undefined, makeMessage() as never, { uiType: 'Checkbox' }),
    )
    expect(container.textContent).toBe('是')

    renderValue(
      renderQualityFeishuValue('False', {}, undefined, makeMessage() as never, { uiType: 'Checkbox' }),
    )
    expect(container.textContent).toBe('否')
  })

  it('formats string ms timestamps to date for DateTime fields', () => {
    // 飞书 DateTime 可能返回字符串毫秒时间戳，须转成日期而非显示原始时间戳。
    // 使用 UTC 正午的时间戳，避免格式化结果随测试环境时区漂移（本地东八区 vs CI UTC）。
    renderValue(
      renderQualityFeishuValue('1769774400000', {}, undefined, makeMessage() as never, {
        uiType: 'DateTime',
      }),
    )
    expect(container.textContent).toBe('2026-01-30')
  })

  it('converts formula-date Excel serials to dates via resultUiType', () => {
    // 飞书公式日期列回读 Excel 序列号（1899-12-30 起天数）：46406 = 2027-01-19
    renderValue(
      renderQualityFeishuValue('46406', {}, undefined, makeMessage() as never, {
        uiType: 'Formula',
        resultUiType: 'DateTime',
      }),
    )
    expect(container.textContent).toBe('2027-01-19')

    // 序列号也可能是数字
    renderValue(
      renderQualityFeishuValue(46465, {}, undefined, makeMessage() as never, {
        uiType: 'Formula',
        resultUiType: 'DateTime',
      }),
    )
    expect(container.textContent).toBe('2027-03-19')

    // 公式引用日期字段时可能直接给毫秒时间戳
    renderValue(
      renderQualityFeishuValue('1769774400000', {}, undefined, makeMessage() as never, {
        uiType: 'Formula',
        resultUiType: 'DateTime',
      }),
    )
    expect(container.textContent).toBe('2026-01-30')

    // 未提供 resultUiType 时保持原样（非日期公式）
    renderValue(
      renderQualityFeishuValue('46406', {}, undefined, makeMessage() as never, {
        uiType: 'Formula',
      }),
    )
    expect(container.textContent).toBe('46406')

    // 部分飞书 Base 的公式列元数据不带结果类型：列名带日期语义时按列名兜底
    // （真实案例：外部校准检定表「下次检定日期」= EDATE(检定日期, 12)-1）
    renderValue(
      renderQualityFeishuValue('46406', {}, undefined, makeMessage() as never, {
        uiType: 'Formula',
        fieldName: '下次检定日期',
      }),
    )
    expect(container.textContent).toBe('2027-01-19')

    // 同列名兜底也兼容毫秒时间戳字符串
    renderValue(
      renderQualityFeishuValue('1769774400000', {}, undefined, makeMessage() as never, {
        uiType: 'Lookup',
        fieldName: '下次检定日期',
      }),
    )
    expect(container.textContent).toBe('2026-01-30')

    // 纯数字公式列（如「剩余天数」）列名无日期语义，不受兜底影响
    renderValue(
      renderQualityFeishuValue('46406', {}, undefined, makeMessage() as never, {
        uiType: 'Formula',
        fieldName: '剩余天数',
      }),
    )
    expect(container.textContent).toBe('46406')
  })

  it('renders image attachment with direct url when no file_token', async () => {
    const openMock = vi.fn()
    vi.stubGlobal('open', openMock)
    renderValue(
      renderQualityFeishuValue(
        [{ name: 'cover.png', url: 'https://files.example/cover.png' }],
        { record_id: 'rec-1' },
        undefined,
        makeMessage() as never,
      ),
    )
    // 无 file_token 但有 url 时直接内联展示图片，不触发 window.open
    const img = container.querySelector('img')
    expect(img?.getAttribute('src')).toBe('https://files.example/cover.png')
    expect(openMock).not.toHaveBeenCalled()
  })

  it('falls back to download button when image blob fetch fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({ message: '无权限' }) }),
    )
    const msg = makeMessage()
    renderValue(
      renderQualityFeishuValue(
        [{ name: 'fail.jpeg', file_token: 'ft-9' }],
        { record_id: 'rec-9' },
        'ent',
        msg as never,
        {
          attachmentUrlBuilder: (e, r, f) => `/api/v1/quality/validation-qc/records/${r}/attachments/${f}/content`,
        },
      ),
    )
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    // 失败后回退为可点击下载按钮
    const button = Array.from(container.querySelectorAll('button')).find(
      (b) => (b.textContent || '').includes('fail.jpeg'),
    )
    expect(button).toBeTruthy()
  })

  it('defers thumbnail fetch until element is visible (IntersectionObserver)', async () => {
    const observers: FakeObserver[] = []
    class FakeObserver {
      private callback: IntersectionObserverCallback
      constructor(callback: IntersectionObserverCallback) {
        this.callback = callback
        observers.push(this)
      }
      observe() {
        /* 不自动触发，等待 fire() */
      }
      fire() {
        this.callback(
          [{ isIntersecting: true } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        )
      }
      disconnect() {}
      unobserve() {}
      takeRecords() {
        return []
      }
      root: Element | null = null
      rootMargin = ''
      thresholds: number[] = []
    }
    vi.stubGlobal('IntersectionObserver', FakeObserver)

    const fetchMock = vi.fn().mockResolvedValue({ ok: true, blob: async () => new Blob(['x']) })
    vi.stubGlobal('fetch', fetchMock)
    const createObjectURL = vi.fn(() => 'blob:proxy')
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })

    // 初始不可见：不发起 fetch，展示占位符
    renderValue(
      renderQualityFeishuValue(
        [{ name: 'visible.png', file_token: 'ft-io' }],
        { record_id: 'rec-io' },
        'ent',
        makeMessage() as never,
      ),
    )
    expect(fetchMock).not.toHaveBeenCalled()
    expect(container.textContent).toContain('图片加载中')

    // 进入视口：触发 fetch，渲染图片
    await act(async () => {
      for (const obs of observers) obs.fire()
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/inspection/feishu/ent/records/rec-io/attachments/ft-io/thumbnail',
    )
  })

  it('renders placeholder while image is loading', async () => {
    let resolveFetch!: (value: { ok: boolean; blob: () => Promise<Blob> }) => void
    const fetchMock = vi.fn(
      () =>
        new Promise<{ ok: boolean; blob: () => Promise<Blob> }>((resolve) => {
          resolveFetch = resolve
        }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const createObjectURL = vi.fn(() => 'blob:proxy')
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })

    renderValue(
      renderQualityFeishuValue(
        [{ name: 'slow.jpeg', file_token: 'ft-slow' }],
        { record_id: 'rec-slow' },
        'ent',
        makeMessage() as never,
      ),
    )
    expect(container.textContent).toContain('图片加载中')
    await act(async () => {
      resolveFetch({ ok: true, blob: async () => new Blob(['x']) })
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    expect(container.textContent).not.toContain('图片加载中')
    expect(createObjectURL).toHaveBeenCalled()
  })
})
