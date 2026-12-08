'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Drawer, Grid, Input, InputNumber, Modal, Space, Table, Typography } from 'antd'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { saveDirectReadings } from '@/actions/energy-ledger'
import { ENERGY_READING_DATASETS, resolveLedgerAction, formatAmount, ledgerRequest, reportQuery, type DirectReading, type Revision, type WorkbookReport } from '@/lib/api/energy-ledger'
import { useAuthStore } from '@/stores/auth'
import styles from './EnergyWorkspace.module.css'
import { OwnEnergyCardReceipts } from './EnergyCardReceiptRetry'
import { EnergyDatePicker } from './EnergyDatePicker'
import { EnergyWorkbookView } from './EnergyWorkbookView'
import { EnergyWorkbookNumberEditor } from './EnergyWorkbookNumberEditor'

type Item = DirectReading['items'][number]

function fieldName(name: string) {
  return name.replace(/^开发验证\s*[·•:：-]\s*/, '')
}

export function EnergyReportEntry({ dataset, initialDate, onDirtyChange }: {
  dataset: string
  initialDate: string
  onDirtyChange: (dirty: boolean) => void
}) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  const canOperate = useAuthStore(state => state.hasPagePermission('energy:reports', 'operate'))
  const [date, setDate] = useState(initialDate)
  const [values, setValues] = useState<Record<string, string | undefined>>({})
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [historyId, setHistoryId] = useState<string>()
  const screens = Grid.useBreakpoint()
  const compact = !screens.md
  const [editingColumn, setEditingColumn] = useState<string>()
  const [numberDirty, setNumberDirty] = useState(false)
  const hasMeterReadings = ENERGY_READING_DATASETS.includes(dataset)
  const query = reportQuery({ reading_date: date, dataset })
  const numbers = useQuery({
    queryKey: ['energy-ledger', 'input-number', query],
    queryFn: () => ledgerRequest<WorkbookReport | null>(`/input-number?${query}`),
    enabled: Boolean(date),
  })
  const readings = useQuery({
    queryKey: ['energy-ledger', 'input-readings', query],
    queryFn: () => ledgerRequest<DirectReading>(`/input-readings?${query}`),
    enabled: Boolean(date) && numbers.data === null && hasMeterReadings,
  })
  const history = useQuery({ queryKey: ['energy-ledger', 'history', historyId], queryFn: () => ledgerRequest<Revision[]>(`/ledger-history/reading/${historyId}`), enabled: Boolean(historyId) })
  const items = readings.data?.items ?? []
  const pending = items.flatMap(row => {
    const value = values[row.point_id] ?? row.draft_value
    return value !== undefined && value !== null && value !== '' && (value !== row.value || row.draft_value !== null) ? [{ point_id: row.point_id, version: row.version, value }] : []
  })
  const dirty = numberDirty || Object.keys(values).length > 0
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])

  function changeSelection(change: () => void) {
    const apply = () => { setValues({}); setReason(''); setError(''); setEditingColumn(undefined); change() }
    if (dirty) {
      modal.confirm({ title: '切换数据范围', content: '有未保存的输入，切换将放弃这些输入。', okText: '放弃并切换', cancelText: '继续填写', onOk: apply })
    } else apply()
  }
  async function save(draft: boolean) {
    if (!canOperate || busy) return
    if (!pending.length) { setError('请填写至少一个原始字段'); return }
    setBusy(true); setError('')
    try {
      await resolveLedgerAction(saveDirectReadings({ reading_date: date, dataset, values: pending, draft, reason }))
      setValues({}); setReason(''); setConfirmOpen(false)
      await client.invalidateQueries({ queryKey: ['energy-ledger'] })
      message.success(draft ? '草稿已保存' : '原始数据已保存，关联台账已更新')
    } catch (cause) { setError(getUserErrorMessage(cause instanceof Error ? cause.message : '保存未完成，输入已保留', '保存未完成，输入已保留')) }
    finally { setBusy(false) }
  }
  const valueInput = (row: Item) => (
    <InputNumber<string> className={styles.entryValue} stringMode min="0" precision={row.precision} disabled={!canOperate || busy} aria-label={`${fieldName(row.name)}本次填写`} value={values[row.point_id] ?? row.draft_value ?? undefined} onChange={value => setValues(current => ({ ...current, [row.point_id]: value ?? '' }))} />
  )
  return <>
    <div className={styles.filters}>
      <div className={styles.filterField}><label htmlFor="energy-entry-date">数据日期</label><EnergyDatePicker id="energy-entry-date" label="数据日期" disabled={busy} allowClear={false} value={date} onChange={value => changeSelection(() => setDate(value))} /></div>
    </div>
    {canOperate && <OwnEnergyCardReceipts date={date} dataset={dataset} />}
    {numbers.error && <PlatformNotice type="error" title={getUserErrorMessage(numbers.error.message)} action={<Button onClick={() => void numbers.refetch()}>重试</Button>} />}
    {numbers.isLoading && <Typography.Text role="status">正在加载数据…</Typography.Text>}
    {numbers.data && <EnergyWorkbookView key={query} report={numbers.data} loading={numbers.isFetching} editing={{
      canEdit: (_, column) => {
        const cell = numbers.data?.rows[0]?.cells[column]
        return Boolean(canOperate && cell && cell.provenance?.source_kind !== 'formula')
      },
      start: (_, column) => { if (column !== editingColumn) changeSelection(() => setEditingColumn(column)) },
      render: (day, column) => {
        const cell = numbers.data?.rows[0]?.cells[column]
        return editingColumn === column && cell ? <EnergyWorkbookNumberEditor key={`${query}:${column}`} date={day} dataset={dataset} column={Number(column)} cell={cell} onDirtyChange={setNumberDirty} onClose={() => setEditingColumn(undefined)} /> : null
      },
    }} />}
    {numbers.data === null && !hasMeterReadings && <Typography.Text>该日期所在月份暂无可填写数据</Typography.Text>}
    {numbers.data === null && hasMeterReadings && <>
    {(error || readings.error) && <PlatformNotice type="error" title={error || readings.error?.message} description="输入已保留，请核对字段数值或数据版本后重试。" action={<Button onClick={() => void readings.refetch()}>重试</Button>} />}
    {!readings.isPending && !readings.error && !items.length && <PlatformNotice title="该原始表暂无当前权限内的字段" description="请核对数据表。已导入的 Excel 数值可在能源报表中查看。" />}
    <Table<Item> className={styles.entryTable} tableLayout="fixed" rowKey="point_id" dataSource={items} loading={readings.isFetching} pagination={false} columns={compact ? [
      { title: '原始字段', dataIndex: 'name', ellipsis: true, render: (name: string, row) => <div>{fieldName(name)}<span className={styles.savedHint}>已保存 {formatAmount(row.value)}</span></div> },
      { title: '本次填写', width: 200, render: (_, row) => valueInput(row) },
    ] : [
      { title: '原始字段', dataIndex: 'name', ellipsis: true, render: (name: string) => fieldName(name) },
      { title: '已保存数值', width: 200, align: 'right', render: (_, row) => formatAmount(row.value) },
      { title: '本次填写', width: 240, render: (_, row) => valueInput(row) },
      { title: '修改记录', width: 140, align: 'center', render: (_, row) => row.reading_id ? <Button type="link" onClick={() => setHistoryId(row.reading_id!)}>查看记录</Button> : '—' },
    ]} />
    {items.length > 0 && <Space orientation="vertical" style={{ width: '100%' }}>
      <Input.TextArea aria-label="更正原因" placeholder="更正已保存数值时填写原因" maxLength={1000} disabled={busy || !canOperate} value={reason} onChange={event => setReason(event.target.value)} />
      <Space><Button disabled={!canOperate || busy} onClick={() => void save(true)}>保存草稿</Button><Button type="primary" disabled={!canOperate || busy || !date} loading={busy} onClick={() => pending.length ? setConfirmOpen(true) : setError('请填写至少一个原始字段')}>提交生效</Button></Space>
    </Space>}
    <Modal title="确认保存原始数据" open={confirmOpen} onCancel={() => setConfirmOpen(false)} onOk={() => void save(false)} confirmLoading={busy}>
      <p>{dataset} · {date}：本次保存 {pending.length} 项，相关台账将自动重新计算。</p>
      {error && <Typography.Text type="danger">{error}</Typography.Text>}
    </Modal>
    <Drawer title="原始数据修改记录" open={Boolean(historyId)} onClose={() => setHistoryId(undefined)} size={560}>
      {history.error && <PlatformNotice type="error" title={history.error.message} />}
      <Table<Revision> rowKey="id" dataSource={history.data} loading={history.isFetching} pagination={false} columns={[{ title: '版本', dataIndex: 'version' }, { title: '时间', dataIndex: 'created_at' }, { title: '数值', render: (_, row) => String(row.payload.value ?? '—') }, { title: '原因', dataIndex: 'reason' }]} />
    </Drawer>
    </>}
  </>
}
