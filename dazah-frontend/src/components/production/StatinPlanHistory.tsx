'use client'

import { useEffect, useState } from 'react'
import { Button, Empty, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { getStatinFermentationDetails } from '@/actions/production'
import type { MvFermentationBatch } from '@/lib/mv-fermentation-detail'
import { findStatinBatch, type StatinProduct } from '@/lib/statin-batches'
import type { components } from '@/types/generated/schema'

type PlanVersion = components['schemas']['StatinPlanVersion']
type HistoryResult = { key: string; batch?: MvFermentationBatch; failed?: boolean }

export function useStatinPlanHistory(product: StatinProduct, batchNo: string | undefined) {
  const [result, setResult] = useState<HistoryResult>()
  const [attempt, setAttempt] = useState(0)
  const key = `${product}:${batchNo ?? ''}:${attempt}`

  useEffect(() => {
    if (!batchNo) return
    let current = true
    void getStatinFermentationDetails(product, { include_history: true, batch_no: batchNo }).then(response => {
      if (!current) return
      if (response.code === 200 && response.data) {
        setResult({ key, batch: findStatinBatch(response.data.batches, batchNo) })
      } else setResult({ key, failed: true })
    }).catch(() => { if (current) setResult({ key, failed: true }) })
    return () => { current = false }
  }, [batchNo, key, product])

  const resolved = result?.key === key ? result : undefined
  return {
    batch: resolved?.batch,
    failed: !!resolved?.failed,
    loading: !!batchNo && !resolved,
    retry: () => setAttempt(value => value + 1),
  }
}

function plannedStage(date: string | null, tank: string | null) {
  return [date, tank].filter(Boolean).join(' · ') || '—'
}

const columns: ColumnsType<PlanVersion> = [
  { title: '批号', dataIndex: 'batch_no' },
  { title: '归档时间', dataIndex: 'archived_at', render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm:ss') },
  { title: '排产档案', dataIndex: 'archive_name', width: 220, ellipsis: true },
  { title: '移种 / 发酵罐', key: 'fermenter', render: (_, row) => plannedStage(row.planned_inoculation_date, row.fermenter) },
  { title: '倒罐 / 目的罐', key: 'transfer', render: (_, row) => plannedStage(row.planned_transfer_date, row.transfer_tank) },
  { title: '放罐 / 放罐罐号', key: 'discharge', render: (_, row) => plannedStage(row.planned_discharge_date, row.discharge_tank) },
]

export default function StatinPlanHistory({ history }: { history: ReturnType<typeof useStatinPlanHistory> }) {
  return <section>
    <Typography.Title level={5} style={{ marginTop: 0 }}>排产档案履历</Typography.Title>
    <Table rowKey={row => `${row.archive_id}:${row.batch_no}`} size="small" columns={columns}
      loading={history.loading} dataSource={history.batch?.plan_history ?? []}
      pagination={{ defaultPageSize: 5, hideOnSinglePage: true }} scroll={{ x: 780 }}
      locale={{ emptyText: history.failed
        ? <Empty description="排产档案加载失败"><Button size="small" onClick={history.retry}>重新加载</Button></Empty>
        : '没有匹配的排产档案' }} />
  </section>
}
