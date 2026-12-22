/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/actions/energy-ledger', () => ({ previewLedgerImport: vi.fn(), confirmLedgerImport: vi.fn() }))

import { previewLedgerImport, confirmLedgerImport } from '@/actions/energy-ledger'
import type { ImportPreview } from '@/lib/api/energy-ledger'
import { EnergyImportClient } from './EnergyImportClient'

let root: Root | undefined
afterEach(async () => { await act(async () => root?.unmount()); root = undefined; document.body.innerHTML = ''; vi.clearAllMocks() })

function input(label: string): HTMLInputElement {
  const element = document.querySelector<HTMLInputElement>(label === '选择能源 Excel' ? '.ant-upload input[type="file"]' : `input[aria-label="${label}"]`)
  if (!element) throw new Error(`Missing input: ${label}`)
  return element
}
async function chooseFile(name: string) {
  const picker = input('选择能源 Excel')
  Object.defineProperty(picker, 'files', { configurable: true, value: [new File(['data'], name)] })
  await act(async () => picker.dispatchEvent(new Event('change', { bubbles: true })))
}
const changed = vi.fn(async () => undefined)
async function render(dark: boolean) {
  const node = document.createElement('div'); document.body.append(node)
  root = createRoot(node)
  await act(async () => root?.render(<ConfigProvider locale={zhCN} theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyImportClient initialYear={2026} onChanged={changed} /></App></ConfigProvider>))
  await chooseFile('energy.xlsx')
}

describe('energy import preview flow', () => {
  it.each([false, true])('shows the report month and original source warnings (dark=%s)', async dark => {
    vi.mocked(previewLedgerImport).mockResolvedValue({ ok: true, data: { id: 'batch', status: 'preview', payload: { periods: ['2026-09'], warnings: ['蒸汽量!AH37 公式没有可读取的数值结果'], sheets: [] } } })
    await render(dark)
    expect(document.body.textContent).toContain('报表月份 2026-09')
    const disclosure = [...document.querySelectorAll<HTMLElement>('[aria-expanded="false"]')]
      .find(node => node.textContent?.trim() === '部分单元格没有可导入的数值')
    expect(disclosure).toBeDefined()
    await act(async () => disclosure?.click())
    expect(disclosure?.getAttribute('aria-expanded')).toBe('true')
    expect(document.body.textContent).toContain('蒸汽量!AH37')
    expect(document.querySelector('[data-platform-notice]')).toBeNull()
  })
  it.each([false, true])('only submits file and year and clears a stale preview after file selection (dark=%s)', async dark => {
    vi.mocked(previewLedgerImport).mockResolvedValue({ ok: true, data: previewData })
    await render(dark)
    expect(document.querySelector('[data-platform-notice]')).toBeNull()
    expect(document.querySelector('[aria-label="有效开始日期"], [aria-label="有效结束日期"]')).toBeNull()
    const data = vi.mocked(previewLedgerImport).mock.calls[0]?.[0]
    expect([...data!.keys()].sort()).toEqual(['file', 'year'])
    expect(data!.get('year')).toBe('2026')
    expect(document.body.textContent).toContain('待确认 · 3 个数值')
    expect(previewLedgerImport).toHaveBeenCalledOnce()
    expect(document.body.textContent).not.toContain('预览文件')
    expect(confirmLedgerImport).not.toHaveBeenCalled()
    vi.mocked(previewLedgerImport).mockResolvedValueOnce({ ok: true, data: { ...previewData, status: 'imported' } })
    await chooseFile('replacement.xlsx')
    expect(previewLedgerImport).toHaveBeenCalledTimes(2)
    expect(document.body.textContent).toContain('已导入')
    expect(document.body.textContent).not.toContain('待确认 ·')
    expect(document.body.textContent).toContain('replacement.xlsx')
  })
  it('preserves the selected file and shows a failed preview without offering confirmation', async () => {
    vi.mocked(previewLedgerImport).mockResolvedValue({ ok: false, message: '文件不是有效工作簿' })
    await render(false)
    expect(document.body.textContent).toContain('文件不是有效工作簿')
    expect(document.querySelector('button[aria-label="选择能源 Excel"]')?.textContent).toContain('energy.xlsx')
    await chooseFile('energy.xlsx')
    expect(vi.mocked(previewLedgerImport).mock.calls.at(-1)?.[0].get('file')).toHaveProperty('name', 'energy.xlsx')
    expect([...document.querySelectorAll('button')].some(item => item.textContent?.replace(/\s/g, '') === '导入')).toBe(false)
  })
  it('shows a safe error when the import preview action throws', async () => {
    const technicalError = 'TypeError: internal preview failure'
    vi.mocked(previewLedgerImport).mockRejectedValueOnce(new Error(technicalError))
    await render(false)
    expect(document.body.textContent).toContain('无法读取文件')
    expect(document.body.textContent).not.toContain(technicalError)
  })

  it('removes the old confirmation when a new preview of the same file fails', async () => {
    vi.mocked(previewLedgerImport)
      .mockResolvedValueOnce({ ok: true, data: previewData })
      .mockResolvedValueOnce({ ok: false, message: '文件重新预览失败' })
    await render(false)
    expect(document.body.textContent).toContain('待确认')
    await chooseFile('energy.xlsx')
    expect(document.body.textContent).toContain('文件重新预览失败')
    expect(document.body.textContent).not.toContain('待确认')
    expect(confirmLedgerImport).not.toHaveBeenCalled()
  })
})

async function clickImport(label: string, scope: ParentNode = document) {
  const button = [...scope.querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.replace(/\s/g, '') === label)
  expect(button, label).toBeDefined()
  await act(async () => button!.click())
}

const previewData: ImportPreview = { id: 'batch-1', status: 'preview', payload: {
  periods: ['2026-10'], number_count: 3, sheets: [
    { name: '车间明细', headers: ['日期', '用量', '用量'], cells: [
      { column: 2, date: '2026-10-01', value: '0', cell: 'B2' },
      { column: 3, date: '2026-10-01', value: '2.75', cell: 'C2' },
      { column: 3, date: '2026-10-03', value: '6', cell: 'C3' },
    ] },
  ],
} }

it.each([false, true])('previews and confirms Excel numbers without requiring a reason (dark=%s)', async dark => {
  vi.mocked(previewLedgerImport).mockResolvedValue({ ok: true, data: {
    ...previewData,
    payload: { ...previewData.payload, report_period: '2026-10' },
  } })
  vi.mocked(confirmLedgerImport).mockResolvedValue({ ok: true, data: { ...previewData, status: 'imported', payload: { ...previewData.payload, imported_count: 3 } } })
  await render(dark)
  expect(input('导入年份').value).toBe('2026')
  expect(document.body.textContent).toContain('待确认 · 3 个数值')
  expect(document.body.textContent).toContain('2.75')
  expect(document.body.textContent).not.toContain('部分单元格没有可导入的数值')
  expect(document.body.textContent).not.toContain('计量点')
  const submit = [...document.querySelectorAll('button')].find(item => item.textContent?.replace(/\s/g, '') === '导入')
  expect(submit?.disabled).toBe(false)
  expect(document.querySelector('[aria-label="导入原因"]')).toBeNull()
  await clickImport('导入')
  expect(confirmLedgerImport).not.toHaveBeenCalled()
  const dialog = document.querySelector('[role=dialog]')!
  expect(dialog.textContent).toContain('3 个数值')
  expect(dialog.textContent).toContain('仅导入 2026-10，本月原表优先于旧批次的跨月数据')
  await clickImport('确定', dialog)
  expect(confirmLedgerImport).toHaveBeenCalledWith('batch-1')
  expect(changed).toHaveBeenCalledOnce()
  expect(document.body.textContent).toContain('已导入 · 新增 3 项')
})

it('retains the preview and shows inline feedback after a conflict', async () => {
  vi.mocked(previewLedgerImport).mockResolvedValue({ ok: true, data: previewData })
  vi.mocked(confirmLedgerImport).mockResolvedValueOnce({ ok: false, message: '已有不同数值，整批未导入' })
  await render(false)
  await clickImport('导入'); await clickImport('确定', document.querySelector('[role=dialog]')!)
  expect(document.querySelector('[aria-live="assertive"]')?.textContent).toContain('整批未导入')
  expect(document.querySelector('[data-platform-notice]')).toBeNull()
  expect(document.body.textContent).toContain('2.75')
  expect(changed).not.toHaveBeenCalled()
})
