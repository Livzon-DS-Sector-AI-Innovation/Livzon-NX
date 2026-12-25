/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import type { WorkbookReport } from '@/lib/api/energy-ledger'
import { EnergyWorkbookView } from './EnergyWorkbookView'

const chartOptions = vi.hoisted(() => vi.fn())
vi.mock('@/components/shared/ThemedEChart', () => ({
  default: ({ option }: { option: unknown }) => {
    chartOptions(option)
    return <div aria-label="模拟图表" />
  },
}))

const report: WorkbookReport = {
  numbers_only: false,
  year: 2026, month: 7, dataset: '饮用水码', available_count: 209, expected_count: 210,
  columns: Array.from({ length: 10 }, (_, index) => ({ key: String(index), label: `${index + 101}车间`, unit: 'm³', value_kind: 'reading', quantity_kind: 'volume' })),
  rows: Array.from({ length: 21 }, (_, index) => ({
    date: `2026-07-${String(index + 1).padStart(2, '0')}`,
    cells: Object.fromEntries(Array.from({ length: 10 }, (_, column) => {
      const missing = index === 2 && column === 0
      const value = index === 0 && column === 1 ? '0' : String((21 - index) * 1000 + column)
      return [String(column), { value: missing ? null : value, status: missing ? 'missing_reading' : 'complete' }]
    })),
  })),
}
let root: Root | undefined
afterEach(async () => { await act(async () => root?.unmount()); root = undefined; document.body.replaceChildren(); vi.restoreAllMocks(); chartOptions.mockClear() })
async function mount(dark = false, workbook = report) {
  const node = document.createElement('div'); document.body.append(node); root = createRoot(node)
  await act(async () => root?.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookView report={workbook} loading={false} /></App></ConfigProvider>))
  return node
}
const button = (name: string) => Array.from(document.querySelectorAll('button')).find(item => item.textContent === name || item.getAttribute('aria-label') === name)!
async function search(value: string) {
  const input = document.querySelector<HTMLInputElement>('[aria-label="搜索报表字段"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function selectTwentyRows(node: HTMLElement) {
  const pageSize = node.querySelector<HTMLElement>('.ant-pagination-options-size-changer [role="combobox"]')!
  await act(async () => pageSize.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0 })))
  const option = [...document.querySelectorAll<HTMLElement>('.ant-select-item-option')].find(item => /^20\D/.test(item.textContent?.trim() ?? ''))
  expect(option).toBeDefined()
  await act(async () => option?.click())
}

it.each([false, true])('shows all 31 dates by default and resets the page size (dark=%s)', async dark => {
  const rows = [...report.rows, ...Array.from({ length: 10 }, (_, index) => ({ date: `2026-07-${index + 22}`, cells: {} }))]
  const node = await mount(dark, { ...report, rows })
  expect(node.querySelectorAll('tr[data-row-key]')).toHaveLength(31)
  expect(node.querySelectorAll('th')).toHaveLength(11)
  expect(node.textContent).not.toContain('下一组字段')
  expect(node.textContent).toContain('10 个字段')
  await search('110')
  expect(node.querySelectorAll('th')).toHaveLength(2)
  expect(node.querySelector('th:nth-child(2)')?.textContent).toContain('110车间')
  await search('不存在')
  expect(node.textContent).toContain('没有匹配的字段')
  await act(async () => button('重置视图').click())
  await selectTwentyRows(node)
  expect(node.querySelectorAll('tr[data-row-key]')).toHaveLength(20)
  await act(async () => node.querySelector<HTMLElement>('.ant-pagination-item-2')?.click())
  expect(node.querySelectorAll('tr[data-row-key]')).toHaveLength(11)
  expect(node.querySelector('tr[data-row-key]')?.getAttribute('data-row-key')).toBe('2026-07-21')
  await act(async () => button('重置视图').click())
  expect(node.querySelectorAll('th')).toHaveLength(11)
  expect(node.querySelectorAll('tr[data-row-key]')).toHaveLength(31)
})

it('copies blank cells and sorts the displayed rows with headers', async () => {
  const node = await mount()
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(writeText)
  try {
    expect(node.querySelector('tr[data-row-key="2026-07-03"] td:nth-child(2)')?.textContent).toBe('')
    await act(async () => button('复制本页').click())
    expect(writeText.mock.calls[0][0].split('\n')).toHaveLength(22)
    expect(writeText.mock.calls[0][0]).toContain('2026-07-03\t\t19001')
    await act(async () => node.querySelector<HTMLElement>('th:nth-child(2)')?.click())
    expect(node.querySelector('tr[data-row-key]')?.getAttribute('data-row-key')).toBe('2026-07-21')
    await act(async () => button('复制本页').click())
    expect(writeText.mock.calls[1][0].split('\n')[1]).toContain('2026-07-21\t1000\t1001')
    expect(writeText.mock.calls[1][0]).not.toContain('1,000')
  } finally { vi.restoreAllMocks() }
})

it('keeps the formula bar tied to the selected cell when rows move and clears it when the field is filtered out', async () => {
  const node = await mount()
  const cell = node.querySelector('[data-grid-row="0"][data-grid-column="2"]')
  const sourceInput = () => node.querySelector<HTMLInputElement>('[aria-label="单元格内容与公式"]')
  await act(async () => cell?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
  expect(sourceInput()?.value).toBe('0')
  await act(async () => node.querySelector<HTMLElement>('th:nth-child(2)')?.click())
  expect(node.querySelector('tr[data-row-key]')?.getAttribute('data-row-key')).toBe('2026-07-21')
  expect(sourceInput()?.value).toBe('0')
  expect(node.querySelector('tr[data-row-key="2026-07-01"] [data-grid-column="2"]')?.getAttribute('aria-selected')).toBe('true')
  await search('101车间')
  expect(sourceInput()?.value).toBe('')
})

it('reports clipboard failure and retains the grid for keyboard copying', async () => {
  const node = await mount()
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('denied'))
  try {
    await act(async () => button('复制本页').click())
    expect(document.body.textContent).toContain('复制失败，请选中表格区域后按 Ctrl+C 复制')
    expect(node.querySelectorAll('[data-grid-row]')).not.toHaveLength(0)
  } finally { vi.restoreAllMocks() }
})

it('copies only the visible page and matching fields after searching', async () => {
  const node = await mount()
  await search('110')
  await selectTwentyRows(node)
  await act(async () => node.querySelector<HTMLElement>('.ant-pagination-item-2')?.click())
  const cell = node.querySelector<HTMLElement>('[data-grid-row="0"][data-grid-column="0"]')!
  await act(async () => cell.focus())
  await act(async () => cell.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', ctrlKey: true, bubbles: true, cancelable: true })))
  const setData = vi.fn()
  const copy = new Event('copy', { bubbles: true, cancelable: true })
  Object.defineProperty(copy, 'clipboardData', { value: { setData } })
  cell.dispatchEvent(copy)
  expect(setData).toHaveBeenCalledWith('text/plain', '2026-07-21\t1009')
})

it('shows all fields in a compact grid on narrow screens', async () => {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 500, 30))
  const node = await mount()
  expect(node.querySelectorAll('th')).toHaveLength(11)
  expect(node.querySelector('table')?.style.minWidth || node.querySelector('table')?.style.width).toBeTruthy()
  expect(node.querySelector('.ant-table-small')).not.toBeNull()
  expect(node.textContent).not.toMatch(/仅看当前字段异常|显示字段|舒适|紧凑/)
})

it.each([false, true])('keeps zeros and leaves gaps for negatives in both trend chart types (dark=%s)', async dark => {
  const rows = report.rows.map((row, index) => index === 1 ? {
    ...row,
    cells: { ...row.cells, '0': { status: 'complete', value: '-1000000' } },
  } : row)
  const node = await mount(dark, { ...report, rows })
  const series = [21000, null, null, ...Array.from({ length: 18 }, (_, i) => (18 - i) * 1000)]
  const radio = (label: string) => Array.from(node.querySelectorAll('label')).find(item => item.textContent === label)!
  expect(node.textContent).toContain('-1,000,000')
  await act(async () => radio('趋势').click())
  expect(node.querySelector('[role="combobox"][aria-label="趋势字段"]')).not.toBeNull()
  expect(chartOptions).toHaveBeenLastCalledWith(expect.objectContaining({
    series: [expect.objectContaining({ type: 'line', connectNulls: false, data: series })],
  }))
  expect(node.textContent).toContain('有值 19 / 21 天')
  const disclosure = [...node.querySelectorAll<HTMLElement>('[aria-expanded="false"]')]
    .find(item => item.textContent?.trim() === '查看每日数值')
  expect(disclosure).toBeDefined()
  await act(async () => disclosure?.click())
  expect(disclosure?.getAttribute('aria-expanded')).toBe('true')
  expect(node.textContent).toContain('2026-07-02')
  expect(node.textContent).not.toContain('-1,000,000')
  expect(node.textContent).toContain('2026-07-21')
  await act(async () => radio('柱状图').click())
  expect(chartOptions).toHaveBeenLastCalledWith(expect.objectContaining({
    series: [expect.objectContaining({ type: 'bar', data: series })],
  }))
  await search('102')
  expect(chartOptions).toHaveBeenLastCalledWith(expect.objectContaining({
    series: [expect.objectContaining({ name: '102车间', data: [0, ...Array.from({ length: 20 }, (_, i) => (20 - i) * 1000 + 1)] })],
  }))
  await act(async () => radio('表格').click())
  expect(node.querySelector('th:nth-child(2)')?.textContent).toContain('102车间')
})

it('keeps legitimate subzero temperatures in the trend', async () => {
  const node = await mount(false, { ...report, columns: [{ ...report.columns[0], quantity_kind: 'temperature' }],
    rows: [{ date: '2026-07-01', cells: { '0': { status: 'complete', value: '-5' } } }],
  })
  await act(async () => Array.from(node.querySelectorAll('label')).find(item => item.textContent === '趋势')?.click())
  expect(node.textContent).toContain('有值 1 / 1 天')
})

it('shows an empty chart state when the filtered field only has negative values', async () => {
  const rows = [{ date: '2026-07-01', cells: { '0': { status: 'complete', value: '-1000000' } } }]
  const node = await mount(false, { ...report, rows })
  await search('101')
  await act(async () => Array.from(node.querySelectorAll('label')).find(label => label.textContent === '趋势')?.click())
  expect(node.textContent).toContain('当前字段暂无可绘制的数值')
  expect(node.textContent).toContain('有值 0 / 1 天')
  expect(chartOptions).not.toHaveBeenCalled()
})
