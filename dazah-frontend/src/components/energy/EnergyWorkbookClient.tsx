'use client'

import { useCallback, useState, useSyncExternalStore } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Drawer, Dropdown, Skeleton, Space, Typography } from 'antd'
import { DownloadOutlined, EditOutlined, UploadOutlined } from '@ant-design/icons'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ENERGY_READING_DATASETS, fetchEnergyWorkbookExport, ledgerRequest, reportQuery, type WorkbookReport, type Meter } from '@/lib/api/energy-ledger'
import { downloadBytes } from '@/lib/download'
import { getUserErrorMessage } from '@/lib/user-error'
import { useAuthStore } from '@/stores/auth'
import { EnergyWorkbookImport } from './EnergyWorkbookImport'
import { EnergyWorkbookView } from './EnergyWorkbookView'
import { EnergyWorkbookCellEditor } from './EnergyWorkbookCellEditor'
import { EnergyWorkbookNumberEditor } from './EnergyWorkbookNumberEditor'
import { EnergyWorkbookEditor } from './EnergyWorkbookEditor'
import { coverage, factoryToday, type Quality } from './workbookQuality'
import styles from './EnergyWorkbookGrid.module.css'

const subscribeToHydration = () => () => {}

export function EnergyWorkbookClient({ year, month, dataset, onDirtyChange, onOpenEntry }: {
  year: number
  month: number
  dataset: string
  onDirtyChange?: (dirty: boolean) => void
  onOpenEntry?: () => void
}) {
  const { message, modal } = App.useApp()
  const [importOpen, setImportOpen] = useState(false)
  const [editingReport, setEditingReport] = useState(false)
  const [exporting, setExporting] = useState(false)
  const queryClient = useQueryClient()
  const [active, setActive] = useState<{ date: string; key: string }[]>([])
  const closeEditor = useCallback((date: string, key: string) => setActive(current => current.filter(cell => cell.date !== date || cell.key !== key)), [])
  const canEdit = useAuthStore(state => state.hasPagePermission('energy:reports', 'operate'))
  const canImport = useAuthStore(state => state.hasPagePermission('energy:reports', 'operate', 'bulk_import'))
  const canExport = useAuthStore(state => state.hasPagePermission('energy:reports', 'operate', 'sensitive_export'))
  const hydrated = useSyncExternalStore(subscribeToHydration, () => true, () => false)
  const query = reportQuery({ year, month, dataset })
  const reportKey = ['energy-ledger', 'workbook', query]
  const report = useQuery({ queryKey: reportKey, queryFn: () => ledgerRequest<WorkbookReport>(`/reporting/workbook?${query}`) })
  const today = factoryToday()
  const counts = report.data && coverage(report.data, today)
  const [filter, setFilter] = useState<Quality>()
  const editableDataset = ENERGY_READING_DATASETS.includes(dataset)
  const fields = useQuery({ queryKey: ['energy-ledger', 'editable-fields'], queryFn: () => ledgerRequest<Meter[]>('/input-fields'), enabled: hydrated && canEdit && editableDataset && Boolean(report.data && !report.data.numbers_only) })
  function field(key: string) {
    if (!editableDataset) return undefined
    const matches = fields.data?.filter(item => item.definition.enabled && item.definition.source_sheet === dataset && String(item.definition.source_column) === key)
    return matches?.length === 1 ? matches[0] : undefined
  }

  function confirmExport(sheet?: string) {
    if (!canExport || exporting) return
    modal.confirm({
      title: '导出能源报表？',
      content: `将下载 ${year} 年 ${month} 月${sheet ? `的「${sheet}」` : '的全部工作表'}。`,
      okText: '确认导出',
      cancelText: '取消',
      onOk: async () => {
        setExporting(true)
        try {
          const bytes = await fetchEnergyWorkbookExport({ year, month, dataset: sheet })
          downloadBytes(bytes, `energy-workbook-${year}-${String(month).padStart(2, '0')}.xlsx`)
        } catch (error) {
          message.error(getUserErrorMessage(error instanceof Error ? error.message : undefined, '报表导出失败，请稍后重试'))
        } finally {
          setExporting(false)
        }
      },
    })
  }
  return <>
    <div className={styles.reportHeader}>
      <div className={styles.reportIdentity}><Typography.Title level={4}>{dataset}</Typography.Title><div className={styles.reportMeta}>{year}年{month}月{counts && <>
        <span>已取得 {counts.valid}/{counts.expected} 项</span>
        {!editingReport && <Space size={4}>
          {(['missing', 'abnormal'] as const).map(key => <Button key={key} size="small"
            type={filter === key ? 'primary' : 'text'} danger={key === 'abnormal' && counts[key] > 0}
            aria-pressed={filter === key} onClick={() => setFilter(filter === key ? undefined : key)}>
            {key === 'missing' ? '缺填' : '异常'} {counts[key]}
          </Button>)}
          {counts.later > 0 && <span>未到期 {counts.later}</span>}
        </Space>}
      </>}</div></div>
      <Space size={8} wrap>
        {!editingReport && hydrated && canEdit && onOpenEntry && report.data && !report.data.custom && (
          (editableDataset || report.data.numbers_only) && <Button size="small" onClick={onOpenEntry}>按日填报</Button>
        )}
        {!editingReport && hydrated && canEdit && report.data && (
          <Button size="small" icon={<EditOutlined aria-hidden="true" />} onClick={() => setEditingReport(true)}>编辑报表</Button>
        )}
        {!editingReport && hydrated && canImport && (
          <Button size="small" icon={<UploadOutlined />} onClick={() => setImportOpen(true)}>导入 Excel</Button>
        )}
        {hydrated && canExport && <Dropdown trigger={['click']} menu={{ items: [
          { key: 'current', label: '导出当前数据表', onClick: () => confirmExport(dataset) },
          { key: 'all', label: '导出本月全部工作表', onClick: () => confirmExport() },
        ] }}>
          <Button size="small" loading={exporting} icon={<DownloadOutlined aria-hidden="true" />}>导出报表</Button>
        </Dropdown>}
      </Space>
    </div>
    {report.error && <PlatformNotice type="error" title={report.error.message} action={<Button onClick={() => void report.refetch()}>重试</Button>} />}
    {report.data && !report.data.custom && !report.data.columns.length && !editingReport && <PlatformNotice title="该数据表暂无当前权限范围内的字段" description="请核对查询月份，或由能源管理员导入对应的 Excel 文件。" />}
    {report.isLoading && <Skeleton active paragraph={{ rows: 8 }} />}
    {editableDataset && canEdit && !report.data?.numbers_only && fields.error && <Space wrap><Typography.Text type="danger">无法加载可填写字段：{fields.error.message}</Typography.Text><Button onClick={() => void fields.refetch()}>重试</Button></Space>}
    {report.data && editingReport && <EnergyWorkbookEditor report={report.data} onDirtyChange={onDirtyChange} onClose={() => setEditingReport(false)} onSaved={saved => {
      queryClient.setQueryData(reportKey, saved)
      setEditingReport(false)
      void queryClient.invalidateQueries({ queryKey: ['energy-ledger', 'workbook'] })
      void queryClient.invalidateQueries({ queryKey: ['energy-ledger', 'datasets'] })
      void queryClient.invalidateQueries({ queryKey: ['energy-ledger', 'entry-card-settings'] })
    }} />}
    {report.data && !editingReport && <EnergyWorkbookView key={query} filter={filter} today={today} onClearFilter={() => setFilter(undefined)} report={report.data} loading={report.isFetching} editing={{
      canEdit: (date, key) => {
        if (!hydrated || !canEdit) return false
        const cell = report.data?.rows.find(row => row.date === date)?.cells[key]
        if (report.data?.custom || cell?.edit_input) return false
        if (report.data?.numbers_only) return Boolean(cell && cell.provenance?.source_kind !== 'formula')
        const status = cell?.status ?? ''
        return Boolean(field(key) && report.data?.columns.find(column => column.key === key)?.value_kind === 'reading' && ['complete', 'missing_reading', 'source_blank'].includes(status))
      },
      start: (date, key) => setActive(current => current.some(cell => cell.date === date && cell.key === key) ? current : [...current, { date, key }]),
      render: (date, key) => {
        if (!hydrated || !canEdit || !active.some(cell => cell.date === date && cell.key === key)) return null
        const onClose = () => closeEditor(date, key)
        if (report.data?.numbers_only) {
          const cell = report.data.rows.find(row => row.date === date)?.cells[key]
          return cell && cell.provenance?.source_kind !== 'formula' ? <EnergyWorkbookNumberEditor key={`${date}:${key}`} date={date} dataset={dataset} column={Number(key)} cell={cell} onClose={onClose} /> : null
        }
        const target = field(key)
        return target ? <EnergyWorkbookCellEditor key={`${date}:${key}`} date={date} dataset={dataset} pointId={target.id} onClose={onClose} /> : null
      },
    }} />}
    <Drawer title="导入能源 Excel" size={1000} open={canImport && importOpen} onClose={() => setImportOpen(false)} destroyOnHidden maskClosable={false}>
      {canImport && importOpen && <EnergyWorkbookImport year={year} />}
    </Drawer>
  </>
}
