'use client'

import { authorizePageExport } from '@/actions/page-export'
import { useViewState, view } from '@/components/shared/PageViewState'
import { useCallback, useEffect, useState } from 'react'
import { PRODUCTION_PAGE_KEYS, useProductionPermissions } from './useProductionPermissions'
import {
  App, Button, DatePicker, Space, Table, Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined, SyncOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  generateSeedSchedule, getSeedSchedule, type SeedScheduleTask,
} from '@/actions/seed-culture'

const { Text } = Typography

/** 已接入排产模板的品种（其他品种显示占位提示，模板接入后补充） */
export const SCHEDULE_ENABLED_PRODUCTS = ['美伐他汀', '霉酚酸']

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
    if (t.task_type === 'media') cell.media.push(t.batch_no)
    else if (t.task_type === 'transfer') cell.transfer.push(t.batch_no)
    else if (t.task_type === 'inoculation') {
      cell.seed.push({ batch: t.batch_no })
      if (t.quantity != null) cell.quantities.push(String(t.quantity))
    }
    calendar.set(t.task_date, cell)
  }
  return calendar
}

/** 红底标记的种子罐批次（对照现场排产模板） */
const RED_SEED_BATCHES = new Set(['MV-26005', 'MV-26006', 'MV-26007', 'MV-26008'])

/**
 * 菌种排产视图：月历式排产表（行 = 配/传/种子罐/接种量，列 = 每月各日），
 * 与现场排产模板同版式；今天列高亮；种子罐接种格可勾选完成。
 */
export default function SeedCultureScheduleView({ productName }: { productName: string }) {
  const { canOperate, canExport } = useProductionPermissions(PRODUCTION_PAGE_KEYS.workshop1011)
  const { message } = App.useApp()
  const [rows, setRows] = useState<SeedScheduleTask[]>([])
  const [loading, setLoading] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [month, setMonth] = useViewState<string>('scheduleMonth', dayjs().format('YYYY-MM'), view.month)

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
      <div style={{ padding: 24, background: 'var(--color-surface-soft)', borderRadius: 8 }}>
        <Text type="secondary">
          {productName}的排产模板暂未接入，接入后此处显示配培养基 / 传斜面（上摇床）任务月历。
        </Text>
      </div>
    )
  }

  const handleExport = async () => {
    if (!canExport || !await authorizePageExport(PRODUCTION_PAGE_KEYS.workshop1011)) return
    try {
      const ExcelJS = await import('exceljs')
      const wb = new ExcelJS.Workbook()
      const ws = wb.addWorksheet('菌种排产')

      // 标题行：合并居中加粗
      ws.mergeCells(1, 1, 1, daysInMonth + 1)
      const titleCell = ws.getCell(1, 1)
      titleCell.value = scheduleTitle
      titleCell.font = { size: 14 }
      titleCell.alignment = { horizontal: 'center', vertical: 'middle' }
      ws.getRow(1).height = 28

      // 表头行：行头 + 日期
      // 行高：日期表头 40、配 45、传 45、种子罐 60、接种量 30
      const rowHeights = [40, 45, 45, 60, 30]
      const headerRow = ws.getRow(2)
      headerRow.getCell(1).value = ''
      for (let day = 1; day <= daysInMonth; day++) {
        const hCell = headerRow.getCell(day + 1)
        hCell.value = day
        hCell.alignment = { horizontal: 'center', vertical: 'middle' }
      }
      headerRow.height = rowHeights[0]

      // 数据行：配 / 传（上） / 种子罐 / 接种量 —— 行头与页面保持一致
      const rowDefs: { kind: string; name: string }[] = rowKinds
      rowDefs.forEach((def, rowIndex) => {
        const row = ws.getRow(rowIndex + 3)
        row.height = rowHeights[rowIndex + 1]
        row.getCell(1).alignment = { vertical: 'middle' }
        row.getCell(1).value = def.name
        for (let day = 1; day <= daysInMonth; day++) {
          const dateStr = `${month}-${String(day).padStart(2, '0')}`
          const cell = calendar.get(dateStr)
          const col = day + 1
          const target = row.getCell(col)
          if (!cell) {
            target.border = {
              top: { style: 'thin' }, left: { style: 'thin' },
              bottom: { style: 'thin' }, right: { style: 'thin' },
            }
            continue
          }
          if (def.kind === 'seed') {
            target.value = cell.seed.map((s) => s.batch).join('\n')
            target.alignment = { wrapText: true, vertical: 'middle' }
            if (cell.seed.some((s) => RED_SEED_BATCHES.has(s.batch))) {
              target.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFE8412F' } }
              target.font = { color: { argb: 'FFFFFFFF' } }
            }
          } else if (def.kind === 'qty') {
            target.value = cell.quantities.join('/')
            target.alignment = { vertical: 'middle' }
            const q = Number(cell.quantities[0])
            if (cell.quantities.length && q !== 440) {
              target.font = { color: { argb: 'FFE8412F' } }
            }
          } else {
            const list = def.kind === 'media' ? cell.media : cell.transfer
            target.value = list.join('\n')
            target.alignment = { wrapText: true, vertical: 'middle' }
          }
          target.border = {
            top: { style: 'thin' }, left: { style: 'thin' },
            bottom: { style: 'thin' }, right: { style: 'thin' },
          }
        }
      })

      // 行头列样式与列宽
      ws.getColumn(1).width = 6.33
      for (let day = 1; day <= daysInMonth; day++) {
        // ExcelJS 宽度在 Excel 显示会缩水约 11%，写 6.33 实际显示约 5.63
        ws.getColumn(day + 1).width = 6.33
        ws.getRow(2).getCell(day + 1).border = {
          top: { style: 'thin' }, left: { style: 'thin' },
          bottom: { style: 'thin' }, right: { style: 'thin' },
        }
        ws.getRow(2).getCell(day + 1).alignment = {
          horizontal: 'center', vertical: 'middle',
        }
      }

      const buffer = await wb.xlsx.writeBuffer()
      const blob = new Blob([buffer], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      const fileBase = titleByProduct[productName] ?? `${productName}菌种排产`
      a.download = `${fileBase}_${month}.xlsx`
      a.click()
      URL.revokeObjectURL(url)
      message.success('导出成功')
    } catch {
      message.error('导出失败')
    }
  }

  const handleGenerate = async () => {
    if (!canOperate) return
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

  const calendar = buildCalendar(rows)
  const monthStart = dayjs(`${month}-01`)
  const daysInMonth = monthStart.daysInMonth()
  const today = dayjs().format('YYYY-MM-DD')
  // 传行行名按品种：霉酚酸走摇瓶（上摇床）用「上」，斜面品种用「传」
  const transferRowName = productName === '霉酚酸' ? '上' : '传'
  const rowKinds = [
    { kind: 'media' as const, name: '配' },
    { kind: 'transfer' as const, name: transferRowName },
    { kind: 'seed' as const, name: '种子罐' },
    { kind: 'qty' as const, name: '接种量' },
  ]
  // 表头标题：美伐与现场模板同款；霉酚酸用通用格式
  const titleByProduct: Record<string, string> = {
    美伐他汀: '103发酵美伐计划',
    霉酚酸: 'MC菌种排产',
  }
  // 底部生成规则注释：按品种说明各自的倒推规则（未单独配置的品种沿用斜面通用说明）
  const RULE_NOTE_BY_PRODUCT: Record<string, string> = {
    霉酚酸:
      '本表由系统根据最新上传的发酵排产自动生成：从排产「一级种子罐」行提取各批次接种日期，按菌种规则倒推——上摇床 = 接种日期前 2 天；培养基两天一配，当天配、当天用一批、第二天用一批。发酵排产更新后，重新点「从排产生成」即可刷新。',
  }
  const RULE_NOTE_SLANT =
    '本表由系统根据最新上传的发酵排产自动生成：从排产「种子罐」行提取各批次接种日期，按菌种规则倒推——传斜面 = 接种日期前 13 天，配培养基 = 传斜面前 1 天。发酵排产更新后，重新点「从排产生成」即可刷新。'
  const ruleNote = RULE_NOTE_BY_PRODUCT[productName] ?? RULE_NOTE_SLANT
  const monthEnd = monthStart.endOf('month').format('YYYY年MM月DD日')
  const scheduleTitle = `${monthStart.format('YYYY年MM月DD日')}～${monthEnd}${
    titleByProduct[productName] ?? `${productName}菌种排产`
  }`

  const dayColumns: ColumnsType<{ kind: string }> = [
    {
      title: '',
      dataIndex: 'kind',
      key: 'rowh',
      width: 60,
      fixed: 'left',
      render: (_: unknown, r: { kind: string }) => (
        <Text strong>{rowKinds.find((k) => k.kind === r.kind)?.name}</Text>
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
            ? { style: { background: 'var(--color-info-soft)', color: 'var(--color-info)' } }
            : {},
        render: (_: unknown, record: { kind: string }) =>
          renderCell(record.kind, day),
      }
    }),
  ]

  const rowData = rowKinds.map((k) => ({ kind: k.kind, key: k.kind }))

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
          disabled={!canOperate}
          onClick={() => { void handleGenerate() }}
        >
          从排产生成
        </Button>
        <Button disabled={!canExport} icon={<DownloadOutlined />} onClick={() => { void handleExport() }}>
          导出Excel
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
        注：{ruleNote}
      </Text>
    </div>
  )
}
