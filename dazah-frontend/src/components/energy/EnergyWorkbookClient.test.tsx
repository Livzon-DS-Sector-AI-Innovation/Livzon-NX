/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, hydrateRoot } from 'react-dom/client'
import { renderToString } from 'react-dom/server'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { WorkbookReport } from '@/lib/api/energy-ledger'

const query = vi.hoisted(() => ({ data: undefined as WorkbookReport | undefined, error: undefined as Error | undefined, refetch: vi.fn() }))
const access = vi.hoisted(() => ({ canImport: false, canExport: false, canEnter: false }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: { hasPagePermission: (page: string, level: string, action?: string) => boolean }) => boolean) => selector({
  hasPagePermission: (page, level, action) => level === 'operate' && (
    (page === 'energy:reports' && !action && access.canEnter) ||
    (page === 'energy:reports' && action === 'bulk_import' && access.canImport) ||
    (page === 'energy:reports' && action === 'sensitive_export' && access.canExport)
  ),
}) }))
vi.mock('@/lib/api/energy-ledger', async original => ({
  ...await original<typeof import('@/lib/api/energy-ledger')>(), fetchEnergyWorkbookExport: vi.fn(),
}))
vi.mock('@/lib/download', () => ({ downloadBytes: vi.fn() }))
vi.mock('./EnergyWorkbookImport', () => ({ EnergyWorkbookImport: ({ year }: { year: number }) => <div>导入年份：{year}</div> }))
vi.mock('@tanstack/react-query', () => ({ useQueryClient: () => ({}), useQuery: (options: { queryKey: string[] }) => options.queryKey[1] === 'workbook' ? query : {} }))

import { EnergyWorkbookClient } from './EnergyWorkbookClient'
import { fetchEnergyWorkbookExport } from '@/lib/api/energy-ledger'
import { downloadBytes } from '@/lib/download'

afterEach(() => { query.data = undefined; query.error = undefined; query.refetch.mockReset(); access.canImport = false; access.canExport = false; access.canEnter = false; vi.clearAllMocks(); document.body.innerHTML = '' })

describe('monthly original workbook views', () => {
  it.each([false, true])('keeps formula failure states and displays formula results without hover tips (dark=%s)', async dark => {
    query.data = { numbers_only: false, year: 2026, month: 10, dataset: '101车间', columns: [{ key: '4', label: '蒸汽', unit: '待确认', value_kind: 'usage', quantity_kind: 'mass' }], rows: [
      { date: '2026-10-01', cells: { '4': { value: '10', status: 'complete', provenance: { source_sheet: '101车间', source_cell: 'D2', formula: "='蒸汽量'!D2", calculation_policy: 'system', reference: { reported_value: '11' } } } } },
      { date: '2026-10-31', cells: { '4': { value: null, status: 'source_formula_error', provenance: { formula: "='蒸汽量'!D37:D36" } } } },
    ], available_count: 1, expected_count: 2 }
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookClient year={2026} month={10} dataset="101车间" /></App></ConfigProvider>))
    expect(node.textContent).toContain('原表公式需核对')
    const value = node.querySelector('tr[data-row-key] td:nth-child(2)')!
    expect(value.textContent).toBe('10')
    expect(node.querySelector('u')).toBeNull()
    await act(async () => {
      value.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
      await new Promise(resolve => setTimeout(resolve, 150))
    })
    expect(document.querySelector('[role="tooltip"]')).toBeNull()
    expect(document.body.textContent).not.toContain('系统公式')
    await act(async () => value.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0 })))
    expect(node.querySelector<HTMLInputElement>('[aria-label="单元格内容与公式"]')?.value).toBe("='蒸汽量'!D2")
    expect(node.textContent).toContain('来源公式')
    await act(async () => root.unmount())
  })
  it.each([false, true])('retains pending originals and the reason in both appearances (dark=%s)', async dark => {
    query.data = { numbers_only: false, year: 2026, month: 7, dataset: '冰水量', available_count: 0, expected_count: 1,
      columns: [{ key: '14', label: '新北江发酵7°', unit: 'm³', quantity_kind: 'volume', value_kind: 'usage' }],
      rows: [{ date: '2026-07-26', cells: { '14': { value: null, calculated_value: '2049315', status: 'pending_review', provenance: { review: [{ reason: '底码跳变与手填冲突', source: '飞书N31', reported_value: '28674' }] } } } }],
    }
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookClient year={2026} month={7} dataset="冰水量" /></App></ConfigProvider>))
    expect(node.textContent).toContain('待确认')
    expect(node.textContent).toContain('原表值：28674')
    expect(node.textContent).toContain('系统计算值：2049315')
    expect(node.textContent).toContain('底码跳变与手填冲突；飞书N31')
    await act(async () => root.unmount())
  })
  it.each([false, true])('shows missing data and not applicable separately from numeric zero (dark=%s)', async dark => {
    query.data = { numbers_only: false, year: 2028, month: 1, dataset: '日总量', columns: [{ key: '5', label: '外供蒸汽占比', unit: '比例', value_kind: 'usage', quantity_kind: 'ratio' }], rows: [
      { date: '2028-01-01', cells: { '5': { value: null, status: 'missing_dependency' } } },
      { date: '2028-01-02', cells: { '5': { value: null, status: 'not_applicable' } } },
      { date: '2028-01-03', cells: { '5': { value: '0', status: 'complete' } } },
    ], available_count: 1, expected_count: 2 }
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    try {
      await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookClient year={2028} month={1} dataset="日总量" /></App></ConfigProvider>))
      expect(Array.from(node.querySelectorAll('tr[data-row-key] td:nth-child(2)')).map(cell => cell.textContent)).toEqual(['', '不适用', '0'])
    } finally { await act(async () => root.unmount()) }
  })
  it('hydrates before displaying the authorized import button', async () => {
    access.canImport = true
    const node = document.createElement('div'); document.body.append(node)
    const content = <App><EnergyWorkbookClient year={2026} month={7} dataset="日总量" /></App>
    node.innerHTML = renderToString(content)
    expect(node.textContent).not.toContain('导入 Excel')
    const recoverableError = vi.fn()
    let root: ReturnType<typeof hydrateRoot> | undefined
    await act(async () => { root = hydrateRoot(node, content, { onRecoverableError: recoverableError }) })
    expect(recoverableError).not.toHaveBeenCalled()
    expect(node.textContent).toContain('导入 Excel')
    await act(async () => root?.unmount())
  })
  it.each([[false, false], [false, true], [true, false], [true, true]])('opens imports only for authorized users (dark=%s, allowed=%s)', async (dark, allowed) => {
    access.canImport = allowed
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookClient year={2026} month={7} dataset="日总量" /></App></ConfigProvider>))
    expect(node.textContent).not.toContain('按原表逐日查看')
    expect(node.textContent).not.toContain('导出报表')
    expect(node.querySelector('[role=alert]')).toBeNull()
    const button = Array.from(node.querySelectorAll('button')).find(item => item.textContent?.replaceAll(' ', '') === '导入Excel')
    expect(Boolean(button)).toBe(allowed)
    if (button) {
      await act(async () => button.click())
      expect(document.querySelector('[role=dialog]')?.textContent).toContain('导入年份：2026')
    }
    await act(async () => root.unmount())
  })
  it('distinguishes zero from blank values and keeps the export month', async () => {
    access.canExport = true
    const bytes = new ArrayBuffer(0)
    vi.mocked(fetchEnergyWorkbookExport).mockResolvedValue(bytes)
    query.data = { numbers_only: false, year: 2026, month: 7, dataset: '饮用水码', columns: [{ key: '2', label: '101水表', unit: 'm3', value_kind: 'reading', quantity_kind: 'volume' }], rows: [{ date: '2026-07-01', cells: { '2': { value: '0', status: 'complete' } } }, { date: '2026-07-02', cells: { '2': { value: null, status: 'missing_reading' } } }, { date: '2026-07-03', cells: { '2': { value: null, status: 'unconfigured' } } }], available_count: 1, expected_count: 3 }
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<App><EnergyWorkbookClient year={2026} month={7} dataset="饮用水码" /></App>))
    expect(node.textContent).toContain('已取得 1/3 项')
    expect(node.querySelector('tr[data-row-key="2026-07-02"] td:nth-child(2)')?.textContent).toBe('')
    expect(node.textContent).toContain('待确认配置')
    expect(Array.from(node.querySelectorAll('td')).some(cell => cell.textContent === '0')).toBe(true)
    const exportButton = Array.from(node.querySelectorAll('button')).find(button => button.textContent === '导出报表')!
    for (const [label, dataset] of [['导出当前数据表', '饮用水码'], ['导出本月全部工作表', undefined]]) {
      await act(async () => exportButton.click())
      const entry = [...document.querySelectorAll<HTMLElement>('[role=menuitem]')].find(item => item.textContent === label)
      expect(entry).toBeDefined()
      await act(async () => entry?.click())
      const scope = [...document.querySelectorAll('[role=dialog]')].find(item => item.textContent?.includes(dataset ? `的「${dataset}」` : '的全部工作表'))
      const confirm = [...(scope?.querySelectorAll<HTMLButtonElement>('button') ?? [])].find(item => item.textContent?.replace(/\s/g, '') === '确认导出')
      expect(confirm).toBeDefined()
      await act(async () => confirm?.click())
      expect(fetchEnergyWorkbookExport).toHaveBeenLastCalledWith({ year: 2026, month: 7, dataset })
      expect(downloadBytes).toHaveBeenLastCalledWith(bytes, 'energy-workbook-2026-07.xlsx')
    }
    await act(async () => root.unmount())
  })
  it.each([false, true])('keeps calculated workshop cells read-only in numeric reports (dark=%s)', async dark => {
    access.canEnter = true
    query.data = { numbers_only: true, year: 2026, month: 10, dataset: '101车间', columns: [
      { key: '3', label: '电', unit: '', value_kind: 'usage', quantity_kind: '' },
      { key: '4', label: '蒸汽', unit: '', value_kind: 'usage', quantity_kind: '' },
    ], rows: [{ date: '2026-10-01', cells: {
      '3': { value: '36', status: 'complete', provenance: { source_kind: 'formula' } },
      '4': { value: '10', status: 'complete', provenance: { source_kind: 'excel' } },
    } }], available_count: 2, expected_count: 2 }
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookClient year={2026} month={10} dataset="101车间" /></App></ConfigProvider>))
    const [, power, steam] = node.querySelectorAll('tr[data-row-key] td')
    expect(power.getAttribute('aria-readonly')).toBe('true')
    expect(steam.getAttribute('aria-readonly')).toBe('false')
    await act(async () => root.unmount())
  })
  it.each([false, true])('shows original field names and plain values without evidence interactions (dark=%s)', async dark => {
    query.data = { numbers_only: false, year: 2026, month: 7, dataset: '日总量', columns: [
      { key: '2', label: '锅炉产气量', unit: '原表数值单位', value_kind: 'usage', quantity_kind: 'volume' },
      { key: '3', label: '外供蒸汽占比', unit: '比例', value_kind: 'usage', quantity_kind: 'ratio' },
    ], rows: [{ date: '2026-07-01', cells: {
      '2': { value: '1106.00000000', status: 'complete', trace_id: 'trace-1' },
      '3': { value: '0', status: 'adjusted', reading_id: 'reading-1' },
    } }], available_count: 2, expected_count: 2 }
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyWorkbookClient year={2026} month={7} dataset="日总量" /></App></ConfigProvider>))
    expect(Array.from(node.querySelectorAll('th')).map(cell => cell.textContent)).toEqual(['日期', '锅炉产气量', '外供蒸汽占比'])
    expect(Array.from(node.querySelectorAll('tr[data-row-key] td')).map(cell => cell.textContent)).toEqual(['2026-07-01', '1,106', '0'])
    expect(node.querySelectorAll('td button, td a, td .ant-tag')).toHaveLength(0)
    await act(async () => node.querySelector('tr[data-row-key] td:nth-child(2)')?.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(document.body.textContent).not.toContain('原表数据依据')
    expect(node.textContent).not.toContain('原表数值单位')
    await act(async () => root.unmount())
  })
  it('shows denied access and keeps an explicit retry', async () => {
    query.error = new Error('无权查询该计量范围')
    const node = document.createElement('div'); document.body.append(node)
    const root = createRoot(node)
    await act(async () => root.render(<App><EnergyWorkbookClient year={2026} month={7} dataset="饮用水码" /></App>))
    expect(node.textContent).toContain('无权查询该计量范围')
    const retry = Array.from(node.querySelectorAll('button')).find(button => button.textContent?.replaceAll(' ', '') === '重试')
    await act(async () => retry?.click())
    expect(query.refetch).toHaveBeenCalledOnce()
    await act(async () => root.unmount())
  })
})

it.each([false, true])('locates gaps and anomalies without changing monthly statistics (dark=%s)', async dark => {
  query.data = { numbers_only: false, year: 2020, month: 1, dataset: '电量', available_count: 1, expected_count: 3,
    columns: [{ key: '2', label: '车间电量', unit: '', value_kind: 'usage', quantity_kind: 'electricity' }],
    rows: ['complete', 'missing_dependency', 'source_formula_error'].map((status, index) => ({
      date: '2020-01-0' + (index + 1), cells: { '2': { status, value: index ? null : '0' } },
    })),
  }
  const node = document.createElement('div'); document.body.append(node)
  const root = createRoot(node)
  const click = async (name: string) => {
    const button = [...node.querySelectorAll('button')].find(item => item.textContent?.trim() === name)
    expect(button).toBeDefined()
    await act(async () => button?.click())
  }
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App>
      <EnergyWorkbookClient year={2020} month={1} dataset="电量" />
    </App></ConfigProvider>))
    await click('缺填 1')
    expect(node.querySelectorAll('tr[data-row-key]')).toHaveLength(1)
    expect(node.querySelector('tr[data-row-key]')?.textContent).toContain('2020-01-02')
    expect(node.querySelector('[aria-selected=true]')?.textContent).toBe('缺填')
    expect(node.textContent).toContain('合 0')
    expect(node.textContent).toContain('1/3 天')
    await click('异常 1')
    expect(node.querySelector('tr[data-row-key]')?.textContent).toContain('原表公式需核对')
    await click('重置视图')
    expect(node.querySelectorAll('tr[data-row-key]')).toHaveLength(3)
  } finally { await act(async () => root.unmount()) }
})
