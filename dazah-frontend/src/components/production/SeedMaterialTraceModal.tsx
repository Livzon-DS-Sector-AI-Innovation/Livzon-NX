'use client'

import { useViewFields, useSaveField, view } from '@/components/shared/PageViewState'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { useRef, useState, useEffect, useCallback } from 'react'
import { Button, Empty, Input, Modal, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import Link from 'next/link'
import { getSeedMaterialTrace } from '@/actions/seed-culture'
import type { components } from '@/types/generated/schema'

type TraceItem = components['schemas']['SeedMaterialTraceItem']

const STATUSES = {
  linked: { text: '已关联', color: 'success' },
  date_conflict: { text: '日期待核对', color: 'warning' },
  date_unknown: { text: '日期待补全', color: 'warning' },
  unlinked: { text: '未找到发酵批', color: 'default' },
  ambiguous: { text: '同号多条，待核对', color: 'warning' },
  restricted: { text: '无下游查询权限', color: 'default' },
} satisfies Record<TraceItem['status'], { text: string; color: string }>

const columns: ColumnsType<TraceItem> = [
  { title: '命中原料', dataIndex: 'materials', width: 168, render: (materials: TraceItem['materials']) => materials.join('、') },
  { title: '摇瓶批号', dataIndex: 'seed_batch_no', width: 135 },
  { title: '配制日期', dataIndex: 'prepare_date', width: 110, render: (date: TraceItem['prepare_date']) => date ?? '—' },
  { title: '发酵批号', dataIndex: 'fermentation_batch_no', width: 135, render: (batch: TraceItem['fermentation_batch_no']) => batch ?? '—' },
  { title: '接罐日期', dataIndex: 'received_date', width: 110, render: (date: TraceItem['received_date']) => date ?? '—' },
  {
    title: '追溯状态',
    width: 156,
    render: (_, row) => <Tag color={STATUSES[row.status].color}>{STATUSES[row.status].text}</Tag>,
  },
  {
    title: '下游',
    width: 128,
    render: (_, { fermentation_batch_no: batch }) => {
      if (!batch) return '—'
      const params = new URLSearchParams({ stage: 'fermentation', batch_no: batch })
      return (
        <Link href={`/production/batches/workshop/201-3/traceability?${params}`}>
          查看批次链路
        </Link>
      )
    },
  },
]

export default function SeedMaterialTraceModal({ onClose }: { onClose: () => void }) {
  const fields = useViewFields()
  const [initial] = useState(() => ({
    lot: fields?.get('lot')?.slice(0, 128) ?? '',
    page: view.page.read(fields?.get('lotPage') ?? '') ?? 1,
  }))
  const [lotNo, setLotNo] = useState(initial.lot)
  const [result, setResult] = useState<{ lotNo: string; items: TraceItem[]; total: number; page: number }>()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const request = useRef(0)

  const search = useCallback(async (value: string, page = 1) => {
    const input = value.trim()
    if (!input) return
    const id = ++request.current
    setLoading(true)
    setError('')
    try {
      const response = await getSeedMaterialTrace(input, page)
      if (request.current !== id) return
      if (response.code !== 200) {
        setResult(undefined)
        setError(response.code === 403 ? '暂无原料批号追溯的查询权限' : '查询失败，请重试')
        return
      }
      setResult({ lotNo: input, items: response.data, total: response.meta?.total ?? 0, page })
    } catch {
      if (request.current === id) {
        setResult(undefined)
        setError('查询失败，请重试')
      }
    } finally {
      if (request.current === id) setLoading(false)
    }
  }, [])
  useSaveField('lot', result?.lotNo || initial.lot || undefined)
  useSaveField('lotPage', String(result?.page ?? initial.page))
  useEffect(() => {
    if (initial.lot) void Promise.resolve().then(() => search(initial.lot, initial.page))
  }, [initial, search])

  return (
    <Modal title="多拉菌素 · 原料批号追溯" open onCancel={onClose} footer={null} width={1040}>
      <Space wrap style={{ marginBlock: '8px 16px' }}>
        <Input
          aria-label="原料批号"
          placeholder="输入完整原料批号"
          style={{ width: 228 }}
          maxLength={128}
          allowClear
          value={lotNo}
          onChange={(event) => setLotNo(event.target.value)}
          onPressEnter={() => void search(lotNo)}
        />
        <Button type="primary" onClick={() => void search(lotNo)} disabled={!lotNo.trim()} loading={loading}>
          查询
        </Button>
      </Space>
      {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
      {result && (
        <>
          <Typography.Paragraph type="secondary">
            原料批号 {result.lotNo} · {result.total} 条摇瓶记录
          </Typography.Paragraph>
          <Table
            rowKey="seed_record_id"
            size="small"
            columns={columns}
            dataSource={result.items}
            loading={loading}
            scroll={{ x: 942 }}
            locale={{ emptyText: <Empty description="未找到登记了该原料批号的摇瓶记录" /> }}
            pagination={{
              current: result.page,
              pageSize: 20,
              total: result.total,
              showSizeChanger: false,
              onChange: (page) => void search(result.lotNo, page),
            }}
          />
        </>
      )}
    </Modal>
  )
}
