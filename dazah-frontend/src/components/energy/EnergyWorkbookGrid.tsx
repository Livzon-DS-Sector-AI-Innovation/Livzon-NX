import { useRef, useState, type ComponentProps, type KeyboardEvent, type MouseEvent } from 'react'
import { Select, Space, Table, Tag, Typography } from 'antd'
import type { ReactNode } from 'react'
import { formatAmount, type WorkbookReport } from '@/lib/api/energy-ledger'
import { reviewDetails, sourceComparisonDetails } from './energy-review'
import { metrics, monthlyStat, quality, type Metric, type Quality } from './workbookQuality'
import styles from './EnergyWorkbookGrid.module.css'
import { readableWorkbookNumber, sourceCalculationText, workbookCellText, workbookColumnLetter, type WorkbookSort } from './workbook-view'

type Position = { row: number; column: number }
export type WorkbookSelection = { start: Position; end: Position }
type Cell = WorkbookReport['rows'][number]['cells'][string]

// Ant Design forwards these attributes to its table even though TableProps omits role.
const tableAccessibility = {
  role: 'grid',
  'aria-label': '能源报表数据',
} satisfies Pick<ComponentProps<'table'>, 'role' | 'aria-label'>

function renderCell(cell: Cell | undefined) {
  if (!cell || ['complete', 'adjusted', 'source_blank', 'abnormal_dependency', 'negative_usage'].includes(cell.status)) return readableWorkbookNumber(workbookCellText(cell))
  if (cell.status === 'not_applicable') return <Typography.Text type="secondary">不适用</Typography.Text>
  if (cell.status !== 'pending_review') {
    const text = workbookCellText(cell)
    return text ? <Tag color="warning">{text}</Tag> : null
  }
  const reviews = reviewDetails(cell.provenance)
  const comparison = sourceComparisonDetails(cell.provenance)
  if (comparison) return <Space orientation="vertical" size={0}><Typography.Text>{readableWorkbookNumber(formatAmount(comparison.reportedValue))}</Typography.Text><Tag color="warning">待核对</Tag><Typography.Text>系统计算值：{sourceCalculationText(cell)}</Typography.Text><Typography.Text>差异（原表－系统）：{comparison.difference === null ? '无法计算' : readableWorkbookNumber(formatAmount(comparison.difference))}</Typography.Text><Typography.Text type="secondary">{comparison.source}；{[...new Set(reviews.map(review => review.reason))].join('；')}</Typography.Text></Space>
  return <Space orientation="vertical" size={0}><Tag color="warning">待确认</Tag><Typography.Text>原表值：{reviews.map(review => formatAmount(review.reportedValue)).join('；') || '—'}</Typography.Text><Typography.Text>系统计算值：{formatAmount(cell.calculated_value)}</Typography.Text><Typography.Text type="secondary">{reviews.map(review => `${review.reason}；${review.source}`).join('；')}</Typography.Text></Space>
}

export type WorkbookEditing = { canEdit: (date: string, key: string) => boolean; start: (date: string, key: string) => void; render: (date: string, key: string) => ReactNode }

type SheetControls = {
  paste: (position: Position, text: string) => void
  clear: (selection: WorkbookSelection) => void
  source: (row: number, column: number) => string
  edit: (position: Position) => void
}

export function EnergyWorkbookGrid({ report, monthly, today, filter, loading, density = 'middle', sort, onSort, editing, onSelection, sheet, initialCell = { row: 0, column: 0 } }: {
  monthly?: WorkbookReport
  today?: string
  filter?: Quality
  report?: WorkbookReport
  loading: boolean
  density?: 'middle' | 'small'
  sort?: WorkbookSort
  onSort?: (sort: WorkbookSort) => void
  editing?: WorkbookEditing
  onSelection?: (selection: WorkbookSelection) => void
  sheet?: SheetControls
  initialCell?: Position
}) {
  const [metric, setMetric] = useState<Metric>('月度统计')
  const container = useRef<HTMLDivElement>(null)
  const [selection, setSelection] = useState<WorkbookSelection>({ start: initialCell, end: initialCell })
  const rows = report?.rows ?? []
  const columns = report?.columns ?? []
  const dateWidth = density === 'small' ? 114 : 128
  const columnWidth = density === 'small' ? 124 : 160
  const top = Math.min(selection.start.row, selection.end.row)
  const bottom = Math.max(selection.start.row, selection.end.row)
  const left = Math.min(selection.start.column, selection.end.column)
  const right = Math.max(selection.start.column, selection.end.column)

  function select(next: WorkbookSelection) {
    setSelection(next)
    onSelection?.(next)
  }

  function move(position: Position, extend = false) {
    select({ start: extend ? selection.start : position, end: position })
    const target = container.current?.querySelector<HTMLElement>(`[data-grid-row="${position.row}"][data-grid-column="${position.column}"]`)
    target?.focus({ preventScroll: true })
    target?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }

  function navigate(event: KeyboardEvent<HTMLElement>, position: Position) {
    if (event.target !== event.currentTarget) return
    if (sheet && !loading && (event.key === 'Delete' || event.key === 'Backspace')) {
      event.preventDefault(); sheet.clear(selection); return
    }
    if (sheet && !loading && event.key === 'F2' && position.column > 0) {
      event.preventDefault(); sheet.edit(position); return
    }
    if (event.key === 'F2' && editable(position.row, position.column)) {
      event.preventDefault(); editing?.start(rows[position.row].date, columns[position.column - 1].key); return
    }
    const { key, ctrlKey, metaKey, shiftKey } = event
    if ((ctrlKey || metaKey) && key.toLowerCase() === 'a') {
      event.preventDefault()
      select({ start: { row: 0, column: 0 }, end: { row: rows.length - 1, column: columns.length } })
      return
    }
    let { row, column } = position
    switch (key) {
      case 'ArrowUp': row = ctrlKey || metaKey ? 0 : row - 1; break
      case 'ArrowDown': row = ctrlKey || metaKey ? rows.length - 1 : row + 1; break
      case 'ArrowLeft': column = ctrlKey || metaKey ? 0 : column - 1; break
      case 'ArrowRight': column = ctrlKey || metaKey ? columns.length : column + 1; break
      case 'Home': column = 0; if (ctrlKey || metaKey) row = 0; break
      case 'End': column = columns.length; if (ctrlKey || metaKey) row = rows.length - 1; break
      case 'Enter': row += shiftKey ? -1 : 1; break
      case 'Tab':
        column += shiftKey ? -1 : 1
        if (column < 0) { row--; column = columns.length }
        if (column > columns.length) { row++; column = 0 }
        if (row < 0 || row >= rows.length) return
        break
      case 'Escape': move(position); return
      default: return
    }
    event.preventDefault()
    move({ row: Math.max(0, Math.min(rows.length - 1, row)), column: Math.max(0, Math.min(columns.length, column)) }, shiftKey && key !== 'Tab' && key !== 'Enter')
  }

  function editable(row: number, column: number) {
    return !loading && column > 0 && Boolean(editing?.canEdit(rows[row].date, columns[column - 1].key))
  }
  function cellProps(row: number, column: number) {
    const selected = row >= top && row <= bottom && column >= left && column <= right
    return {
      'data-grid-row': row, 'data-grid-column': column,
      'aria-selected': selected,
      role: 'gridcell',
      'aria-readonly': !(sheet && column > 0 && !loading) && !editable(row, column),
      title: sheet && column > 0 ? '双击或按 F2 编辑公式栏' : editable(row, column) ? '双击或按 F2 填写与修改' : undefined,
      onDoubleClick: () => {
        if (sheet && !loading && column > 0) sheet.edit({ row, column })
        else if (editable(row, column)) editing?.start(rows[row].date, columns[column - 1].key)
      },
      tabIndex: row === selection.end.row && column === selection.end.column ? 0 : -1,
      className: selected ? styles.selected : undefined,
      onMouseDown: (event: MouseEvent<HTMLElement>) => {
        if (event.target instanceof Element && event.target.closest('input, button, .ant-input-number')) return
        if (event.button !== 0) return
        event.preventDefault()
        move({ row, column }, event.shiftKey)
      },
      onMouseEnter: (event: MouseEvent<HTMLElement>) => {
        if (event.buttons === 1) move({ row, column }, true)
      },
      onKeyDown: (event: KeyboardEvent<HTMLElement>) => navigate(event, { row, column }),
    }
  }

  return <div ref={container} className={styles.grid} data-monthly={Boolean(monthly)} role="group" aria-label={`${report?.dataset ?? '能源'}数据表`} onPaste={event => {
    if (!sheet || loading || event.target instanceof HTMLInputElement) return
    event.preventDefault()
    sheet.paste(selection.end, event.clipboardData.getData('text/plain'))
  }} onCopy={event => {
    if (event.target instanceof HTMLInputElement) return
    if (!rows.length) return
    const text = rows.slice(top, bottom + 1).map((row, index) => [row.date, ...columns.map((column, columnIndex) => sheet ? sheet.source(top + index, columnIndex + 1) : workbookCellText(row.cells[column.key]))]
      .slice(left, right + 1).map(value => value.replace(/[\t\r\n]+/g, ' ')).join('\t')).join('\n')
    event.preventDefault()
    event.clipboardData.setData('text/plain', text)
  }}>
    <Table summary={monthly && today ? () => <Table.Summary fixed="bottom">
      <Table.Summary.Row>
        <Table.Summary.Cell index={0}>
          <Select size="small" aria-label="整月统计方式" value={metric} onChange={setMetric} options={metrics.map(value => ({ value }))} />
        </Table.Summary.Cell>
        {columns.map((column, index) => {
          const stat = monthlyStat(monthly, column, metric, today)
          return <Table.Summary.Cell key={column.key} index={index + 1} align="right">
            <div>{stat.text}</div>
            {metric !== '有效天数' && <Typography.Text type="secondary">{stat.days}</Typography.Text>}
          </Table.Summary.Cell>
        })}
      </Table.Summary.Row>
    </Table.Summary> : undefined} {...tableAccessibility} rowKey="date" size={density} loading={loading} dataSource={rows} pagination={false} scroll={{ x: columns.length * columnWidth + dateWidth, y: 'var(--report-grid-height)' }} onChange={(_, __, sorter) => {
      if (Array.isArray(sorter)) return
      onSort?.(sorter.order && sorter.columnKey ? { key: String(sorter.columnKey), order: sorter.order } : undefined)
    }} columns={[
      { title: sheet ? 'A · 日期' : '日期', key: 'date', dataIndex: 'date', width: dateWidth, fixed: 'left', sorter: Boolean(onSort), sortOrder: sort?.key === 'date' ? sort.order : null, onCell: (_, row) => cellProps(row ?? 0, 0) },
      ...columns.map((column, index) => ({
        title: <span className={styles.columnLabel} title={column.label}>{sheet && `${workbookColumnLetter(Number(column.key))} · `}{column.label}{sheet && column.unit && `（${column.unit}）`}</span>,
        key: column.key,
        width: columnWidth,
        sorter: Boolean(onSort),
        sortOrder: sort?.key === column.key ? sort.order : null,
        align: 'right' as const,
        onCell: (_: WorkbookReport['rows'][number], row?: number) => cellProps(row ?? 0, index + 1),
        render: (_: unknown, row: WorkbookReport['rows'][number]) => {
          const cell = row.cells[column.key]
          const state = today && quality(cell, row.date, today, column)
          const text = renderCell(cell)
          const marker = state === 'abnormal' && cell?.status !== 'pending_review'
            ? <Typography.Text type="danger" aria-label="异常">⚠ </Typography.Text>
            : state === 'missing' && filter === 'missing' ? <Typography.Text type="warning">缺填</Typography.Text> : null
          return editing?.render(row.date, column.key) ?? <>{marker}{text}</>
        },
      })),
    ]} />
  </div>
}
