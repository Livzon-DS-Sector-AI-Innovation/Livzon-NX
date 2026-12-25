import { useId, useState } from 'react'
import { App, Button, DatePicker, Empty, Input, Pagination, Segmented, Typography } from 'antd'
import { CopyOutlined, SearchOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { QUALITY_LABELS, type WorkbookReport } from '@/lib/api/energy-ledger'
import { EnergyWorkbookGrid, type WorkbookEditing, type WorkbookSelection } from './EnergyWorkbookGrid'
import { EnergyWorkbookTrend } from './EnergyWorkbookTrend'
import { sortWorkbookRows, workbookCellSource, workbookClipboardText, workbookColumnLetter, type WorkbookSort } from './workbook-view'
import { EnergyWorkbookHistory } from './EnergyWorkbookHistory'
import { factoryToday, quality, qualityNames, type Quality } from './workbookQuality'
import styles from './EnergyWorkbookGrid.module.css'

const DEFAULT_PAGE_SIZE = 31

export function EnergyWorkbookView({ report, loading, editing, filter, onClearFilter, today = factoryToday() }: {
  report: WorkbookReport; loading: boolean; editing?: WorkbookEditing
  filter?: Quality; onClearFilter?: () => void; today?: string
}) {
  const [history, setHistory] = useState(false)
  const { message } = App.useApp()
  const [search, setSearch] = useState('')
  const [range, setRange] = useState<[string, string]>()
  const [mode, setMode] = useState<'table' | 'trend'>('table')
  const [chartType, setChartType] = useState<'line' | 'bar'>('line')
  const [trendField, setTrendField] = useState<string>()
  const [mobileOptionsOpen, setMobileOptionsOpen] = useState(false)
  const optionsId = useId()
  const [sort, setSort] = useState<WorkbookSort>()
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE)
  const [copying, setCopying] = useState(false)
  const [active, setActive] = useState<{ date: string; key: string; filter?: Quality }>()
  const query = search.trim().toLowerCase()
  const searched = report.columns.filter(column => column.label.toLowerCase().includes(query))
  const dates = range ? report.rows.filter(row => row.date >= range[0] && row.date <= range[1]) : report.rows
  const columns = filter ? searched.filter(column => dates.some(row => quality(row.cells[column.key], row.date, today, column) === filter)) : searched
  const filteredRows = filter ? dates.filter(row => columns.some(column => quality(row.cells[column.key], row.date, today, column) === filter)) : dates
  const sortedRows = sortWorkbookRows(filteredRows, sort && (sort.key === 'date' || columns.some(column => column.key === sort.key)) ? sort : undefined)
  const currentPage = Math.min(page, Math.max(1, Math.ceil(sortedRows.length / pageSize)))
  const rows = sortedRows.slice((currentPage - 1) * pageSize, currentPage * pageSize)
  const isTable = mode === 'table'
  const hasFilters = Boolean(query || range || filter)
  const view = { ...report, columns, rows }
  const viewKey = JSON.stringify([filter, columns.map(column => column.key), rows.map(row => row.date)])
  const firstMatch = filter && rows.length ? columns.find(column => quality(rows[0].cells[column.key], rows[0].date, today, column) === filter) : undefined
  const selected = active && active.filter === filter ? active : (firstMatch && { date: rows[0].date, key: firstMatch.key })
  const activeRowIndex = rows.findIndex(row => row.date === selected?.date)
  const activeColumnIndex = columns.findIndex(column => column.key === selected?.key)
  const activeRow = rows[activeRowIndex]
  const activeColumn = columns[activeColumnIndex]
  const initialCell = activeRow && activeColumn ? { row: activeRowIndex, column: activeColumnIndex + 1 } : undefined
  const activeCell = activeRow && activeColumn ? activeRow.cells[activeColumn.key] : undefined
  const source = workbookCellSource(activeCell)
  const state = activeRow && activeColumn ? quality(activeCell, activeRow.date, today, activeColumn) : undefined
  function selectedStatus() {
    if (!state || !activeCell) return '—'
    if (state === 'valid') return source.type
    if (state !== 'abnormal') return qualityNames[state]
    if (Number(activeCell.value) < 0) return '负值待核对'
    return QUALITY_LABELS[activeCell.status] ?? '异常'
  }
  function resetView() {
    onClearFilter?.()
    setSearch(''); setRange(undefined)
    setSort(undefined); setPage(1); setPageSize(DEFAULT_PAGE_SIZE)
    setTrendField(undefined); setChartType('line'); setActive(undefined)
  }
  function selectCell({ end }: WorkbookSelection) {
    const row = rows[end.row]
    const column = columns[end.column - 1]
    setActive(row && column ? { date: row.date, key: column.key, filter } : undefined)
  }
  async function copyPage() {
    setCopying(true)
    try {
      await navigator.clipboard.writeText(workbookClipboardText(rows, columns))
      void message.success(`已复制 ${rows.length} 行、${columns.length + 1} 列（含表头）`)
    } catch {
      void message.error('复制失败，请选中表格区域后按 Ctrl+C 复制')
    } finally { setCopying(false) }
  }
  return <>
    <div className={styles.viewToolbar}>
      <Segmented size="small" aria-label="报表视图" value={mode} onChange={setMode} options={[{ label: '表格', value: 'table' }, { label: '趋势', value: 'trend' }]} />
      <Button
        className={styles.mobileOptionsToggle}
        size="small"
        aria-expanded={mobileOptionsOpen}
        aria-controls={optionsId}
        onClick={() => setMobileOptionsOpen(open => !open)}
      >{hasFilters ? '筛选与显示（已筛选）' : '筛选与显示'}</Button>
      <div id={optionsId} className={styles.viewOptions} data-open={mobileOptionsOpen}>
        <div className={styles.viewFilters}>
          <Input size="small" className={styles.fieldSearch} aria-label="搜索报表字段" prefix={<SearchOutlined />} placeholder="搜索车间 / 字段" allowClear value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} />
          <DatePicker.RangePicker size="small" aria-label="筛选日期范围" placeholder={['开始日期', '结束日期']} defaultPickerValue={[dayjs(`${report.year}-${report.month}-01`), dayjs(`${report.year}-${report.month}-01`)]} value={range ? [dayjs(range[0]), dayjs(range[1])] : null} onChange={value => { setRange(value?.[0] && value[1] ? [value[0].format('YYYY-MM-DD'), value[1].format('YYYY-MM-DD')] : undefined); setPage(1) }} disabledDate={date => date.year() !== report.year || date.month() + 1 !== report.month} />
        </div>
        <div className={styles.viewActions}>
          {isTable && <Button size="small" icon={<CopyOutlined />} disabled={!rows.length || !columns.length} loading={copying} onClick={() => void copyPage()}>复制本页</Button>}
          <Button size="small" type="link" onClick={resetView}>重置视图</Button>
        </div>
      </div>
    </div>
    {isTable && columns.length > 0 && rows.length > 0 && <div className={styles.formulaBar}>
      <Typography.Text keyboard>{activeRow && activeColumn ? `${workbookColumnLetter(Number(activeColumn.key))}${Number(activeRow.date.slice(-2)) + 1}` : '—'}</Typography.Text>
      <Input size="small" aria-label="单元格内容与公式" value={source.content} placeholder={activeRow && activeColumn ? undefined : '选择单元格查看内容或公式'} readOnly />
      <div className={styles.viewActions}>
        <Typography.Text type="secondary">{selectedStatus()}</Typography.Text>
        <Button type="link" size="small" disabled={!activeCell} onClick={() => setHistory(true)}>数据追溯</Button>
      </div>
    </div>}
    {history && activeRow && activeColumn && activeCell && <EnergyWorkbookHistory dataset={report.dataset} day={activeRow.date} column={activeColumn} cell={activeCell} onClose={() => setHistory(false)} />}
    {filter && !columns.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={'当前范围没有' + qualityNames[filter] + '数据'} />
      : !columns.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={report.columns.length ? '没有匹配的字段' : report.custom ? '尚未添加字段' : '暂无报表字段'} />
      : !filteredRows.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选没有匹配的日期" />
      : isTable ? <EnergyWorkbookGrid key={viewKey} monthly={report} today={today} filter={filter} report={view} loading={loading} editing={editing} density="small" sort={sort} initialCell={initialCell} onSelection={selectCell} onSort={next => { setSort(next); setPage(1) }} />
      : <EnergyWorkbookTrend report={{ ...report, columns, rows: filteredRows }} field={trendField} onFieldChange={setTrendField} chartType={chartType} onChartTypeChange={setChartType} />}
    <div className={styles.tableFooter}>
      <span>显示 {filteredRows.length} 个日期 · {columns.length} 个字段</span>
      {isTable && <Pagination size="small" current={currentPage} total={filteredRows.length} pageSize={pageSize} showSizeChanger pageSizeOptions={[10, 20, 31]} onChange={(next, size) => { setPage(size === pageSize ? next : 1); setPageSize(size) }} />}
    </div>
  </>
}
