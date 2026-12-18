'use client'

import { useViewState, view } from '@/components/shared/PageViewState'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import Link from 'next/link'
import { Button, DatePicker, Drawer, Empty, Radio, Select, Space, Table, Tabs, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { getEquipmentHistoryOrders, getHistoryRepairs } from '@/actions/equipment'
import { hasProductionAnomalyProduct } from '@/components/production/useProductionPermissions'
import { getQueryableEquipmentTabs, hasEquipmentWorkshopAccess } from '@/lib/equipment-page-permissions'
import type { ScheduleDailyOverview } from '@/types/production'
import { getTankBatchHistory, getLvWorkbookSnapshot, getMvWorkbookSnapshot, getStatinFermentationDetails } from '@/actions/production'
import { getFa450BatchActuals, getFa450WorkbookSnapshot } from '@/actions/fermentation'
import { fa450BatchHref, normalizeFa450Batch } from '@/lib/fa450-source'
import { canViewWorkshopFermentation, FA_FERMENTATION_PAGE_KEY, WORKSHOP_STATINS } from '@/lib/production-workbench'
import { STATIN_PRODUCTS, statinBatchHref, type StatinProduct } from '@/lib/statin-batches'
import { useAuthStore } from '@/stores/auth'
import { equipmentHistoryEntries, fa450HistoryEntries, filterHistoryEntries, type DateRange, type HistoryEntry, type Usage } from './equipmentProductionHistoryData'

type HistoryRow = ReturnType<typeof filterHistoryEntries>[number]
type HistoryResult = { entries: HistoryEntry[]; unavailable: string[]; reports: ScheduleDailyOverview[] }

async function readHistory(tank: string, canMv: boolean, canLv: boolean, historyMv: boolean, historyLv: boolean, canFa: boolean, historyFa: boolean): Promise<HistoryResult> {
  const [mv, lv, mvSnapshot, lvSnapshot, mvReport, lvReport, fa, faSnapshot, faReport] = await Promise.allSettled([
    canMv ? getStatinFermentationDetails('MV', { include_history: true }) : null,
    canLv ? getStatinFermentationDetails('LV', { include_history: true }) : null,
    canMv ? getMvWorkbookSnapshot() : null,
    canLv ? getLvWorkbookSnapshot() : null,
    historyMv ? getTankBatchHistory('MV', tank) : null,
    historyLv ? getTankBatchHistory('LV', tank) : null,
    canFa ? getFa450BatchActuals() : null,
    canFa ? getFa450WorkbookSnapshot() : null,
    historyFa ? getTankBatchHistory('FA', tank) : null,
  ])
  const entries: HistoryEntry[] = []
  const unavailable: string[] = []
  for (const [product, canRead, result, snapshot] of [['MV', canMv, mv, mvSnapshot], ['LV', canLv, lv, lvSnapshot]] as const) {
    if (!canRead) continue
    const source = snapshot.status === 'fulfilled' && snapshot.value?.code === 200 ? snapshot.value.data : null
    if (result.status === 'fulfilled' && result.value?.code === 200 && result.value.data) {
      entries.push(...equipmentHistoryEntries(product, tank, result.value.data.batches, source))
    } else unavailable.push(STATIN_PRODUCTS[product])
    if (!source) unavailable.push(`${STATIN_PRODUCTS[product]}飞书实绩`)
  }
  const reports: ScheduleDailyOverview[] = []
  if (canFa) {
    const registered = fa.status === 'fulfilled' && fa.value?.code === 200 ? fa.value.data : null
    const snapshot = faSnapshot.status === 'fulfilled' && faSnapshot.value?.code === 200 ? faSnapshot.value.data : null
    if (!registered) unavailable.push('苯丙氨酸看板')
    if (!snapshot) unavailable.push('苯丙氨酸飞书实绩')
    entries.push(...fa450HistoryEntries(tank, registered ?? [], snapshot ?? null))
    if (historyFa) {
      if (faReport.status === 'fulfilled' && faReport.value?.code === 200) {
        const report = faReport.value.data
        reports.push(report)
        for (const batch of report.batches) {
          const existing = entries.find(e => e.product === 'FA' && e.batchNo === batch.batch_no)
          if (existing) {
            if (batch.review_reason) existing.needsReview = true
            continue
          }
          const planned = batch.events.some(e => e.stage === 'dump' && e.tank_no === tank)
          const actual = batch.actual_tanks?.includes(tank)
          if ((!planned && !actual) || !batch.dumped_at) continue
          const span = { start: (batch.inoculated_at || batch.dumped_at).slice(0,10), end: batch.dumped_at.slice(0,10) }
          entries.push({
            index: 'FA:' + batch.batch_no, product: 'FA', batchNo: batch.batch_no,
            registered: true, planned: planned ? [span] : [], actual: actual ? [span] : [],
            yieldKg: batch.yield_kg, needsReview: !!batch.review_reason,
          })
        }
      } else unavailable.push('苯丙氨酸历史记录')
    }
  }
  for (const [allowed, product, response] of [[historyMv, 'MV', mvReport], [historyLv, 'LV', lvReport]] as const) {
    if (!allowed) continue
    if (response.status !== 'fulfilled' || response.value?.code !== 200) {
      unavailable.push(STATIN_PRODUCTS[product] + '历史记录')
      continue
    }
    const report = response.value.data
    reports.push(report)
    for (const b of report.batches) {
      const existing = entries.find(e => e.product === product && e.batchNo === b.batch_no)
      if (existing) {
        if (b.review_reason) existing.needsReview = true
        if (existing.actual.length && !existing.combined && b.actual_tanks?.length === 1 && b.actual_tanks[0] === tank)
          existing.yieldKg = b.yield_kg
      } else if (b.actual_tanks?.includes(tank)) {
        entries.push({
          index: product + ':' + b.batch_no, batchNo: b.batch_no, product, planned: [],
          actual: [{ start: (b.inoculated_at || b.dumped_at)?.slice(0, 10), end: (b.dumped_at || b.inoculated_at)?.slice(0, 10) }],
          yieldKg: b.actual_tanks.length === 1 && b.members.length === 1 ? b.yield_kg : undefined,
          combined: b.members.length > 1, needsReview: !!b.review_reason,
        })
      }
    }
  }
  return { entries, unavailable, reports }
}

const columns: ColumnsType<HistoryRow> = [
  { title: '批号', dataIndex: 'batchNo', render: (batchNo: string, row) => (
    <Space wrap>
      <Link href={row.product === 'FA' ? fa450BatchHref(batchNo) : statinBatchHref(row.product, batchNo)}>{batchNo}</Link>
      <Link href={'/production/anomalies?' + new URLSearchParams({ product: row.product, batch: batchNo, archive: '1' })}>档案</Link>
    </Space>
  ) },
  { title: '产品', key: 'product', render: (_, row) => row.product === 'FA' ? 'L-苯丙氨酸' : STATIN_PRODUCTS[row.product] },
  { title: '相关日期', key: 'date', render: (_, { date }) => date?.start && date.end && date.start !== date.end
    ? `${date.start} 至 ${date.end}` : date?.start ?? '—' },
  { title: '批次产量（kg）', key: 'yield', align: 'right', render: (_, row) =>
    !row.actual && !row.registered ? '—' : row.combined ? '合录未分罐' : row.yieldKg?.toLocaleString('zh-CN', { maximumFractionDigits: 10 }) ?? '—' },
  { title: '设备使用', key: 'usage', render: (_, row) => (
    <Space wrap size={6}>
      {row.planned && <Tag>{row.product === 'FA' ? '排产罐号' : '计划使用'}</Tag>}
      {row.registered && <Tag>平台登记</Tag>}
      {row.actual && <Tag color="blue">飞书实绩</Tag>}
      {(row.actual || row.registered) && row.needsReview && <Tag color="warning">待核对</Tag>}
    </Space>
  ) },
]

function Repairs({ name, range }: { name: string; range: DateRange | null }) {
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<Awaited<ReturnType<typeof getHistoryRepairs>>>()
  useEffect(() => {
    let active = true
    getHistoryRepairs(name, page, range).then(data => { if (active) setResult(data) })
      .catch(() => { if (active) setResult(null) })
    return () => { active = false }
  }, [name, page, range])
  if (result === null) return <Empty description="检修记录读取失败，请核对车间权限后重试" />
  return <Table size="small" rowKey="id" dataSource={result?.items} loading={!result}
    pagination={{ pageSize: 10, current: page, total: result?.total, showSizeChanger: false, onChange: p => { setResult(undefined); setPage(p) } }}
    columns={[
      { title: '检修日期', dataIndex: 'repaired_at', render: v => v?.slice(0, 10) ?? '—' },
      { title: '设备原文', dataIndex: 'equipment_text' },
      { title: '故障描述', dataIndex: 'fault_desc' }, { title: '检修结果', dataIndex: 'result' },
      { title: '备注', dataIndex: 'remark' },
    ]} locale={{ emptyText: '103 车间未查到设备名称完全一致的检修记录' }} />
}

function Orders({ id }: { id: string }) {
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<Awaited<ReturnType<typeof getEquipmentHistoryOrders>>>()
  useEffect(() => {
    let active = true
    getEquipmentHistoryOrders(id, page).then(data => { if (active) setResult(data) })
      .catch(() => { if (active) setResult(null) })
    return () => { active = false }
  }, [id, page])
  if (result === null) return <Empty description="检修工单读取失败，请核对车间权限后重试" />
  return <Table size="small" rowKey="id" dataSource={result?.items} loading={!result}
    pagination={{ pageSize: 10, current: page, total: result?.total, showSizeChanger: false, onChange: p => { setResult(undefined); setPage(p) } }}
    columns={[
      { title: '工单号', dataIndex: 'work_order_no' }, { title: '状态', dataIndex: 'status' },
      { title: '报修时间', dataIndex: 'reported_at', render: v => v?.slice(0, 16).replace('T', ' ') },
      { title: '故障描述', dataIndex: 'fault_description' }, { title: '检修内容', dataIndex: 'repair_detail' },
      { title: '完成时间', dataIndex: 'completed_at', render: v => v?.slice(0, 16).replace('T', ' ') ?? '—' },
    ]} locale={{ emptyText: '该设备暂无检修工单' }} />
}

export default function EquipmentProductionHistory({ equipmentName, equipmentId, onClose }: {
  equipmentId?: string
  equipmentName: string
  onClose: () => void
}) {
  const user = useAuthStore(state => state.user)
  const canMv = canViewWorkshopFermentation(user, WORKSHOP_STATINS, 'MV')
  const canLv = canViewWorkshopFermentation(user, WORKSHOP_STATINS, 'LV')
  const canFa = canViewWorkshopFermentation(user, FA_FERMENTATION_PAGE_KEY, 'FA')
  const historyFa = canFa && hasProductionAnomalyProduct(user, 'FA')
  const historyMv = canMv && hasProductionAnomalyProduct(user, 'MV')
  const historyLv = canLv && hasProductionAnomalyProduct(user, 'LV')
  const canReadOrders = getQueryableEquipmentTabs(user).some(t => t.module === 'maintenance') &&
    hasEquipmentWorkshopAccess(user, 'equipment:maintenance', '103')
  const tank = normalizeFa450Batch(equipmentName)
  const [tab, setTab] = useViewState<string>('historyTab', 'batches', view.choice([
    'batches', ...(historyLv || historyMv || historyFa ? ['anomalies'] : []),
    ...(canReadOrders ? ['repairs'] : []), ...(equipmentId && user?.role === 'admin' ? ['orders'] : []),
  ]), true)
  const [usage, setUsage] = useViewState<Usage>('usage', 'all', view.choice(['all', 'plan', 'actual']), true)
  const [product, setProduct] = useViewState<StatinProduct | 'FA' | 'all'>('historyProduct', 'all', view.choice([
    'all', ...(canFa ? ['FA' as const] : []), ...(canLv ? ['LV' as const] : []), ...(canMv ? ['MV' as const] : []),
  ]), true)
  const [range, setRange] = useViewState<DateRange | null>('historyDates', null, {
    read: raw => view.dates(raw) ? [raw.slice(0, 10), raw.slice(11)] : undefined,
    write: value => value?.join(','),
  }, true)
  const [page, setPage] = useViewState<number>('historyPage', 1, view.page, true)
  const [result, setResult] = useState<HistoryResult>()
  const [retry, setRetry] = useState(0)
  const canRead = canMv || canLv || canFa

  useEffect(() => {
    if (!canRead) return
    let current = true
    void readHistory(tank, canMv, canLv, historyMv, historyLv, canFa, historyFa).then(value => {
      if (current) setResult(value)
    }).catch(() => {
      if (current) setResult({ entries: [], unavailable: ['生产履历'], reports: [] })
    })
    return () => { current = false }
  }, [canRead, canMv, canLv, historyMv, historyLv, canFa, historyFa, retry, tank])

  const entries = (result?.entries ?? []).filter(row => (row.product === 'FA' ? canFa : row.product === 'MV' ? canMv : canLv)
    && (product === 'all' || row.product === product))
  const rows = filterHistoryEntries(entries, usage, range)
  const registeredFa = rows.filter(r => r.product === 'FA' && r.registered && r.yieldKg != null)
  const amounts = rows.flatMap(row => row.actual && !row.needsReview && row.yieldKg != null ? [row.yieldKg] : [])
  const anomalies = (result?.reports ?? []).filter(report => (report.product_code === 'FA' ? historyFa : report.product_code === 'LV' ? historyLv : historyMv)
    && (product === 'all' || report.product_code === product)).flatMap(report =>
    report.days.filter(d => !range || d.date >= range[0] && d.date <= range[1]).flatMap(d => d.anomalies.filter(a =>
      a.tank_no ? normalizeFa450Batch(a.tank_no) === tank : !!a.batch_no && rows.some(row => row.product === report.product_code && row.actual && row.batchNo === a.batch_no))))
  return <Drawer open title={`${equipmentName} · 生产履历`} size="min(1020px, 100vw)" onClose={onClose}>
    {!canRead ? <Empty description="当前账号没有 103 车间发酵记录的查询权限" /> : (
      <>
        <Space wrap size={8} style={{ marginBottom: 12 }}>
          <DatePicker.RangePicker value={range ? [dayjs(range[0]), dayjs(range[1])] : null} size="small" aria-label="生产日期范围" placeholder={['生产开始日期', '生产结束日期']}
            onChange={(_, [start, end]) => { setRange(start && end ? [start, end] : null); setPage(1) }} />
          <Select size="small" aria-label="产品" value={product} style={{ width: 104 }}
            options={[
              { value: 'all', label: '全部产品' },
              ...(canFa ? [{ value: 'FA', label: 'L-苯丙氨酸' }] : []),
              ...(canMv ? [{ value: 'MV', label: STATIN_PRODUCTS.MV }] : []),
              ...(canLv ? [{ value: 'LV', label: STATIN_PRODUCTS.LV }] : []),
            ]} onChange={value => { setProduct(value); setPage(1) }} />
          <Radio.Group size="small" aria-label="设备使用" value={usage} onChange={event => { setUsage(event.target.value); setPage(1) }}
            options={[{ label: '全部', value: 'all' }, { label: '计划使用', value: 'plan' }, { label: '飞书实绩', value: 'actual' }]} />
          {!!result?.unavailable.length && <Button size="small" onClick={() => { setResult(undefined); setRetry(value => value + 1) }}>重新加载</Button>}
        </Space>
        {!!result?.unavailable.length && <Typography.Paragraph type="warning" role="status">
          暂时无法读取{result.unavailable.join('、')}
        </Typography.Paragraph>}
        <Tabs activeKey={tab} onChange={setTab} items={[
          { key: 'batches', label: '生产批次 ' + rows.length, children: <>
            {historyFa && rows.some(r => r.product === 'FA') && <Link href={'/production/anomalies?' + new URLSearchParams({ product: 'FA', tank })}>苯丙氨酸历史与产量趋势</Link>}
            {registeredFa.length > 0 && <Typography.Paragraph>
              平台登记 {registeredFa.length} 批 · 批次产量合计 {registeredFa.reduce((s,r) => s + (r.yieldKg ?? 0), 0).toLocaleString('zh-CN', { maximumFractionDigits: 2 })} kg
            </Typography.Paragraph>}
            <Typography.Paragraph>飞书实绩 {rows.filter(r => r.actual).length} 批 · 可核算 {amounts.length} 批 · 设备实绩合计 {amounts.length ? amounts.reduce((sum, n) => sum + n, 0).toLocaleString('zh-CN') + ' kg' : '—'}</Typography.Paragraph>
            <Table rowKey="index" size="small" dataSource={rows} columns={columns} loading={!result} scroll={{ x: 515 }}
          pagination={{ current: page, pageSize: 20, showTotal: total => `共 ${total} 批`, onChange: setPage }}
          locale={{ emptyText: result?.unavailable.length ? '当前暂无可显示的匹配记录'
            : range || product !== 'all' || usage !== 'all' ? '当前筛选无匹配批次' : '没有匹配的生产批次' }} />
          </> },
          ...(historyLv || historyMv || historyFa ? [{ key: 'anomalies', label: '相关异常 ' + anomalies.length, children:
            <Table size="small" rowKey="id" dataSource={anomalies} columns={[
              { title: '发生日期', dataIndex: 'event_date' }, { title: '产品', dataIndex: 'product_code' },
              { title: '批号', dataIndex: 'batch_no' }, { title: '罐号', dataIndex: 'tank_no' },
              { title: '异常类型', dataIndex: 'anomaly_type_label' }, { title: '原因', dataIndex: 'reason' },
            ]} /> }] : []),
          ...(canReadOrders ? [{ key: 'repairs', label: '设备检修记录', children: <Repairs key={String(range)} name={equipmentName} range={range} /> }] : []),
          ...(equipmentId && user?.role === 'admin' ? [{ key: 'orders', label: '旧工单（全部日期）', children: <Orders id={equipmentId} /> }] : []),
        ]} />
      </>
    )}
  </Drawer>
}
