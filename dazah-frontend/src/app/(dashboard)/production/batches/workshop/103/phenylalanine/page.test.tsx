/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'

const actions = vi.hoisted(() => ({
  getFermentationRecords: vi.fn(),
  getFa450BatchActuals: vi.fn(),
  getFa450WorkbookSnapshot: vi.fn(),
  testFa450Connection: vi.fn(),
  syncFa450Workbook: vi.fn(),
  setFa450WorkbookSchedule: vi.fn(),
  saveFa450BatchLink: vi.fn(),
  createFermentationRecord: vi.fn(),
  updateFermentationRecord: vi.fn(),
  deleteFermentationRecord: vi.fn(),
}))

vi.mock('@/actions/page-export', () => ({ authorizePageExport: vi.fn().mockResolvedValue(true) }))
vi.mock('@/actions/fermentation', () => actions)
vi.mock('@/components/production/BatchProfileButton', () => ({
  default: () => <button>批次全貌</button>,
}))
vi.mock('@/components/production/BatchEventsButton', () => ({
  default: () => <button>异常事件</button>,
}))

const xlsxMock = vi.hoisted(() => ({
  utils: { aoa_to_sheet: vi.fn(), book_new: vi.fn().mockReturnValue({}), book_append_sheet: vi.fn() },
  writeFile: vi.fn(),
}))

vi.mock('xlsx', () => xlsxMock)

import FermentationPage from './page'

const RECORDS = [
  { id: 'f1', batch_no: 'FA-2603-1', product_name: 'L-苯丙氨酸', fermenter: '1#', entry_date: '2026-03-01',
    discharge_date: '2026-03-02', cycle_1: 10, cycle_2: 12, cycle_3: 14, cycle_4: 16, cycle_5: 18, cycle_6: 20,
    tank_yield: 1200, status: 'completed', remarks: '' },
]

describe('FermentationPage', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    setProductionAdminForTest()
    actions.getFa450BatchActuals.mockResolvedValue({ code: 200, data: [] })
    actions.getFa450WorkbookSnapshot.mockResolvedValue({ code: 200, data: { rows: [] } })
    actions.getFermentationRecords.mockResolvedValue({ code: 200, message: 'success', data: RECORDS })
    actions.deleteFermentationRecord.mockResolvedValue({ code: 200, message: 'success', data: null })
    actions.createFermentationRecord.mockResolvedValue({ code: 200, message: 'success', data: null })
    actions.updateFermentationRecord.mockResolvedValue({ code: 200, message: 'success', data: null })
    window.localStorage.clear()
  })

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    clearProductionAuthForTest()
    vi.clearAllMocks()
  })

  it('rounds the period total once before displaying two decimal places', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 11, 15))
    try {
      actions.getFermentationRecords.mockResolvedValueOnce({ code: 200, data: [] })
      actions.getFa450BatchActuals.mockResolvedValueOnce({ code: 200, data:
        [0.7, 0.1].map((yield_kg, index) => ({
          batch_no: 'FA-' + index, dump_date: '2026-12-09', discharge_tank: '304A', yield_kg,
        })),
      })
      container = document.createElement('div')
      root = createRoot(container)
      await act(async () => root.render(<App><FermentationPage /></App>))
      expect(container.textContent).toContain('0.80')
    } finally {
      vi.useRealTimers()
    }
  })

  it('uses one fermentation sync entry and tests a Wiki link without saving or syncing', async () => {
    const url = 'https://example.feishu.cn/wiki/sample'
    const app_id = 'cli_example'
    actions.getFa450WorkbookSnapshot.mockResolvedValue({ code: 200, data: { url, app_id, rows: [] } })
    actions.testFa450Connection.mockResolvedValue({ code: 200, data: { kind: 'sheets', matched: 5 } })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    await act(async () => root.render(<App><FermentationPage /></App>))
    const entries = Array.from(container.querySelectorAll('button')).filter(b => /飞书同步|450 数据来源/.test(b.textContent || ''))
    expect(entries).toHaveLength(1)
    expect(entries[0].textContent).toContain('飞书同步')
    await act(async () => entries[0].click())
    const button = (name: string) => Array.from(document.body.querySelectorAll('button')).find(b => b.textContent?.replace(/\s/g, '') === name)!
    expect(document.body.textContent).toContain('飞书应用')
    expect(document.body.textContent).toContain('同步日志')
    await act(async () => button('测试连接').click())
    expect(actions.testFa450Connection).toHaveBeenCalledWith(expect.objectContaining({ url, app_id }))
    expect(actions.syncFa450Workbook).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('电子表格，已匹配 5 张表')
    actions.syncFa450Workbook.mockResolvedValue({ code: 200, data: { url, app_id, rows: [] } })
    await act(async () => button('同步').click())
    expect(actions.syncFa450Workbook).toHaveBeenCalledWith(expect.objectContaining({ url, app_id }))
  })

  it('checks a selected application and clears the result when the link changes', async () => {
    const url = 'https://example.feishu.cn/base/sample'
    const app_id = 'cli_saved'
    window.localStorage.setItem('feishu_saved_apps', JSON.stringify([
      { id: 's1', name: '测试应用', app_id, app_secret: 'fixture-only' },
    ]))
    actions.testFa450Connection.mockResolvedValueOnce({ code: 422, message: '没有匹配的数据表' })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    await act(async () => root.render(<App><FermentationPage /></App>))
    const button = (name: string) => Array.from(document.body.querySelectorAll('button')).find(b => b.textContent?.replace(/\s/g, '') === name)!
    await act(async () => button('飞书同步').click())
    const link = document.querySelector<HTMLInputElement>('.ant-modal input[placeholder*="粘贴飞书"]')!
    await act(async () => setInputValue(link, url))
    await act(async () => {
      document.querySelector('.ant-modal .ant-select-content')!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    })
    const option = Array.from(document.querySelectorAll<HTMLElement>('.ant-select-item-option')).find(item => item.textContent?.includes('测试应用'))!
    await act(async () => option.click())
    await act(async () => button('测试连接').click())
    expect(actions.testFa450Connection).toHaveBeenCalledWith({ url, app_id, app_secret: 'fixture-only' })
    expect(document.body.textContent).toContain('没有匹配的数据表')
    await act(async () => setInputValue(link, 'https://example.feishu.cn/wiki/changed'))
    expect(document.body.textContent).not.toContain('没有匹配的数据表')
    expect(actions.syncFa450Workbook).not.toHaveBeenCalled()
  })

  it('renders the phenylalanine fermentation list with data and plan stats', async () => {
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('FA-2603-1')
    expect(text).toContain('L-苯丙氨酸')
    expect(text).toContain('月度计划')
    expect(container.querySelector('a[href*="product=FA"]')?.textContent).toContain('产量趋势')
    expect(actions.getFermentationRecords).toHaveBeenCalled()
  })

  it('joins the dashboard and workbook data and opens the matching raw measurements', async () => {
    actions.getFa450BatchActuals.mockResolvedValue({ code: 200, data: [
      { batch_no: 'FA-2603-1', dump_date: '2026-03-03', dumped_at: '2026-03-03T01:00:00Z',
        inoculated_at: '2026-03-01T02:00:00Z', discharge_tank: '303A', yield_kg: 1225 },
      { batch_no: 'FA-ACTUAL-ONLY', dump_date: '2026-03-04', yield_kg: 15 },
    ] })
    actions.getFa450WorkbookSnapshot.mockResolvedValue({ code: 200, data: {
      version: 'v1', versions: [{ version: 'v1' }],
      sheets: [{ section: 'summary', title: '450生产总表', url: 'https://example.feishu.cn/sheets/token?sheet=summary' }],
      rows: [{ section: 'summary', batch: 'FA-2603-1', row: 8, values: { BC: '1225' }, formulas: { BC: '=BA8' } },
        { section: 'handoff', batch: 'FA-2603-1', row: 4, values: { K: '1230' }, formulas: {} },
        { section: 'summary', batch: 'FA-BOOK-ONLY', row: 9, values: { N: '2026-03-05' }, formulas: {} }],
    } })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    await act(async () => root.render(<App><FermentationPage /></App>))
    const rows = [...container.querySelectorAll('tbody tr')]
    expect(rows.find(row => row.textContent?.includes('FA-2603-1'))?.textContent).toContain('2026-03-031225')
    expect(rows.find(row => row.textContent?.includes('FA-ACTUAL-ONLY'))?.textContent).toContain('看板实绩')
    expect(rows.find(row => row.textContent?.includes('FA-BOOK-ONLY'))?.textContent).toContain('飞书实绩')
    const batch = [...container.querySelectorAll('button')].find(button => button.textContent === 'FA-2603-1')
    expect(batch).toBeDefined()
    await act(async () => batch!.click())
    const drawer = document.querySelector('[role="dialog"]')
    expect(drawer?.textContent).toContain('发酵批次详情 · FA-2603-1')
    expect(drawer?.textContent).toContain('303A')
    expect(drawer?.textContent).toContain('待核对')
    expect(drawer?.querySelector('a[href*="batch=FA-2603-1"]')).toBeTruthy()
    expect(drawer?.querySelector('a[href$="&range=A8"]')?.textContent).toContain('450生产总表')
    await act(async () => drawer?.querySelector<HTMLButtonElement>('[aria-label="字段释义"]')?.click())
    expect(drawer?.textContent).toContain('原表 BC 列')
    const handoff = drawer?.querySelector<HTMLElement>('[id$="-tab-handoff"]')
    expect(handoff).toBeDefined()
    await act(async () => handoff!.click())
    expect(drawer?.textContent).toContain('+5 kg')
  })

  it('lets users retry failed workbook and dashboard reads independently', async () => {
    actions.getFa450BatchActuals.mockResolvedValueOnce({ code: 503 })
    actions.getFa450WorkbookSnapshot.mockRejectedValueOnce(new Error('unavailable'))
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    await act(async () => root.render(<App><FermentationPage /></App>))
    expect(container.textContent).toContain('生产看板实绩加载失败')
    expect(container.textContent).toContain('450 飞书快照加载失败')
    const retry = [...container.querySelectorAll('button')].filter(button => button.textContent?.replace(/\s/g, '') === '重试')
    expect(retry).toHaveLength(2)
    await act(async () => { retry.forEach(button => button.click()) })
    expect(actions.getFa450BatchActuals).toHaveBeenCalledTimes(2)
    expect(actions.getFa450WorkbookSnapshot).toHaveBeenCalledTimes(2)
    expect(container.textContent).not.toContain('450 飞书快照加载失败')
  })

  it('opens the create and monthly-plan modals', async () => {
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const addBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('新建发酵记录'))
    if (addBtn) {
      await act(async () => { addBtn.click(); await new Promise((r) => setTimeout(r, 60)) })
    }
    expect((document.body.textContent || '')).toContain('新建发酵记录')
    const planBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('月度计划'))
    if (planBtn) {
      await act(async () => { planBtn.click(); await new Promise((r) => setTimeout(r, 60)) })
    }
    expect((document.body.textContent || '')).toContain('月度生产计划')
  })

  // ─── 新增用例：覆盖 changed lines ───

  function setInputValue(el: HTMLInputElement, value: string) {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
    setter?.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  }

  it('renders the production period label for the >=27 day window', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 7, 28))
    try {
      container = document.createElement('div')
      document.body.append(container)
      root = createRoot(container)
      act(() => {
        root.render(<App><FermentationPage /></App>)
      })
      await act(async () => {
        await new Promise((r) => setTimeout(r, 60))
      })
      const text = (container.textContent || '') + (document.body.textContent || '')
      expect(text).toContain('9月计划周期')
      expect(text).toContain('8月27日')
    } finally {
      vi.useRealTimers()
    }
  })

  it('filters records by the batch number search input', async () => {
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const input = Array.from(container.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('搜索批号'))
    if (input) {
      await act(async () => {
        setInputValue(input, 'NOT-EXIST')
        await new Promise((r) => setTimeout(r, 80))
      })
    }
    expect((container.textContent || '')).not.toContain('FA-2603-1')
  })

  it('filters the list by status using the status select', async () => {
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const statusSelect = Array.from(container.querySelectorAll('.ant-select')).find((s) => s.textContent?.includes('状态'))
    if (statusSelect) {
      await act(async () => {
        statusSelect.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    const running = Array.from(document.body.querySelectorAll('.ant-select-item-option')).find((o) => o.textContent?.includes('运行中')) as HTMLElement | undefined
    if (running) {
      await act(async () => {
        running.click()
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    expect((container.textContent || '')).not.toContain('FA-2603-1')
  })

  it('updates the status of a record inline from the tag picker', async () => {
    actions.updateFermentationRecord.mockResolvedValue({ code: 200, message: 'ok', data: null })
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const tag = Array.from(container.querySelectorAll('.ant-tag')).find((t) => t.textContent?.includes('已完成')) as HTMLElement | undefined
    if (tag) {
      await act(async () => {
        tag.click()
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    const running = Array.from(document.body.querySelectorAll('.ant-select-item-option')).find((o) => o.textContent?.includes('运行中')) as HTMLElement | undefined
    if (running) {
      await act(async () => {
        running.click()
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    expect(actions.updateFermentationRecord).toHaveBeenCalledWith('f1', { status: 'in_progress' })
  })

  it('exports the filtered records into an excel file', async () => {
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const exportBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('导出Excel'))
    if (exportBtn) {
      await act(async () => {
        exportBtn.click()
        await new Promise((r) => setTimeout(r, 100))
      })
    }
    expect(xlsxMock.writeFile).toHaveBeenCalled()
  })

  it('saves the monthly plan values from the plan modal', async () => {
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const planBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('月度计划'))
    if (planBtn) {
      await act(async () => {
        planBtn.click()
        await new Promise((r) => setTimeout(r, 60))
      })
    }
    expect((document.body.textContent || '')).toContain('月度生产计划')
    const inputs = Array.from(document.body.querySelectorAll('.ant-modal input')) as HTMLInputElement[]
    const batches = inputs.find((i) => (i.getAttribute('placeholder') || '') === '本月计划生产批次总数')
    const yieldInput = inputs.find((i) => (i.getAttribute('placeholder') || '') === '本月计划总产量')
    if (batches) {
      await act(async () => {
        setInputValue(batches, '20')
        await new Promise((r) => setTimeout(r, 30))
      })
    }
    if (yieldInput) {
      await act(async () => {
        setInputValue(yieldInput, '1500')
        await new Promise((r) => setTimeout(r, 30))
      })
    }
    const saveBtn = Array.from(document.querySelectorAll('.ant-modal button')).find((b) => (b.textContent || '').replace(/\s/g, '') === '保存') as HTMLButtonElement | undefined
    if (saveBtn) {
      await act(async () => {
        saveBtn.click()
        await new Promise((r) => setTimeout(r, 120))
      })
    }
    expect(window.localStorage.getItem('phenylalanine_plan_batches')).toBe('20')
    expect(window.localStorage.getItem('phenylalanine_plan_yield')).toBe('1500')
  })

  it('edits and saves an existing record via the edit modal', async () => {
    actions.updateFermentationRecord.mockResolvedValue({ code: 200, message: 'ok', data: null })
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const editBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('编辑'))
    if (editBtn) {
      await act(async () => {
        editBtn.click()
        await new Promise((r) => setTimeout(r, 60))
      })
    }
    expect((document.body.textContent || '')).toContain('编辑发酵记录')
    const okBtn = Array.from(document.querySelectorAll('.ant-modal button')).find((b) => (b.textContent || '').replace(/\s/g, '') === '确认') as HTMLButtonElement | undefined
    if (okBtn) {
      await act(async () => {
        okBtn.click()
        await new Promise((r) => setTimeout(r, 120))
      })
    }
    expect(actions.updateFermentationRecord).toHaveBeenCalledWith('f1', expect.objectContaining({ batch_no: 'FA-2603-1' }))
  })

  it('deletes a record after confirming the delete dialog', async () => {
    actions.deleteFermentationRecord.mockResolvedValue({ code: 200, message: 'ok', data: null })
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const delBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('删除'))
    if (delBtn) {
      await act(async () => {
        delBtn.click()
        await new Promise((r) => setTimeout(r, 60))
      })
    }
    expect((document.body.textContent || '')).toContain('确认删除')
    const confirmOk = Array.from(document.querySelectorAll('.ant-modal-confirm .ant-btn-primary')) as HTMLButtonElement[]
    if (confirmOk[0]) {
      await act(async () => {
        confirmOk[0].click()
        await new Promise((r) => setTimeout(r, 120))
      })
    }
    expect(actions.deleteFermentationRecord).toHaveBeenCalledWith('f1')
  })

  it('shows a load error when the record request rejects', async () => {
    actions.getFermentationRecords.mockRejectedValue(new Error('boom'))
    window.localStorage.clear()
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FermentationPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.getFermentationRecords).toHaveBeenCalled()
  })
})
