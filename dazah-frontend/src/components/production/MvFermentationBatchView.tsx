'use client'

import { useViewState, useSaveField, view } from '@/components/shared/PageViewState'
import { useEffect, useMemo, useState } from 'react'
import { Button, Card, Segmented, Select, Space, Spin, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { getMvFermentationDetails, getMvWorkbookSnapshot, setMvWorkbookSchedule, syncMvWorkbook, updateMvIntegrity } from '@/actions/production'
import PlatformNotice from '@/components/shared/PlatformNotice'
import Fa450SourceControls from './Fa450SourceControls'
import { StatinBatchDrawer, StatinBatchSearch, statinTimeLabel as timeLabel, type StatinActualFilter } from './StatinBatchLayout'
import { useStatinPlanHistory } from './StatinPlanHistory'
import StatinSheetPanel from './StatinSheetPanel'
import { PRODUCTION_PAGE_KEYS, useProductionPermissions } from './useProductionPermissions'
import type { Fa450Snapshot, Fa450SourceRow } from '@/lib/fa450-source'
import { makeMvReview, reviewLabels, type ReviewStatus, type MvRules } from '@/lib/mv-integrity'
import { compareMvVersions } from '@/lib/mv-version-diff'
import { MvReviewDrawer, MvRulesModal, MvUnmatchedDrawer, ReviewTag } from './MvIntegrityPanels'
import { MV_FERMENTATION_TEMPLATE } from '@/lib/mv-fermentation-template'
import { findStatinBatch, statinTankUsage } from '@/lib/statin-batches'
import {
  filterMvBatches,
  hasMvMeasurement,
  mvDischargeDate,
  uniqueMvValues,
  type MvFermentationBatch,
  type MvFermentationDetails,
} from '@/lib/mv-fermentation-detail'

const measurements = MV_FERMENTATION_TEMPLATE.slice(3)
const primarySheets = MV_FERMENTATION_TEMPLATE.slice(0, 3)
const workbookOperations = { read: getMvWorkbookSnapshot, sync: syncMvWorkbook, schedule: setMvWorkbookSchedule }

function MvBatchDrawer({ batch, onClose, snapshot, matchedRows, history }: {
  batch: MvFermentationBatch | null
  onClose: () => void
  snapshot: Fa450Snapshot | null
  matchedRows: Fa450SourceRow[]
  history: ReturnType<typeof useStatinPlanHistory>
}) {
  const [measurement, setMeasurement] = useState<string>(measurements[0].key)
  const actual = batch?.actual
  const tankUsage = batch && statinTankUsage(batch, matchedRows)
  const templateValues = { A: batch?.batch_no, AQ: batch ? mvDischargeDate(batch) : undefined, BF: actual?.remark || undefined }
  const selectedMeasurement = measurements.find(sheet => sheet.key === measurement) ?? measurements[0]

  return <StatinBatchDrawer productName="美伐他汀" batch={batch} onClose={onClose} history={history}
    actualItems={[
      { key: 'actual_tank', label: '飞书实绩罐号', children: (
        <Space size={6} wrap>
          {uniqueMvValues(tankUsage?.actual ?? [])}
          {tankUsage?.needsReview && <ReviewTag status="review" />}
        </Space>
      ) },
      { key: 'inoculated', label: '实际移种时刻', children: timeLabel(actual?.inoculated_at) },
      { key: 'dump_date', label: '实际放罐日期', children: batch ? mvDischargeDate(batch) ?? '—' : '—' },
      { key: 'dumped', label: '实际放罐时刻', children: timeLabel(actual?.dumped_at) },
      { key: 'yield', label: (batch?.members.length ?? 0) > 1 ? '合并批实测总量（kg）' : '实际罐产（kg）',
        children: actual?.yield_kg ?? '—' },
    ]}
    tabs={batch ? [
      ...primarySheets.map(sheet => ({
        key: sheet.key,
        label: sheet.name,
        children: <StatinSheetPanel key={`${sheet.key}:${snapshot?.version}`} sheet={sheet}
          rows={matchedRows} snapshot={snapshot} fallback={sheet.key === 'summary' ? templateValues : { A: batch.batch_no }} />,
      })),
      {
        key: 'measurements',
        label: '过程记录',
        children: <Space orientation="vertical" size={12} style={{ width: '100%' }}>
          <div className="overflow-x-auto">
            <Segmented aria-label="过程指标" value={measurement}
              options={measurements.map(sheet => ({ value: sheet.key, label: sheet.name }))}
              onChange={setMeasurement} />
          </div>
          <StatinSheetPanel key={`${selectedMeasurement.key}:${snapshot?.version}`} sheet={selectedMeasurement}
            rows={matchedRows} snapshot={snapshot} fallback={{ A: batch.batch_no }} chart />
        </Space>,
      },
    ] : []} />
}

export default function MvFermentationBatchView({ requestedBatch }: { requestedBatch?: string } = {}) {
  const { canSync } = useProductionPermissions(PRODUCTION_PAGE_KEYS.overview)
  const [data, setData] = useState<MvFermentationDetails>()
  const [snapshot, setSnapshot] = useState<Fa450Snapshot | null>(null)
  const [latest, setLatest] = useState<Fa450Snapshot | null>(null)
  const [reviewStatus, setReviewStatus] = useViewState<ReviewStatus | undefined>('review', undefined, view.choice(['linked', 'waiting', 'missing', 'review', 'empty', 'unavailable']))
  const [reviewBatch, setReviewBatch] = useState<string>()
  const [panel, setPanel] = useState<'rules' | 'unmatched'>()
  const [saveBusy, setSaveBusy] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [previous, setPrevious] = useState<{ version: string; data?: Fa450Snapshot; failed?: boolean }>()
  const [retry, setRetry] = useState(0)

  function acceptSnapshot(next: Fa450Snapshot) {
    setSnapshot(next)
    if (!next.version || next.version === next.versions?.[0]?.version || !next.versions?.length) setLatest(next)
  }

  async function saveIntegrity(request: { action: 'integrity_rules'; rules: MvRules } |
    { action: 'integrity_link'; source_batch: string; system_batch: string | null }) {
    if (!canSync || !latest?.version || latest.integrity_revision == null || saveBusy) return
    setSaveBusy(true)
    setSaveError('')
    try {
      const response = await updateMvIntegrity({ ...request, version: latest.version, revision: latest.integrity_revision })
      if (response.code !== 200 || !response.data) {
        setSaveError(response.message || '保存失败，请刷新数据后重试')
        if (response.code === 409) {
          const refreshed = await getMvWorkbookSnapshot()
          if (refreshed.code === 200 && refreshed.data) acceptSnapshot(refreshed.data)
        }
        return
      }
      acceptSnapshot(response.data)
      if (request.action === 'integrity_rules') setPanel(undefined)
    } catch {
      setSaveError('保存失败，请检查连接后重试')
    } finally {
      setSaveBusy(false)
    }
  }

  function openPanel(next: 'rules' | 'unmatched') {
    setSaveError('')
    setPanel(next)
  }
  const [sourceError, setSourceError] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [page, setPage] = useViewState<number>('batchPage', 1, view.page)
  const [size, setSize] = useViewState<number>('batchSize', 20, view.size)
  const [query, setQuery] = useViewState<string>('batchSearch', '', view.text)
  const [filter, setFilter] = useViewState<StatinActualFilter | undefined>('actual', undefined, view.choice(['actual', 'planned', 'all']))
  const [active, setActive] = useState(requestedBatch)
  useSaveField('batch', active, true)

  useEffect(() => {
    let current = true
    getMvFermentationDetails().then(result => {
      if (!current) return
      if (result.code === 200 && result.data) setData(result.data)
      else setError(result.message || '美伐他汀发酵批次加载失败')
    }).catch(() => {
      if (current) setError('美伐他汀发酵批次加载失败')
    }).finally(() => {
      if (current) setLoading(false)
    })
    return () => { current = false }
  }, [])

  useEffect(() => {
    let current = true
    getMvWorkbookSnapshot().then(result => {
      if (!current) return
      if (result.code === 200 && result.data) {
        setSnapshot(result.data)
        setLatest(result.data)
      }
      else setSourceError(true)
    }).catch(() => {
      if (current) setSourceError(true)
    })
    return () => { current = false }
  }, [])

  const priorVersion = latest?.versions?.[1]?.version
  useEffect(() => {
    if (!priorVersion || !reviewBatch) return
    let current = true
    getMvWorkbookSnapshot(priorVersion).then(result => {
      if (!current) return
      setPrevious(result.code === 200 && result.data?.version === priorVersion
        ? { version: priorVersion, data: result.data } : { version: priorVersion, failed: true })
    }).catch(() => { if (current) setPrevious({ version: priorVersion, failed: true }) })
    return () => { current = false }
  }, [priorVersion, reviewBatch, retry])

  const source = data?.batches
  const history = useStatinPlanHistory('MV', active)
  const currentBatch = active && source ? findStatinBatch(source, active) : undefined
  const historicalBatch = currentBatch ? undefined : history.batch
  const activeBatch = currentBatch ?? historicalBatch
  const review = useMemo(() => makeMvReview(source ?? [], latest), [source, latest])
  const detailReview = useMemo(() => {
    if (historicalBatch) return makeMvReview([...(source ?? []), historicalBatch], snapshot)
    return snapshot === latest ? review : makeMvReview(source ?? [], snapshot)
  }, [historicalBatch, source, latest, snapshot, review])
  const differences = useMemo(() => latest && previous?.data && previous.version === priorVersion
    ? compareMvVersions(previous.data, latest).changes : [], [latest, previous, priorVersion])
  const currentReview = reviewBatch ? review.batches.get(reviewBatch) : undefined
  const statusGroups = Object.keys(reviewLabels) as ReviewStatus[]
  const statusCounts = new Map<ReviewStatus, number>()
  for (const item of review.batches.values()) statusCounts.set(item.status, (statusCounts.get(item.status) ?? 0) + 1)
  const effectiveFilter = filter ?? (requestedBatch || !source?.some(hasMvMeasurement) ? 'all' : 'actual')
  const batches = filterMvBatches(source ?? [], effectiveFilter, query).filter(
    batch => !reviewStatus || review.batches.get(batch.batch_no)?.status === reviewStatus,
  ).sort((a, b) => {
    const orderDate = (batch: MvFermentationBatch) => mvDischargeDate(batch) ??
      batch.members[0]?.planned_discharge_date ?? batch.members[0]?.planned_inoculation_date ?? ''
    return orderDate(b).localeCompare(orderDate(a)) || b.batch_no.localeCompare(a.batch_no, 'zh-CN', { numeric: true })
  })
  const columns: ColumnsType<MvFermentationBatch> = [
    { title: '批号', dataIndex: 'batch_no', width: 155, render: (value: string) => (
      <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setActive(value)}>{value}</Button>
    ) },
    { title: '计划罐号', key: 'tank', render: (_, batch) => uniqueMvValues(batch.members.map(member => member.fermenter)) },
    { title: '飞书实绩罐号', key: 'actual_tank', width: 125, render: (_, batch) => {
      const usage = statinTankUsage(batch, review.batches.get(batch.batch_no)?.rows)
      return <Space size={6} wrap>{uniqueMvValues(usage.actual)}
        {usage.needsReview && <ReviewTag status="review" />}
      </Space>
    } },
    { title: '计划放罐日期', key: 'plan', render: (_, batch) => uniqueMvValues(batch.members.map(member => member.planned_discharge_date)) },
    { title: '实际放罐日期', key: 'dump', render: (_, batch) => mvDischargeDate(batch) ?? '—' },
    { title: '实际罐产（kg）', key: 'yield', render: (_, batch) => batch.actual?.yield_kg ?? '—' },
    { title: '实绩状态', key: 'status', render: (_, batch) => hasMvMeasurement(batch) ? '已有实绩' : '待录实绩' },
    { title: '关联工作表', width: 108, key: 'coverage', render: (_, batch) => latest?.version
      ? (review.batches.get(batch.batch_no)?.coverage ?? 0) + '/' + MV_FERMENTATION_TEMPLATE.length : '—' },
    { title: '最近更新', width: 154, key: 'updated', render: (_, batch) => timeLabel(review.batches.get(batch.batch_no)?.updatedAt) },
    { title: '数据状态', width: 130, key: 'quality', render: (_, batch) => {
      const assessment = review.batches.get(batch.batch_no)
      return assessment ? <Button size="small" type="text" onClick={() => setReviewBatch(batch.batch_no)}>
        <ReviewTag status={assessment.status} />
      </Button> : '—'
    } },
  ]

  return (
    <div className="p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Typography.Title level={4}>美伐他汀发酵批次</Typography.Title>
        <Fa450SourceControls managed label="MV" operations={workbookOperations} canSync={canSync} snapshot={snapshot} onChange={acceptSnapshot} />
      </div>
      {snapshot?.sync_runs?.[0]?.outcome === 'failed' && <PlatformNotice type="warning" showRulesLink={false}
        title={`最近一次同步失败，仍展示上次成功的数据。${snapshot.sync_runs[0].error ?? '请查看同步日志'}`} />}
      {sourceError && !snapshot && <PlatformNotice type="warning" title="MV 飞书实测快照加载失败" showRulesLink={false} />}
      {data?.archive_name && <Typography.Paragraph type="secondary">排产档案 · {data.archive_name}</Typography.Paragraph>}
      {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
      <Card size="small">
        {latest?.version && <div className="mb-4 flex flex-wrap items-center gap-2">
          <Button size="small" type={!reviewStatus ? 'primary' : 'default'} onClick={() => { setPage(1); setReviewStatus(undefined); setFilter('all'); setQuery('') }}>
            批次总数 {source?.length ?? 0}
          </Button>
          {statusGroups.filter(status => status !== 'unavailable').map(status => (
            <Button key={status} size="small" type={reviewStatus === status ? 'primary' : 'default'}
              onClick={() => { setPage(1); setReviewStatus(status); setFilter('all'); setQuery('') }}>
              {reviewLabels[status]} {statusCounts.get(status) ?? 0}
            </Button>
          ))}
        </div>}
        <StatinBatchSearch query={query} onQuery={value => { setPage(1); setQuery(value) }} filter={effectiveFilter} onFilter={value => { setPage(1); setFilter(value) }}>
          {latest?.version && <>
            <Select<ReviewStatus | 'all'> aria-label="数据状态" style={{ width: 158 }} value={reviewStatus ?? 'all'} onChange={value => {
              setPage(1)
              setReviewStatus(value === 'all' ? undefined : value)
              if (value !== 'all') setFilter('all')
            }} options={[{ value: 'all', label: '全部数据状态' }, ...statusGroups.filter(s => s !== 'unavailable').map(status => ({ value: status, label: reviewLabels[status] }))]} />
            {source && <Button onClick={() => openPanel('unmatched')}>未匹配批号（{review.unmatched.size}）</Button>}
            {canSync && latest.integrity_revision != null && <Button onClick={() => openPanel('rules')}>核对规则</Button>}
          </>}
        </StatinBatchSearch>
        <Table
          rowKey="batch_no"
          size="small"
          loading={loading}
          dataSource={batches}
          columns={columns}
          scroll={{ x: 1120 }}
          pagination={{ current: page, pageSize: size, onChange: (next, count) => { setPage(next); setSize(count) }, showSizeChanger: true, showTotal: total => `共 ${total} 批` }}
        />
      </Card>
      {active && source && !activeBatch && (history.loading ? <Spin aria-label="正在查找历史批次" /> : (
        <Space>
          <Typography.Text type="secondary" role="status">
            {history.failed ? '历史批次加载失败' : `未找到批号 ${active}，可在列表重新查询。`}
          </Typography.Text>
          {history.failed && <Button size="small" onClick={history.retry}>重新加载</Button>}
        </Space>
      ))}
      <MvBatchDrawer key={activeBatch?.batch_no ?? ''} batch={activeBatch ?? null} snapshot={snapshot}
        history={history}
        matchedRows={activeBatch ? detailReview.batches.get(activeBatch.batch_no)?.rows ?? [] : []}
        onClose={() => setActive(undefined)} />
      {reviewBatch && currentReview && <MvReviewDrawer batch={reviewBatch} review={currentReview} snapshot={latest}
        changes={differences} comparing={!!priorVersion && previous?.version !== priorVersion}
        diffError={!!previous?.failed && previous.version === priorVersion}
        onRetry={() => { setPrevious(undefined); setRetry(count => count + 1) }}
        onClose={() => setReviewBatch(undefined)} onDetails={() => { setActive(reviewBatch); setReviewBatch(undefined) }} />}
      {panel === 'rules' && latest && <MvRulesModal initial={latest.integrity_rules ?? { delay_days: 0, sheets: {} }}
        saving={saveBusy} error={saveError} close={() => { if (!saveBusy) setPanel(undefined) }}
        save={rules => void saveIntegrity({ action: 'integrity_rules', rules })} />}
      {panel === 'unmatched' && latest && <MvUnmatchedDrawer snapshot={latest} unmatched={review.unmatched} batches={source ?? []}
        canSync={canSync && latest.integrity_revision != null} saving={saveBusy} error={saveError}
        close={() => { if (!saveBusy) setPanel(undefined) }}
        save={(source_batch, system_batch) => void saveIntegrity({ action: 'integrity_link', source_batch, system_batch })} />}
    </div>
  )
}
