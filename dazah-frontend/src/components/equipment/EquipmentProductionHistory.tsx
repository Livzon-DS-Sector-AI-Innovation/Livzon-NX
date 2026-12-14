'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { Button, DatePicker, Drawer, Empty, Radio, Select, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { getLvWorkbookSnapshot, getMvWorkbookSnapshot, getStatinFermentationDetails } from '@/actions/production'
import { normalizeFa450Batch } from '@/lib/fa450-source'
import { canViewWorkshopFermentation, WORKSHOP_STATINS } from '@/lib/production-workbench'
import { STATIN_PRODUCTS, statinBatchHref, type StatinProduct } from '@/lib/statin-batches'
import { useAuthStore } from '@/stores/auth'
import { equipmentHistoryEntries, filterHistoryEntries, type DateRange, type HistoryEntry, type Usage } from './equipmentProductionHistoryData'

type HistoryRow = ReturnType<typeof filterHistoryEntries>[number]
type HistoryResult = { entries: HistoryEntry[]; unavailable: string[] }

async function readHistory(tank: string, canMv: boolean, canLv: boolean): Promise<HistoryResult> {
  const [mv, lv, mvSnapshot, lvSnapshot] = await Promise.allSettled([
    canMv ? getStatinFermentationDetails('MV', { include_history: true }) : null,
    canLv ? getStatinFermentationDetails('LV', { include_history: true }) : null,
    canMv ? getMvWorkbookSnapshot() : null,
    canLv ? getLvWorkbookSnapshot() : null,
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
  return { entries, unavailable }
}

const columns: ColumnsType<HistoryRow> = [
  { title: '批号', dataIndex: 'batchNo', render: (batchNo: string, row) => (
    <Link href={statinBatchHref(row.product, batchNo)}>{batchNo}</Link>
  ) },
  { title: '产品', key: 'product', render: (_, row) => STATIN_PRODUCTS[row.product] },
  { title: '相关日期', key: 'date', render: (_, { date }) => date?.start && date.end && date.start !== date.end
    ? `${date.start} 至 ${date.end}` : date?.start ?? '—' },
  { title: '设备使用', key: 'usage', render: (_, row) => (
    <Space wrap size={6}>
      {row.planned && <Tag>计划使用</Tag>}
      {row.actual && <Tag color="blue">飞书实绩</Tag>}
      {row.actual && row.needsReview && <Tag color="warning">待核对</Tag>}
    </Space>
  ) },
]

export default function EquipmentProductionHistory({ equipmentName, onClose }: {
  equipmentName: string
  onClose: () => void
}) {
  const user = useAuthStore(state => state.user)
  const canMv = canViewWorkshopFermentation(user, WORKSHOP_STATINS, 'MV')
  const canLv = canViewWorkshopFermentation(user, WORKSHOP_STATINS, 'LV')
  const tank = normalizeFa450Batch(equipmentName)
  const [usage, setUsage] = useState<Usage>('all')
  const [product, setProduct] = useState<StatinProduct | 'all'>('all')
  const [range, setRange] = useState<DateRange | null>(null)
  const [page, setPage] = useState(1)
  const [result, setResult] = useState<HistoryResult>()
  const [retry, setRetry] = useState(0)
  const canRead = canMv || canLv

  useEffect(() => {
    if (!canRead) return
    let current = true
    void readHistory(tank, canMv, canLv).then(value => {
      if (current) setResult(value)
    }).catch(() => {
      if (current) setResult({ entries: [], unavailable: ['生产履历'] })
    })
    return () => { current = false }
  }, [canRead, canMv, canLv, retry, tank])

  const entries = (result?.entries ?? []).filter(row => (row.product === 'MV' ? canMv : canLv)
    && (product === 'all' || row.product === product))
  const rows = filterHistoryEntries(entries, usage, range)
  return <Drawer open title={`${equipmentName} · 生产履历`} size="min(760px, 100vw)" onClose={onClose}>
    {!canRead ? <Empty description="当前账号没有 103 车间他汀发酵记录的查询权限" /> : (
      <>
        <Space wrap size={8} style={{ marginBottom: 12 }}>
          <DatePicker.RangePicker size="small" aria-label="生产日期范围" placeholder={['生产开始日期', '生产结束日期']}
            onChange={(_, [start, end]) => { setRange(start && end ? [start, end] : null); setPage(1) }} />
          <Select size="small" aria-label="产品" value={product} style={{ width: 104 }}
            options={[
              { value: 'all', label: '全部产品' },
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
        <Table rowKey="index" size="small" dataSource={rows} columns={columns} loading={!result} scroll={{ x: 515 }}
          pagination={{ current: page, pageSize: 20, showTotal: total => `共 ${total} 批`, onChange: setPage }}
          locale={{ emptyText: result?.unavailable.length ? '当前暂无可显示的匹配记录'
            : range || product !== 'all' || usage !== 'all' ? '当前筛选无匹配批次' : '没有匹配的生产批次' }} />
      </>
    )}
  </Drawer>
}
