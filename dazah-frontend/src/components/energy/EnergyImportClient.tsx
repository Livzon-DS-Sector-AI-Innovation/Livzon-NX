'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { useRef, useState } from 'react'
import { App, Button, Collapse, InputNumber, Space, Table, Tooltip, Typography, Upload } from 'antd'
import { UploadOutlined } from '@ant-design/icons'
import { confirmLedgerImport, previewLedgerImport } from '@/actions/energy-ledger'
import { formatAmount, resolveLedgerAction, type ImportPreview } from '@/lib/api/energy-ledger'
import { previewColumns, type ImportColumn } from './energy-import'
import styles from './EnergyWorkspace.module.css'

export function EnergyImportClient({ onChanged, initialYear }: { onChanged: () => Promise<unknown>; initialYear: number }) {
  const { message, modal } = App.useApp()
  const [file, setFile] = useState<File>()
  const [year, setYear] = useState<number | null>(initialYear)
  const [preview, setPreview] = useState<ImportPreview>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const confirming = useRef(false)
  const columns = previewColumns(preview)
  const periods = Array.isArray(preview?.payload.periods) ? preview.payload.periods.filter(item => typeof item === 'string') : []
  const reportPeriod = typeof preview?.payload.report_period === 'string' ? preview.payload.report_period : undefined
  const warnings = Array.isArray(preview?.payload.warnings) ? preview.payload.warnings.filter(item => typeof item === 'string') : []
  const count = preview?.payload.number_count
  const importedCount = preview?.payload.imported_count

  const validYear = year !== null && Number.isInteger(year) && year >= 2000 && year <= 2100

  function clearPreview() {
    setPreview(undefined); setError('')
  }

  async function inspect(selected: File, importYear: number) {
    if (busy) return
    setBusy(true)
    clearPreview()
    try {
      const data = new FormData()
      data.set('file', selected)
      data.set('year', String(importYear))
      setPreview(await resolveLedgerAction(previewLedgerImport(data)))
    } catch (cause) { setError(getUserErrorMessage(cause instanceof Error ? cause.message : '无法读取文件', '无法读取文件')) }
    finally { setBusy(false) }
  }

  async function confirm() {
    if (!preview || preview.status !== 'preview' || confirming.current) return
    confirming.current = true
    setBusy(true); setError('')
    try {
      const result = await resolveLedgerAction(confirmLedgerImport(preview.id))
      setPreview(result)
      message.success('Excel 数值已导入')
      await onChanged().catch(() => { message.warning('数值已导入，请刷新报表查看') })
    } catch (cause) {
      setError(getUserErrorMessage(cause instanceof Error ? cause.message : '导入未完成', '导入未完成'))
    } finally { confirming.current = false; setBusy(false) }
  }

  return <Space orientation="vertical" style={{ width: '100%' }}>
    <div className={styles.filters}>
      <div className={`${styles.filterField} ${styles.filterFieldFile}`}><label htmlFor="energy-import-file">能源 Excel</label><Upload className={styles.importUpload} accept=".xlsx" maxCount={1} disabled={busy || !validYear} showUploadList={false} fileList={file ? [{ uid: 'energy-import', name: file.name }] : []} beforeUpload={selected => {
        setFile(selected)
        if (validYear) void inspect(selected, year)
        return false
      }}><Tooltip title={file?.name}><Button id="energy-import-file" className={styles.importUploadButton} icon={<UploadOutlined />} disabled={busy || !validYear} aria-label="选择能源 Excel">{file?.name ?? '选择 Excel 文件'}</Button></Tooltip></Upload></div>
      <label className={`${styles.filterField} ${styles.filterFieldCompact}`} htmlFor="energy-import-year">导入年份<InputNumber<number> id="energy-import-year" aria-label="导入年份" value={year} disabled={busy} onChange={value => {
        setYear(value)
        clearPreview()
        if (file && value && Number.isInteger(value) && value >= 2000 && value <= 2100) void inspect(file, value)
      }} min={2000} max={2100} /></label>
      {busy && !preview && <Typography.Text role="status">正在读取文件…</Typography.Text>}
      {preview?.status === 'preview' &&
        <Button type="primary" disabled={!columns.length} loading={busy} onClick={() => modal.confirm({
          title: '确认导入 Excel 数值',
          content: `${file?.name ?? '当前文件'} · ${typeof count === 'number' ? count : 0} 个数值。${reportPeriod ? `仅导入 ${reportPeriod}，本月原表优先于旧批次的跨月数据。` : ''}相同数值只保留一份，遇到冲突时整批停止。`,
          onOk: confirm,
        })}>导入</Button>}
    </div>
    {error && <Typography.Text type="danger" aria-live="assertive">{error}</Typography.Text>}
    {preview && <>
      <Typography.Text>{preview.status === 'imported' ? `已导入 · 新增 ${typeof importedCount === 'number' ? importedCount : 0} 项` : `待确认 · ${typeof count === 'number' ? count : 0} 个数值`}</Typography.Text>
      {periods.length > 0 && <Typography.Text>报表月份 {periods.join('、')}</Typography.Text>}
      {warnings.length > 0 && <Collapse size="small" ghost items={[{
        key: 'source-warnings', label: '部分单元格没有可导入的数值',
        children: <Typography.Text type="secondary">{warnings.join('；')}</Typography.Text>,
      }]} />}
      <Table<ImportColumn> rowKey="key" dataSource={columns} pagination={{ pageSize: 20, hideOnSinglePage: true }} scroll={{ x: 560 }} columns={[
        { title: '工作表', dataIndex: 'sheet' },
        { title: '原表字段', dataIndex: 'label' },
        { title: '原表列', dataIndex: 'column' },
        { title: '数值数', dataIndex: 'count', align: 'right' },
        { title: '首个数值', dataIndex: 'sample', align: 'right', render: formatAmount },
      ]} />
    </>}
  </Space>
}
