import { formatAmount, QUALITY_LABELS, type WorkbookCell, type WorkbookInput, type WorkbookReport } from '@/lib/api/energy-ledger'
import { reviewDetails, sourceComparisonDetails } from './energy-review'

export type WorkbookRow = WorkbookReport['rows'][number]
export type WorkbookSort = { key: string; order: 'ascend' | 'descend' } | undefined

export function workbookColumnLetter(column: number) {
  let label = ''
  for (let index = column; index > 0; index = Math.floor((index - 1) / 26)) {
    label = String.fromCharCode(65 + (index - 1) % 26) + label
  }
  return label
}

export function workbookInput(content: string): WorkbookInput {
  if (content.startsWith("'")) return { kind: 'text', content: content.slice(1) }
  const trimmed = content.trim()
  if (trimmed.startsWith('=')) return { kind: 'formula', content: trimmed }
  if (!trimmed) return { kind: 'blank', content: '' }
  if (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(trimmed)) return { kind: 'number', content: trimmed }
  return { kind: 'text', content }
}

export function workbookInputText(input: WorkbookInput) {
  const content = input.content ?? ''
  return input.kind === 'text' && (workbookInput(content).kind !== 'text' || content.startsWith("'")) ? `'${content}` : content
}

export function workbookCellSource(cell: WorkbookCell | undefined) {
  if (cell?.edit_input) return { type: { number: '数值', text: '文本', formula: '公式', blank: '空白' }[cell.edit_input.kind], content: workbookInputText(cell.edit_input) }
  if (typeof cell?.provenance?.formula === 'string') return { type: '来源公式', content: cell.provenance.formula }
  if (cell && (cell.provenance?.source_kind === 'formula' || cell.provenance?.operation || Array.isArray(cell.provenance?.terms))) {
    return { type: '系统计算', content: sourceCalculationText(cell) }
  }
  if (cell?.value != null) return { type: '数值', content: formatAmount(cell.value) }
  const comparison = sourceComparisonDetails(cell?.provenance)
  return comparison ? { type: '来源数值', content: formatAmount(comparison.reportedValue) } : { type: '空白', content: '' }
}

export function fillWorkbookFormula(formula: string, rowOffset: number) {
  return formula.replace(/"(?:[^"]|"")*"|(?<![\p{L}\p{N}_.])((?:'(?:[^']|'')+'|[\p{L}\p{N}_.]+)!)?(\$?[A-Z]{1,3})(\$?)([1-9]\d*)(?![\p{L}\p{N}_.(])/giu,
    (reference: string, sheet: string | undefined, column: string | undefined, absolute: string | undefined, row: string | undefined) => {
      if (!column || !row || absolute) return reference
      const next = Number(row) + rowOffset
      return next < 1 ? '#REF!' : `${sheet ?? ''}${column}${next}`
    })
}

export function workbookCellText(cell: WorkbookCell | undefined): string {
  if (!cell) return ''
  if (cell.edit_input?.kind === 'text') return cell.edit_input.content ?? ''
  if (cell.edit_input?.kind === 'formula' && cell.provenance?.draft) return cell.edit_input.content
  if (cell.status === 'not_applicable') return '不适用'
  if (cell.status === 'pending_review') {
    const comparison = sourceComparisonDetails(cell.provenance)
    if (comparison) return `待核对；原表值：${formatAmount(comparison.reportedValue)}；系统计算值：${sourceCalculationText(cell)}；差异（原表－系统）：${comparison.difference === null ? '无法计算' : formatAmount(comparison.difference)}`
    const reviews = reviewDetails(cell.provenance)
    return `待确认；原表值：${reviews.map(review => formatAmount(review.reportedValue)).join('；') || '—'}；系统计算值：${formatAmount(cell.calculated_value)}`
  }
  if (['complete', 'adjusted', 'source_blank', 'abnormal_dependency', 'negative_usage'].includes(cell.status)) {
    const value = cell.value ?? (cell.status === 'negative_usage' ? cell.calculated_value : null)
    return value == null ? '' : formatAmount(value)
  }
  if (cell.value == null && ['missing_reading', 'missing_dependency'].includes(cell.status)) return ''
  return QUALITY_LABELS[cell.status] || cell.status
}

export function sourceCalculationText(cell: WorkbookCell): string {
  if (cell.calculated_value != null) return formatAmount(cell.calculated_value)
  const comparison = sourceComparisonDetails(cell.provenance)
  const status = comparison?.calculationStatus ?? ''
  if (status === 'abnormal_dependency') return '无法重算'
  return `无法重算（${QUALITY_LABELS[status] || status || '来源待核对'}）`
}

export function readableWorkbookNumber(value: string): string {
  if (!/^[+-]?\d+(?:\.\d+)?$/.test(value)) return value
  const [integer, fraction] = value.split('.')
  return integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction ? `.${fraction}` : '')
}

export function decimalParts(value: string) {
  const match = /^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(value)
  if (!match) return undefined
  const exponent = Number(match[4] ?? 0)
  // Energy quantities are bounded decimals; reject unbounded external exponents.
  if (!Number.isSafeInteger(exponent) || Math.abs(exponent) > 100) return undefined
  const fraction = match[3] ?? ''
  return { coefficient: BigInt(`${match[1]}${match[2]}${fraction}`), scale: fraction.length - exponent }
}

export function sortWorkbookRows(rows: WorkbookRow[], sort: WorkbookSort): WorkbookRow[] {
  if (!sort) return rows
  return [...rows].sort((a, b) => {
    if (sort.key === 'date') return a.date.localeCompare(b.date) * (sort.order === 'ascend' ? 1 : -1)
    const first = workbookCellText(a.cells[sort.key]), second = workbookCellText(b.cells[sort.key])
    const firstNumeric = decimalParts(first), secondNumeric = decimalParts(second)
    if (Boolean(firstNumeric) !== Boolean(secondNumeric)) return firstNumeric ? -1 : 1
    if (!firstNumeric || !secondNumeric) return a.date.localeCompare(b.date)
    const scale = Math.max(firstNumeric.scale, secondNumeric.scale)
    const firstFixed = firstNumeric.coefficient * BigInt(10) ** BigInt(scale - firstNumeric.scale)
    const secondFixed = secondNumeric.coefficient * BigInt(10) ** BigInt(scale - secondNumeric.scale)
    return (firstFixed < secondFixed ? -1 : firstFixed > secondFixed ? 1 : 0) * (sort.order === 'ascend' ? 1 : -1)
  })
}

export function workbookClipboardText(rows: WorkbookRow[], columns: WorkbookReport['columns']): string {
  const clean = (value: string) => value.replace(/[\t\r\n]+/g, ' ')
  return [['日期', ...columns.map(column => column.label)], ...rows.map(row => [row.date, ...columns.map(column => workbookCellText(row.cells[column.key]))])]
    .map(row => row.map(clean).join('\t')).join('\n')
}
