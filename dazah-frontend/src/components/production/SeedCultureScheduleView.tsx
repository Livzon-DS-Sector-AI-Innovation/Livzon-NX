'use client'

import { useCallback, useEffect, useState } from 'react'
import {
  App, Button, DatePicker, Space, Table, Tag, Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { SyncOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  generateSeedSchedule, getSeedSchedule, setSeedScheduleTaskDone,
  type SeedScheduleTask,
} from '@/actions/seed-culture'

const { Text } = Typography

/** 已接入排产模板的品种（其他品种显示占位提示，模板接入后补充） */
export const SCHEDULE_ENABLED_PRODUCTS = ['美伐他汀']

/**
 * 菌种排产视图：解析发酵排产 Excel 的「配」「传」行生成每日任务清单。
 * 今天的任务高亮、过期灰显，可勾选完成；排产更新后点「从排产生成」刷新。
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
          {productName}的排产模板暂未接入，接入后此处显示配培养基 / 传斜面（上摇床）任务清单。
        </Text>
      </div>
    )
  }

  const today = dayjs().format('YYYY-MM-DD')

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

  const handleToggleDone = async (task: SeedScheduleTask, done: boolean) => {
    try {
      const res = await setSeedScheduleTaskDone(task.id, done)
      if (res.code === 200) {
        setRows((prev) => prev.map((r) => (r.id === task.id ? { ...r, done } : r)))
      } else {
        message.error(res.message || '更新失败')
      }
    } catch {
      message.error('更新失败')
    }
  }

  const columns: ColumnsType<SeedScheduleTask> = [
    {
      title: '日期', dataIndex: 'task_date', key: 'task_date', width: 120,
      render: (v: string) => dayjs(v).format('MM-DD'),
    },
    {
      title: '任务', dataIndex: 'label', key: 'label', width: 140,
      render: (v: string, r) =>
        r.task_type === 'inoculation' ? <Tag color="purple">{v}</Tag> : v,
    },
    { title: '批次号', dataIndex: 'batch_no', key: 'batch_no', width: 120 },
    {
      title: '完成', dataIndex: 'done', key: 'done', width: 80,
      render: (_: unknown, r) => (
        <input
          type="checkbox"
          aria-label={`完成-${r.task_date}-${r.label}-${r.batch_no}`}
          checked={r.done}
          onChange={(e) => { void handleToggleDone(r, e.target.checked) }}
        />
      ),
    },
  ]

  const monthTasks = rows.filter((r) => r.task_date.startsWith(month))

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
        <Text type="secondary" style={{ fontSize: 12 }}>
          本月 {monthTasks.length} 条 / 共 {rows.length} 条；排产更新后重新生成，已勾选的完成记录会保留。
        </Text>
      </Space>
      <Table<SeedScheduleTask>
        columns={columns}
        dataSource={monthTasks}
        rowKey="id"
        loading={loading}
        pagination={false}
        rowClassName={(r) => {
          if (r.task_date === today) return 'seed-schedule-today'
          if (r.task_date < today) return 'seed-schedule-past'
          return ''
        }}
      />
      <style>{`
        .seed-schedule-today > td { background: #e6f4ff !important; }
        .seed-schedule-past > td { color: #bfbfbf; }
      `}</style>
    </div>
  )
}
