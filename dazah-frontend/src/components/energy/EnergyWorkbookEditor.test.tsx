/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import type { WorkbookReport } from '@/lib/api/energy-ledger'

const save = vi.hoisted(() => vi.fn())
vi.mock('@/actions/energy-ledger', () => ({ saveEnergyWorkbook: save }))

import { EnergyWorkbookEditor } from './EnergyWorkbookEditor'
import { fillWorkbookFormula, workbookInput } from './workbook-view'

const report: WorkbookReport = {
  dataset: '蒸汽月报', year: 2026, month: 7, edit_version: 2, numbers_only: false,
  columns: [
    { key: '2', label: '产量', unit: '吨', value_kind: 'usage', quantity_kind: '' },
    { key: '3', label: '核算', unit: '吨', value_kind: 'usage', quantity_kind: '' },
  ],
  rows: ['2026-07-01', '2026-07-02'].map(date => ({ date, cells: {} })),
  expected_count: 4, available_count: 0,
}

afterEach(() => { save.mockReset(); document.body.innerHTML = '' })

it('uses relative rows for fill-down and preserves fixed references and escaped text', () => {
  expect(fillWorkbookFormula("=SUM('本月 表'!$B2:B3)+$B$2+(1E2)", 3)).toBe("=SUM('本月 表'!$B5:B6)+$B$2+(1E2)")
  expect(fillWorkbookFormula('=IF(B2="引用 B2 和 ""C3""",C2,$D$2)', 1)).toBe('=IF(B3="引用 B2 和 ""C3""",C3,$D$2)')
  expect(workbookInput("'=B2")).toEqual({ kind: 'text', content: '=B2' })
  expect(workbookInput('0')).toEqual({ kind: 'number', content: '0' })
})

it('fills down the imported formula instead of repeating its cached result', async () => {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  const workbook: WorkbookReport = { ...report, rows: [
    { date: '2026-07-01', cells: { '3': { status: 'complete', value: '40', provenance: { source_kind: 'formula', formula: '=B2*2' } } } },
    report.rows[1],
  ] }
  try {
    await act(async () => root.render(<App><EnergyWorkbookEditor report={workbook} onSaved={vi.fn()} onClose={vi.fn()} /></App>))
    const cell = host.querySelector('[data-grid-row="0"][data-grid-column="2"]')
    await act(async () => cell?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
    await act(async () => cell?.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: 'ArrowDown', shiftKey: true })))
    const fill = [...host.querySelectorAll('button')].find(button => button.textContent === '向下填充')
    expect(fill?.disabled).toBe(false)
    await act(async () => fill?.click())
    expect(host.querySelector<HTMLInputElement>('[aria-label="单元格公式栏"]')?.value).toBe('=B3*2')
  } finally { await act(async () => root.unmount()) }
})

it.each([false, true])('stages pasted numbers and formulas, saves the monthly version, and retains edits after a conflict (dark=%s)', async dark => {
  save.mockResolvedValueOnce({ ok: false, message: '报表已被修改' }).mockResolvedValue({ ok: true, data: { ...report, edit_version: 3 } })
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  const onSaved = vi.fn()
  const button = (name: string) => Array.from(document.querySelectorAll('button')).find(item => item.textContent?.replace(/\s/g, '') === name)
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App>
      <EnergyWorkbookEditor report={report} onSaved={onSaved} onClose={vi.fn()} />
    </App></ConfigProvider>))
    const start = host.querySelector('[data-grid-row="0"][data-grid-column="1"]')
    await act(async () => start?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0 })))
    await act(async () => {
      const clipboard = new DataTransfer()
      clipboard.setData('text/plain', '0\t=B2*2\n5\t=B3*2')
      start?.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, clipboardData: clipboard }))
    })
    expect(host.querySelector<HTMLInputElement>('[aria-label="单元格公式栏"]')?.value).toBe('0')
    await act(async () => button('保存报表')?.click())
    await act(async () => button('保存')?.click())
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ dataset: '蒸汽月报', year: 2026, month: 7, version: 2, cells: [
      { day: 1, column: 2, input: { kind: 'number', content: '0' } }, { day: 1, column: 3, input: { kind: 'formula', content: '=B2*2' } },
      { day: 2, column: 2, input: { kind: 'number', content: '5' } }, { day: 2, column: 3, input: { kind: 'formula', content: '=B3*2' } },
    ] }))
    expect(host.querySelector('[aria-live="assertive"]')?.textContent).toBe('报表已被修改')
    expect(onSaved).not.toHaveBeenCalled()
    expect(host.querySelector<HTMLInputElement>('[aria-label="单元格公式栏"]')?.value).toBe('0')
    await act(async () => button('保存报表')?.click())
    await act(async () => button('保存')?.click())
    expect(onSaved).toHaveBeenCalledWith({ ...report, edit_version: 3 })
  } finally { await act(async () => root.unmount()) }
})

it('requires a reason before overwriting a saved value and submits it with the edit', async () => {
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  const button = (name: string) => Array.from(document.querySelectorAll('button')).find(item => item.textContent?.replace(/\s/g, '') === name)
  save.mockResolvedValue({ ok: true, data: report })
  try {
    const stored: WorkbookReport = { ...report, rows: [{ date: '2026-07-01', cells: { '2': { value: '0', status: 'complete' } } }] }
    await act(async () => root.render(<App><EnergyWorkbookEditor report={stored} onSaved={vi.fn()} onClose={vi.fn()} /></App>))
    const target = host.querySelector('[data-grid-row="0"][data-grid-column="1"]')
    await act(async () => target?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0 })))
    await act(async () => {
      const clipboard = new DataTransfer()
      clipboard.setData('text/plain', '42')
      target?.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, clipboardData: clipboard }))
    })
    await act(async () => button('保存报表')?.click())
    expect(host.textContent).toContain('必须填写更正原因')
    expect(save).not.toHaveBeenCalled()
    const reason = host.querySelector<HTMLInputElement>('[aria-label="更正原因"]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(reason, '核对车间读数')
      reason.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => button('保存报表')?.click())
    await act(async () => button('保存')?.click())
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ reason: '核对车间读数' }))
  } finally { await act(async () => root.unmount()) }
})
