'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  App, Button, DatePicker, Space, Table, Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { SyncOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  generateSeedSchedule, getSeedSchedule, type SeedScheduleTask,
} from '@/actions/seed-culture'

const { Text } = Typography

/** 已接入排产模板的品种（其他品种显示占位提示，模板接入后补充） */
export const SCHEDULE_ENABLED_PRODUCTS = ['美伐他汀']

type CalendarCell = {
  media: string[]
  transfer: string[]
  seed: { batch: string }[]
  quantities: string[]
}

/** 把任务聚合成「日 → 配/传/种子罐/接种量」的月历格子 */
function buildCalendar(tasks: SeedScheduleTask[]): Map<string, CalendarCell> {
  const calendar = new Map<string, CalendarCell>()
  for (const t of tasks) {
    const cell = calendar.get(t.task_date) ?? {
      media: [], transfer: [], seed: [], quantities: [],
    }
    if (t.task_type === 'media') cell.media.push(`配${t.batch_no}`)
    else if (t.task_type === 'transfer') cell.transfer.push(`传${t.batch_no}`)
    else if (t.task_type === 'inoculation') {
      cell.seed.push({ batch: t.batch_no })
      if (t.quantity != null) cell.quantities.push(String(t.quantity))
    }
    calendar.set(t.task_date, cell)
  }
  return calendar
}

const ROW_KINDS = [
  { day: 1, kind: 'media' as const, name: '配' },
  { day: 2, kind: 'transfer' as const, name: '传' },
  { day: 3, kind: 'seed' as const, name: '种子罐' },
  { day: 4, kind: 'qty' as const, name: '接种量' },
]

/**
 * 菌种排产视图：月历式排产表（行 = 配/传/种子罐/接种量，列 = 每月各日），
 * 与现场排产模板同版式；今天列高亮；种子罐接种格可勾选完成。
 */
export default function SeedCultureScheduleView({ productName }: { productName: string }) {
  const { message } = App.useApp()
  const [rows, setRows] = useState<SeedScheduleTask[]>([])
  const [loading, setLoading] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [month, setMonth] = useState<string>(dayjs().format('YYYY-MM'))

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await getSeedSchedule(productName)
      if (res.code === 200) setRows(res.data)
      else message.error(res.message || '清单加载失败')
    } catch {
      message.error('清单加载失败')
    } finally {
      setLoading(false)
    }
  }, [productName, message])

  useEffect(() => {
    // 未接入排产模板的品种不发请求（渲染占位提示）
    if (!SCHEDULE_ENABLED_PRODUCTS.includes(productName)) return
    void load()
  }, [load, productName])

  if (!SCHEDULE_ENABLED_PRODUCTS.includes(productName)) {
    return (
      <div style={{ padding: 24, background: '#fafafa', borderRadius: 8 }}>
        <Text type="secondary">
          {productName}的排产模板暂未接入，接入后此处显示配培养基 / 传斜面（上摇床）任务月历。
        </Text>
      </div>
    )
  }

  const handleGenerate = async () => {
    setGenerating(true)
    try {
      const res = await generateSeedSchedule(productName)
      if (res.code === 200) {
        message.success(`已生成 ${res.data?.created ?? 0} 条任务`)
        await load()
      } else {
        message.error(res.message || '生成失败')
      }
    } catch {
      message.error('生成失败')
    } finally {
      setGenerating(false)
    }
  }

  const calendar = useMemo(() => buildCalendar(rows), [rows])
  const monthStart = dayjs(`${month}-01`)
  const daysInMonth = monthStart.daysInMonth()
  const today = dayjs().format('YYYY-MM-DD')
  // 表头标题与现场排产模板同款：起止日期 + 车间产品（如 103发酵美伐计划）
  const shortName =
    productName === '美伐他汀'
      ? '美伐'
      : productName === '洛伐他汀'
        ? '洛伐'
        : productName
  const monthEnd = monthStart.endOf('month').format('YYYY年MM月DD日')
  const scheduleTitle = `${monthStart.format('YYYY年MM月DD日')}～${monthEnd}103发酵${shortName}计划`

  const dayColumns: ColumnsType<{ kind: string }> = [
    {
      title: '',
      dataIndex: 'kind',
      key: 'rowh',
      width: 60,
      fixed: 'left',
      render: (_: unknown, r: { kind: string }) => (
        <Text strong>{ROW_KINDS.find((k) => k.kind === r.kind)?.name}</Text>
      ),
    },
    ...Array.from({ length: daysInMonth }, (_, i) => {
      const day = i + 1
      const dateStr = `${month}-${String(day).padStart(2, '0')}`
      return {
        title: day,
        dataIndex: `d${day}`,
        key: `d${day}`,
        width: 76,
        onHeaderCell: () =>
          dateStr === today
            ? { style: { background: '#e6f4ff', color: '#1677ff' } }
            : {},
        render: (_: unknown, record: { kind: string }) =>
          renderCell(record.kind, day),
      }
    }),
  ]

  const rowData = ROW_KINDS.map((k) => ({ kind: k.kind, key: k.kind }))

  const renderCell = (kind: string, day: number) => {
    const dateStr = `${month}-${String(day).padStart(2, '0')}`
    const cell = calendar.get(dateStr)
    if (!cell) return null
    if (kind === 'seed') {
      return (
        <div>
          {cell.seed.map((s) => (
            <div key={s.batch}>{s.batch}</div>
          ))}
        </div>
      )
    }
    if (kind === 'qty') return cell.quantities.join('/')
    const list = kind === 'media' ? cell.media : cell.transfer
    return list.map((item, i) => <div key={`${item}-${i}`}>{item}</div>)
  }

  return (
    <div>
      <Space style={{ marginBottom: 12 }} wrap>
        <Button
          type="primary"
          icon={<SyncOutlined spin={generating} />}
          loading={generating}
          onClick={() => { void handleGenerate() }}
        >
          从排产生成
        </Button>
        <DatePicker
          picker="month" allowClear={false} style={{ width: 120 }}
          value={dayjs(month)}
          onChange={(d) => { if (d) setMonth(d.format('YYYY-MM')) }}
        />

      </Space>
      <Text strong style={{ display: 'block', textAlign: 'center', marginBottom: 8, fontSize: 15 }}>
        {scheduleTitle}
      </Text>
      <Table
        columns={dayColumns}
        dataSource={rowData}
        rowKey="key"
        loading={loading}
        pagination={false}
        bordered
        size="small"
        scroll={{ x: 'max-content' }}
      />
      <Text type="secondary" style={{ fontSize: 12, marginTop: 12, display: 'block' }}>
        注：本表由系统根据最新上传的发酵排产自动生成：从排产「种子罐」行提取各批次接种日期，按菌种规则倒推——传斜面 = 接种日期前 13 天，配培养基 = 传斜面前 1 天。发酵排产更新后，重新点「从排产生成」即可刷新。
      </Text>
    </div>
  )
}
