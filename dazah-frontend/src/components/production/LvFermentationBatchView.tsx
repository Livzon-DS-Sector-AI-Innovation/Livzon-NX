'use client'

import { useViewState, useSaveField, useViewFields, view } from '@/components/shared/PageViewState'
import { useEffect, useMemo, useState } from 'react'
import { Button, Card, Empty, Segmented, Select, Space, Spin, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { getLvWorkbookSnapshot, getStatinFermentationDetails, syncLvWorkbook } from '@/actions/production'
import type { Fa450Snapshot } from '@/lib/fa450-source'
import { indexLvWorkbookRows, lvBatchYields, lvTankNeedsReview, lvWorkbookActuals, type LvWorkbookActual } from '@/lib/lv-workbook'
import { lvProcessSheets, lvSheetTemplate, lvSupportingSheets } from '@/lib/lv-workbook-sheets'
import { filterMvBatches, hasMvMeasurement, mvDischargeDate, uniqueMvValues, type MvFermentationBatch, type MvFermentationDetails } from '@/lib/mv-fermentation-detail'
import { reviewLabels } from '@/lib/mv-integrity'
import { findStatinBatch } from '@/lib/statin-batches'
import { getUserErrorMessage } from '@/lib/user-error'
import Fa450SourceControls from './Fa450SourceControls'
import BatchProcessComparison from './BatchProcessComparison'
import { ReviewTag } from './MvIntegrityPanels'
import { StatinBatchDrawer, StatinBatchSearch, statinTimeLabel, type StatinActualFilter } from './StatinBatchLayout'
import { useStatinPlanHistory } from './StatinPlanHistory'
import StatinSheetPanel from './StatinSheetPanel'
import { PRODUCTION_PAGE_KEYS, useProductionPermissions } from './useProductionPermissions'

const workbookOperations = { read: getLvWorkbookSnapshot, sync: syncLvWorkbook }

const lvSummary = { key: 'summary', name: '基础数据', groups: [{
  title: '飞书基础数据',
  fields: { A: '批号', V: '飞书实绩罐号', W: '进罐日期', AR: '放罐日期', BB: '总产量（kg）' },
}] }
const lvSheetCount = 1 + lvSupportingSheets.length + lvProcessSheets.length
const lvDataStatuses = ['linked', 'review', 'empty'] as const
type LvDataStatus = typeof lvDataStatuses[number]

function lvDataStatus(batch: MvFermentationBatch, rows: LvWorkbookActual[], sheetCount: number): LvDataStatus {
  if (!sheetCount) return 'empty'
  return rows.some(row => {
    const recorded = batch.batch_no === row.batchNo ? batch.actual : batch.members.find(m => m.batch_no === row.batchNo)?.actual
    const date = recorded?.dumped_at?.slice(0, 10) ?? recorded?.dump_date
    return lvTankNeedsReview(batch, row) || !row.tanks.length ||
      (recorded?.yield_kg != null && row.yieldKg != null && recorded.yield_kg !== row.yieldKg) ||
      (date && row.dischargeDate && date !== row.dischargeDate)
  }) ? 'review' : 'linked'
}

function dischargeDates(batch: MvFermentationBatch, rows: LvWorkbookActual[]) {
  if (batch.actual?.dump_date || batch.actual?.dumped_at) return mvDischargeDate(batch) ?? '—'
  const registered = batch.members.map(member => member.actual?.dump_date ?? member.actual?.dumped_at?.slice(0, 10))
  return uniqueMvValues(registered.some(Boolean) ? registered : rows.map(row => row.dischargeDate))
}

export default function LvFermentationBatchView({ requestedBatch, openComparison }: { requestedBatch?: string; openComparison?: boolean } = {}) {
  const { canSync } = useProductionPermissions(PRODUCTION_PAGE_KEYS.overview)
  const [data, setData] = useState<MvFermentationDetails>()
  const [snapshot, setSnapshot] = useState<Fa450Snapshot | null>(null)
  const [latest, setLatest] = useState<Fa450Snapshot | null>(null)
  const [sourceError, setSourceError] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [page, setPage] = useViewState<number>('batchPage', 1, view.page)
  const [size, setSize] = useViewState<number>('batchSize', 20, view.size)
  const [query, setQuery] = useViewState<string>('batchSearch', '', view.text)
  const [filter, setFilter] = useViewState<StatinActualFilter>('actual', 'all', view.choice(['actual', 'planned', 'all']))
  const [reviewStatus, setReviewStatus] = useViewState<LvDataStatus | 'all'>('review', 'all', view.choice(['all', ...lvDataStatuses]))
  const [active, setActive] = useState(openComparison ? undefined : requestedBatch)
  const fields = useViewFields()
  const [comparison, setComparison] = useState<string[] | null>(openComparison ? (requestedBatch ? [requestedBatch] : []) : null)
  useSaveField('compare', comparison ? '1' : undefined, true)
  useSaveField('batch', active, true)
  const [measurement, setMeasurement] = useState(lvProcessSheets[0].key)

  function acceptSnapshot(value: Fa450Snapshot) {
    setSnapshot(value)
    setSourceError(false)
    if (!value.version || value.version === value.versions?.[0]?.version) setLatest(value)
  }

  useEffect(() => {
    let current = true
    getStatinFermentationDetails('LV').then(result => {
      if (!current) return
      if (result.code === 200 && result.data) setData(result.data)
      else setError(getUserErrorMessage(undefined, '洛伐他汀发酵批次加载失败', result.code))
    }).catch(() => {
      if (current) setError('洛伐他汀发酵批次加载失败')
    })
    return () => { current = false }
  }, [attempt])

  useEffect(() => {
    let current = true
    void getLvWorkbookSnapshot().then(result => {
      if (!current) return
      if (result.code === 200 && result.data) { setSnapshot(result.data); setLatest(result.data) }
      else setSourceError(true)
    }).catch(() => { if (current) setSourceError(true) })
    return () => { current = false }
  }, [])

  const history = useStatinPlanHistory('LV', active)
  const sourceBatches = useMemo(() => {
    if (!data) return undefined
    const batches = [...data.batches]
    for (const record of latest?.rows ?? []) {
      const number = record.batch.normalize('NFKC').trim().toUpperCase()
      if (record.section === 'summary' && /^LV-\d{3,6}$/.test(number) && !findStatinBatch(batches, number)) {
        batches.push({ batch_no: number, members: [], actual: null })
      }
    }
    return batches
  }, [data, latest])
  const comparisonData = useMemo(() => {
    if (!comparison || !sourceBatches) return null
    const expanded = new Map(sourceBatches.map(batch => [batch.batch_no, batch]))
    for (const batch of sourceBatches) {
      for (const member of batch.members) {
        if (expanded.has(member.batch_no) || findStatinBatch(sourceBatches, member.batch_no) !== batch) continue
        expanded.set(member.batch_no, { batch_no: member.batch_no, members: [member], actual: member.actual })
      }
    }
    // Historical measurements may outlive the latest schedule or summary row.
    for (const record of latest?.rows ?? []) {
      const number = record.batch.normalize('NFKC').trim().toUpperCase()
      if (expanded.has(number) || !/^LV-\d{3,6}$/.test(number)) continue
      if (lvProcessSheets.some(sheet => sheet.key === record.section)) {
        expanded.set(number, { batch_no: number, members: [], actual: null })
      }
    }
    const choices = Array.from(expanded.values())
    // Re-index after splitting the selection so a member never supplies its parent's readings or equipment.
    const rows = indexLvWorkbookRows(choices, latest)
    return { rows, choices }
  }, [comparison, sourceBatches, latest])
  const currentBatch = sourceBatches && active ? findStatinBatch(sourceBatches, active) : undefined
  const historicBatch = currentBatch?.members.length ? undefined : history.batch
  const selected = historicBatch ?? currentBatch
  const latestRows = useMemo(() => indexLvWorkbookRows(sourceBatches ?? [], latest), [latest, sourceBatches])
  const measured = useMemo(() => new Map([...latestRows].map(([batchNo, rows]) => [batchNo, lvWorkbookActuals(rows)])), [latestRows])
  const selectedRows = useMemo(() => {
    if (!historicBatch && snapshot === latest) return latestRows
    return indexLvWorkbookRows(historicBatch ? [...(sourceBatches ?? []), historicBatch] : sourceBatches ?? [], snapshot)
  }, [historicBatch, latest, latestRows, snapshot, sourceBatches])
  const detailRows = selected ? selectedRows.get(selected.batch_no) ?? [] : []
  const details = lvWorkbookActuals(detailRows)
  const detailYields = selected ? lvBatchYields(selected, details) : undefined
  const sheetCount = (batchNo: string) => new Set((latestRows.get(batchNo) ?? []).map(row => row.section)).size
  const summaryCounts = new Map<string, number>()
  for (const row of latest?.rows ?? []) {
    if (row.section !== 'summary') continue
    const key = row.batch.normalize('NFKC').trim().toUpperCase()
    summaryCounts.set(key, (summaryCounts.get(key) ?? 0) + 1)
  }
  const reviewOf = (batch: MvFermentationBatch) => (summaryCounts.get(batch.batch_no) ?? 0) > 1 ? 'review' : lvDataStatus(batch, measured.get(batch.batch_no) ?? [], sheetCount(batch.batch_no))
  const selectedMeasurement = lvProcessSheets.find(sheet => sheet.key === measurement) ?? lvProcessSheets[0]
  const statusCounts = { linked: 0, review: 0, empty: 0 }
  for (const batch of sourceBatches ?? []) statusCounts[reviewOf(batch)]++
  const hasSourceActual = (batchNo: string) => !!measured.get(batchNo)?.length
  const hasActual = (batch: MvFermentationBatch) => hasSourceActual(batch.batch_no) || hasMvMeasurement(batch)
  const batches = filterMvBatches(sourceBatches ?? [], 'all', query).filter(batch =>
    (filter === 'all' || hasActual(batch) === (filter === 'actual')) &&
    (reviewStatus === 'all' || reviewOf(batch) === reviewStatus),
  ).sort((left, right) => {
    const date = (batch: MvFermentationBatch) => mvDischargeDate(batch) ?? (measured.get(batch.batch_no) ?? [])
      .flatMap(row => row.dischargeDate ? [row.dischargeDate] : []).sort().at(-1) ??
      batch.members[0]?.planned_discharge_date ?? batch.members[0]?.planned_inoculation_date ?? ''
    return date(right).localeCompare(date(left)) || right.batch_no.localeCompare(left.batch_no, 'zh-CN', { numeric: true })
  })
  const columns: ColumnsType<MvFermentationBatch> = [
    { title: '批号', dataIndex: 'batch_no', width: 155, render: (value: string) => (
      <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setActive(value)}>{value}</Button>
    ) },
    { title: '计划罐号', key: 'tank', render: (_, batch) => uniqueMvValues(batch.members.map(member => member.fermenter)) },
    { title: '飞书实绩罐号', key: 'feishu-tank', width: 125, render: (_, batch) => {
      const actual = measured.get(batch.batch_no) ?? []
      return <Space wrap size={6}>
        {uniqueMvValues(actual.flatMap(row => row.tanks))}
        {actual.some(row => lvTankNeedsReview(batch, row)) && <ReviewTag status="review" />}
      </Space>
    } },
    { title: '计划放罐日期', key: 'plan', render: (_, batch) => uniqueMvValues(batch.members.map(member => member.planned_discharge_date)) },
    { title: '实际放罐日期', key: 'actual', render: (_, batch) => dischargeDates(batch, measured.get(batch.batch_no) ?? []) },
    { title: '实际罐产（kg）', key: 'yield', render: (_, batch) => {
      const { total, members } = lvBatchYields(batch, measured.get(batch.batch_no) ?? [])
      return total ?? (members.size ? '见子批' : '—')
    } },
    { title: '实绩状态', key: 'status', render: (_, batch) => hasSourceActual(batch.batch_no) ? '已有飞书实绩'
      : hasActual(batch) ? '已有实绩' : '待录实绩' },
    { title: '关联工作表', key: 'coverage', width: 108, render: (_, batch) => latest?.version
      ? `${sheetCount(batch.batch_no)}/${lvSheetCount}` : '—' },
    { title: '最近更新', key: 'updated', width: 154, render: (_, batch) => statinTimeLabel(
      (latestRows.get(batch.batch_no) ?? []).flatMap(row => {
        const value = latest?.batch_updated_at?.[row.batch]
        return value ? [value] : []
      }).sort().at(-1),
    ) },
    { title: '数据状态', key: 'quality', width: 130, render: (_, batch) => latest?.version
      ? <ReviewTag status={reviewOf(batch)} /> : '—' },
  ]

  function renderSheet(sheet: typeof selectedMeasurement, batchNo: string, chart = false) {
    const meta = snapshot?.sheets?.find(item => item.section === sheet.key)
    if (!meta) return <Empty description={snapshot?.version ? '当前同步版本未包含此工作表' : '等待同步飞书工作表'} />
    if (!detailRows.some(row => row.section === sheet.key)) return <Empty description="本批没有匹配的源表记录" />
    return <StatinSheetPanel key={`${sheet.key}:${snapshot?.version}`} sheet={lvSheetTemplate(sheet, meta)}
      rows={detailRows} snapshot={snapshot} fallback={{ A: batchNo }} chart={chart} />
  }

  return (
    <div className="p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Typography.Title level={4}>洛伐他汀发酵批次</Typography.Title>
        <Space wrap>
          <Button onClick={() => setComparison(active ? [active] : [])}>批次对比</Button>
          <Fa450SourceControls managed label="LV" operations={workbookOperations} canSync={canSync}
            snapshot={snapshot} onChange={acceptSnapshot} />
        </Space>
      </div>
      {sourceError && <Typography.Text type="secondary" role="status">飞书数据来源读取失败，可在 LV 数据来源中重试。</Typography.Text>}
      {data?.archive_name && <Typography.Paragraph type="secondary">排产档案 · {data.archive_name}</Typography.Paragraph>}
      <Card size="small">
        {latest?.version && <div className="mb-4 flex flex-wrap items-center gap-2">
          <Button size="small" type={reviewStatus === 'all' ? 'primary' : 'default'}
            onClick={() => { setPage(1); setReviewStatus('all'); setFilter('all'); setQuery('') }}>批次总数 {sourceBatches?.length ?? 0}</Button>
          {lvDataStatuses.map(status => <Button key={status} size="small" type={reviewStatus === status ? 'primary' : 'default'}
            onClick={() => { setPage(1); setReviewStatus(status); setFilter('all'); setQuery('') }}>
            {reviewLabels[status]} {statusCounts[status]}
          </Button>)}
        </div>}
        <StatinBatchSearch query={query} onQuery={value => { setPage(1); setQuery(value) }} filter={filter} onFilter={value => { setPage(1); setFilter(value) }}>
          {latest?.version && <Select<LvDataStatus | 'all'> aria-label="数据状态" style={{ width: 158 }} value={reviewStatus}
            onChange={value => { setPage(1); setReviewStatus(value); if (value !== 'all') setFilter('all') }} options={[
              { value: 'all', label: '全部数据状态' },
              ...lvDataStatuses.map(status => ({ value: status, label: reviewLabels[status] })),
            ]} />}
        </StatinBatchSearch>
        <Table rowKey="batch_no" size="small" loading={!data && !error} dataSource={batches} columns={columns}
          scroll={{ x: 1120 }} pagination={{ current: page, pageSize: size, onChange: (next, count) => { setPage(next); setSize(count) }, showSizeChanger: true, showTotal: total => `共 ${total} 批` }}
          locale={{ emptyText: error ? <Empty description={error}><Button onClick={() => { setError(''); setAttempt(value => value + 1) }}>重新加载</Button></Empty>
            : query || filter !== 'all' || reviewStatus !== 'all' ? '未找到符合条件的批次' : '暂无发酵批次' }} />
      </Card>
      {active && data && !selected && (history.loading ? <Spin aria-label="正在查找历史批次" /> : (
        <Space>
          <Typography.Text type="secondary" role="status">
            {history.failed ? '历史批次加载失败' : `未找到批号 ${active}，可在列表重新查询。`}
          </Typography.Text>
          {history.failed && <Button size="small" onClick={history.retry}>重新加载</Button>}
        </Space>
      ))}
      {comparison && comparisonData && <BatchProcessComparison snapshot={latest} rows={comparisonData.rows} selected={comparison} onClose={() => {
          fields?.save('numbers', undefined, true)
          setComparison(null)
        }}
        batches={comparisonData.choices.map(batch => {
          const sourceRows = comparisonData.rows.get(batch.batch_no) ?? []
          const rows = lvWorkbookActuals(sourceRows)
          return { number: batch.batch_no, tanks: [...new Set(rows.flatMap(row => row.tanks))],
            date: mvDischargeDate(batch) ?? rows[0]?.dischargeDate, yieldKg: lvBatchYields(batch, rows).total,
            review: (summaryCounts.get(batch.batch_no) ?? 0) > 1 || lvDataStatus(batch, rows, sourceRows.length) === 'review' }
        })} />}
      <StatinBatchDrawer productName="洛伐他汀" batch={selected ?? null} history={history} onClose={() => setActive(undefined)}
        onCompare={batch => { setActive(undefined); setComparison([batch]) }}
        memberYields={detailYields?.members}
        actualItems={selected ? [
          { key: 'tank', label: '飞书实绩罐号', children: <Space size={6} wrap>
            {uniqueMvValues(details.flatMap(row => row.tanks))}
            {details.some(row => lvTankNeedsReview(selected, row)) && <ReviewTag status="review" />}
          </Space> },
          { key: 'entry', label: '实际进罐日期', children: selected.actual?.inoculated_at?.slice(0, 10)
            ?? uniqueMvValues(details.map(row => row.entryDate)) },
          { key: 'discharge', label: '实际放罐日期', children: dischargeDates(selected, details) },
          { key: 'discharge_time', label: '实际放罐时刻', children: statinTimeLabel(selected.actual?.dumped_at) },
          { key: 'yield', label: selected.members.length > 1 ? '合并批实测总量（kg）' : '实际罐产（kg）',
            children: detailYields?.total ?? '—' },
        ] : []}
        tabs={selected ? [
          { key: 'summary', label: '基础数据', children: <StatinSheetPanel key={snapshot?.version} sheet={lvSummary}
            rows={detailRows} snapshot={snapshot} fallback={{ A: selected.batch_no }} /> },
          ...lvSupportingSheets.map(sheet => ({
            key: sheet.key, label: sheet.name, children: renderSheet(sheet, selected.batch_no),
          })),
          { key: 'measurements', label: '过程记录', children: <Space orientation="vertical" size={12} style={{ width: '100%' }}>
            <div className="overflow-x-auto">
              <Segmented aria-label="过程指标" value={measurement} onChange={setMeasurement}
                options={lvProcessSheets.map(sheet => ({ value: sheet.key, label: sheet.name }))} />
            </div>
            {renderSheet(selectedMeasurement, selected.batch_no, true)}
          </Space> },
        ] : []} />
    </div>
  )
}
