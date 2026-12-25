import { useEffect, useRef, useState } from 'react'
import { App, Button, Checkbox, Empty, Input, Modal, Space, Typography } from 'antd'
import { RedoOutlined, UndoOutlined } from '@ant-design/icons'
import { saveEnergyWorkbook } from '@/actions/energy-ledger'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { formatAmount, type WorkbookEdit, type WorkbookReport } from '@/lib/api/energy-ledger'
import { EnergyWorkbookGrid, type WorkbookSelection } from './EnergyWorkbookGrid'
import { fillWorkbookFormula, workbookCellSource, workbookColumnLetter, workbookInput, workbookInputText } from './workbook-view'
import styles from './EnergyWorkbookGrid.module.css'

type CellEdit = NonNullable<WorkbookEdit['cells']>[number]
type FieldEdit = NonNullable<WorkbookEdit['fields']>[number]
type Draft = { cells: Record<string, CellEdit>; fields: Record<number, FieldEdit> }
const emptyDraft: Draft = { cells: {}, fields: {} }
const initialSelection: WorkbookSelection = { start: { row: 0, column: 0 }, end: { row: 0, column: 0 } }
const cellKey = (day: number, column: number) => `${day}:${column}`

export function EnergyWorkbookEditor({ report, onSaved, onClose, onDirtyChange }: {
  report: WorkbookReport
  onSaved: (report: WorkbookReport) => void
  onClose: () => void
  onDirtyChange?: (dirty: boolean) => void
}) {
  const { message, modal } = App.useApp()
  const [base] = useState(report)
  const [history, setHistory] = useState({ past: [] as Draft[], draft: emptyDraft, future: [] as Draft[] })
  const [selection, setSelection] = useState(initialSelection)
  const [field, setField] = useState<FieldEdit>()
  const [error, setError] = useState('')
  const [reason, setReason] = useState('')
  const [saving, setSaving] = useState(false)
  const [typing, setTyping] = useState<{ row: number; column: number; text: string }>()
  const formulaBar = useRef<HTMLDivElement>(null)
  const { draft, past, future } = history
  const edits = Object.values(draft.cells)
  const correcting = edits.some(edit => {
    const cell = base.rows[edit.day - 1]?.cells[String(edit.column)]
    return cell && (cell.edit_input || cell.value != null || cell.calculated_value != null || cell.status === 'pending_review' || typeof cell.provenance?.formula === 'string')
  })
  const fieldEdits = Object.values(draft.fields)
  const dirty = edits.length + fieldEdits.length > 0
  const columns = base.columns.map(column => {
    const edited = draft.fields[Number(column.key)]
    return edited ? { ...column, label: edited.label, unit: edited.unit ?? '', feishu_input: edited.feishu_input } : column
  }).concat(fieldEdits.filter(item => item.create).map(item => ({
    key: String(item.column), label: item.label, unit: item.unit ?? '', value_kind: 'usage', quantity_kind: '', feishu_input: item.feishu_input,
  }))).sort((a, b) => Number(a.key) - Number(b.key))
  const nextColumn = Math.max(1, ...columns.map(column => Number(column.key))) + 1
  const focus = selection.end
  const selectedColumn = columns[focus.column - 1]
  const selectedBaseCell = selectedColumn ? base.rows[focus.row]?.cells[selectedColumn.key] : undefined
  const selectedEdit = selectedColumn ? draft.cells[cellKey(focus.row + 1, Number(selectedColumn.key))] : undefined
  const selectedSource = workbookCellSource(selectedBaseCell)
  const selectedInput = selectedEdit ? selectedEdit.input : selectedBaseCell?.edit_input
  const inputValue = selectedInput ? workbookInputText(selectedInput)
    : !selectedEdit && ['数值', '来源公式'].includes(selectedSource.type) ? selectedSource.content : ''

  useEffect(() => {
    onDirtyChange?.(dirty)
    if (!dirty) return
    const preventExit = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', preventExit)
    return () => { window.removeEventListener('beforeunload', preventExit); onDirtyChange?.(false) }
  }, [dirty, onDirtyChange])

  function change(next: Draft, coalesce = false) {
    setError('')
    setHistory({ past: coalesce ? past : [...past.slice(-99), draft], draft: next, future: [] })
  }

  function stage(changes: CellEdit[], coalesce = false) {
    const cells = { ...draft.cells }
    for (const edit of changes) {
      const key = cellKey(edit.day, edit.column)
      const existing = base.rows[edit.day - 1]?.cells[String(edit.column)]?.edit_input ?? null
      if (existing?.kind === edit.input?.kind && existing?.content === edit.input?.content) delete cells[key]
      else cells[key] = edit
    }
    change({ ...draft, cells }, coalesce)
  }

  function rangeChanges(select: WorkbookSelection, value: CellEdit['input']): CellEdit[] {
    const top = Math.min(select.start.row, select.end.row)
    const bottom = Math.max(select.start.row, select.end.row)
    const left = Math.max(1, Math.min(select.start.column, select.end.column))
    const right = Math.max(select.start.column, select.end.column)
    return base.rows.slice(top, bottom + 1).flatMap((_, index) => columns.slice(left - 1, right).map(column => ({
      day: top + index + 1, column: Number(column.key), input: value,
    })))
  }

  function inputSource(row: number, column: number): WorkbookInputSource {
    const key = columns[column - 1]?.key
    const stored = key ? base.rows[row]?.cells[key] : undefined
    const edited = key ? draft.cells[cellKey(row + 1, Number(key))] : undefined
    const input = edited ? edited.input : stored?.edit_input
    if (input) return { input, content: workbookInputText(input) }
    const formula = stored?.provenance?.formula
    if (typeof formula === 'string' && formula.startsWith('=')) return { input: { kind: 'formula', content: formula }, content: formula }
    return { input, content: stored?.value == null || stored.edit_input ? '' : formatAmount(stored.value) }
  }

  function paste(position: WorkbookSelection['start'], text: string) {
    if (!text || position.column < 1) return
    if (text.length > 400_000) {
      setError('粘贴内容过长，请分批粘贴')
      return
    }
    const values = text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n').map(row => row.split('\t'))
    if (position.row + values.length > base.rows.length || values.some(row => position.column - 1 + row.length > columns.length || row.some(value => value.length > 2048))) {
      setError('粘贴区域超出本月日期、字段范围或单元格长度限制')
      return
    }
    stage(values.flatMap((row, rowOffset) => row.map((value, columnOffset) => ({
      day: position.row + rowOffset + 1, column: Number(columns[position.column + columnOffset - 1].key), input: workbookInput(value),
    }))))
  }

  function fillDown() {
    const top = Math.min(selection.start.row, selection.end.row)
    const changes = rangeChanges(selection, null).filter(edit => edit.day > top + 1)
    stage(changes.map(edit => {
      const index = columns.findIndex(column => Number(column.key) === edit.column)
      const source = inputSource(top, index + 1)
      const input = source.input ?? workbookInput(source.content)
      return { ...edit, input: input.kind === 'formula' ? { ...input, content: fillWorkbookFormula(input.content ?? '', edit.day - top - 1) } : input }
    }))
  }

  function saveField() {
    if (!field?.label.trim()) return
    change({ ...draft, fields: { ...draft.fields, [field.column]: { ...field, label: field.label.trim(), unit: field.unit.trim() } } })
    setField(undefined)
  }

  async function save() {
    if (saving || !dirty) return
    const invalid = edits.find(({ input }) => {
      if (input?.kind === 'formula') return input.content === '='
      return input?.kind === 'number' && !/^[+-]?(?:\d{1,20}(?:\.\d{0,8})?|\.\d{1,8})$/.test(input.content)
    })
    if (invalid) {
      setError(`${workbookColumnLetter(invalid.column)}${invalid.day + 1} 的数值或公式格式有误`)
      return
    }
    setSaving(true)
    setError('')
    try {
      const saved = unwrapServerActionResult(await saveEnergyWorkbook({
        year: base.year, month: base.month, dataset: base.dataset, version: base.edit_version ?? 0,
        cells: edits, fields: fieldEdits, reason: reason.trim(),
      }))
      onDirtyChange?.(false)
      onSaved(saved)
      message.success('报表已保存')
    } catch (cause) {
      setError(getActionErrorMessage(cause, '保存报表'))
    } finally {
      setSaving(false)
    }
  }

  function confirmSave() {
    if (correcting && !reason.trim()) {
      setError('覆盖或恢复已有数据必须填写更正原因')
      return
    }
    void modal.confirm({ title: `保存 ${base.dataset} ${base.year}年${base.month}月的修改`,
      content: `本次修改 ${fieldEdits.length} 个字段和 ${edits.length} 个单元格，保存后立即在本月报表生效。`,
      okText: '保存', cancelText: '返回编辑', onOk: save,
    })
  }

  const view = { ...base, columns, rows: base.rows.map((row, index) => ({ ...row, cells: Object.fromEntries(columns.map(column => {
    const edited = draft.cells[cellKey(index + 1, Number(column.key))]
    if (!edited) return [column.key, row.cells[column.key] ?? { status: 'source_blank' }]
    if (edited.input === null) return [column.key, { status: 'source_blank' }]
    const { kind, content } = edited.input
    return [column.key, {
      status: kind === 'blank' ? 'source_blank' : 'complete', value: kind === 'number' ? content : null,
      edit_input: edited.input, provenance: { draft: true },
    }]
  })) })) } satisfies WorkbookReport

  return <>
    <div className={styles.viewToolbar}>
      <Button size="small" disabled={saving || nextColumn > 200} onClick={() => setField({ column: nextColumn, label: '', unit: '', create: true, feishu_input: false })}>新增字段</Button>
      <Button size="small" disabled={!selectedColumn || saving} onClick={() => {
        if (selectedColumn) setField(draft.fields[Number(selectedColumn.key)] ?? {
          column: Number(selectedColumn.key), label: selectedColumn.label, unit: selectedColumn.unit, feishu_input: Boolean(selectedColumn.feishu_input), create: false,
        })
      }}>编辑字段</Button>
      <Button size="small" disabled={focus.row === selection.start.row || !selectedColumn || saving} onClick={fillDown}>向下填充</Button>
      <Button size="small" disabled={!selectedColumn || saving} onClick={() => stage(rangeChanges(selection, null))}>恢复原值</Button>
      <Button size="small" icon={<UndoOutlined />} disabled={!past.length || saving} onClick={() => { setError(''); setHistory({ past: past.slice(0, -1), draft: past[past.length - 1], future: [draft, ...future] }) }}>撤销</Button>
      <Button size="small" icon={<RedoOutlined />} disabled={!future.length || saving} onClick={() => { setError(''); setHistory({ past: [...past, draft], draft: future[0], future: future.slice(1) }) }}>重做</Button>
      {correcting && <Input size="small" required aria-label="更正原因" placeholder="更正原因（必填）" className={styles.fieldSearch} maxLength={1000} value={reason} disabled={saving} onChange={event => { setReason(event.target.value); setError('') }} />}
      <Button type="primary" size="small" disabled={!dirty} loading={saving} onClick={confirmSave}>保存报表</Button>
      <Button size="small" disabled={saving} onClick={() => {
        if (!dirty) onClose()
        else void modal.confirm({ title: '退出编辑并放弃未保存的修改？', okText: '放弃修改', cancelText: '继续编辑', onOk: onClose })
      }}>退出编辑</Button>
    </div>
    {columns.length > 0 && <div ref={formulaBar} className={styles.formulaBar}>
      <Typography.Text keyboard>{selectedColumn ? `${workbookColumnLetter(Number(selectedColumn.key))}${focus.row + 2}` : '—'}</Typography.Text>
      <Input size="small" aria-label="单元格公式栏" value={typing?.row === focus.row && typing.column === focus.column ? typing.text : inputValue} disabled={saving || !selectedColumn} maxLength={2048}
        placeholder={selectedColumn ? '输入数值、文本或以 = 开头的公式' : '先选择要编辑的单元格'}
        onChange={event => {
          if (!selectedColumn) return
          const text = event.target.value
          stage([{ day: focus.row + 1, column: Number(selectedColumn.key), input: workbookInput(text) }], Boolean(typing))
          setTyping({ ...focus, text })
        }}
        onBlur={() => setTyping(undefined)}
        onPressEnter={event => event.currentTarget.blur()}
      />
      <Typography.Text type="secondary">{selectedInput ? workbookCellSource({ status: 'complete', edit_input: selectedInput }).type : selectedColumn ? selectedSource.type : '—'}</Typography.Text>
    </div>}
    {error && <Typography.Text type="danger" aria-live="assertive">{error}</Typography.Text>}
    {columns.length ? <EnergyWorkbookGrid report={view} density="small" loading={saving} onSelection={setSelection} sheet={{
      paste, clear: select => stage(rangeChanges(select, { kind: 'blank', content: '' })),
      source: (row, column) => inputSource(row, column).content,
      edit: () => formulaBar.current?.querySelector('input')?.focus(),
    }} /> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚未添加字段" />}
    <Modal title={field?.create ? '新增报表字段' : '编辑报表字段'} open={Boolean(field)} onCancel={() => setField(undefined)} onOk={saveField}
      okText="应用" cancelText="取消" okButtonProps={{ disabled: !field?.label.trim() }}>
      {field && <Space orientation="vertical" className={styles.workbookForm}>
        <label>字段名称<Input aria-label="字段名称" value={field.label} maxLength={120} onChange={event => setField({ ...field, label: event.target.value })} /></label>
        <label>单位<Input aria-label="单位" value={field.unit ?? ''} maxLength={30} onChange={event => setField({ ...field, unit: event.target.value })} /></label>
        <Checkbox checked={field.feishu_input} onChange={event => setField({ ...field, feishu_input: event.target.checked })}>空白时通过飞书填报数值</Checkbox>
      </Space>}
    </Modal>
  </>
}

type WorkbookInputSource = { input: CellEdit['input'] | undefined; content: string }
