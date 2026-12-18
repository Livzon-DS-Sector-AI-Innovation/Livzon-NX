'use client'

import { useViewState, view } from '@/components/shared/PageViewState'
import Link from 'next/link'
import { Button, DatePicker, Drawer, Empty, Flex, Select, Table, Typography, theme } from 'antd'
import type { Dayjs } from 'dayjs'
import type { EChartsOption } from 'echarts'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import type { Fa450Snapshot, Fa450SourceRow } from '@/lib/fa450-source'
import { batchProcessReadings, type ProcessStage } from '@/lib/batch-process-comparison'
import { lvProcessSheets } from '@/lib/lv-workbook-sheets'
import { useAuthStore } from '@/stores/auth'
import { hasProductionAnomalyProduct } from './useProductionPermissions'

export type ComparisonBatch = {
  number: string
  tanks: string[]
  date?: string | null
  yieldKg?: number | null
  review?: boolean
}

const metrics = lvProcessSheets.filter(sheet => !['soybeanOil', 'sugarFeed'].includes(sheet.key))

export default function BatchProcessComparison({ selected, snapshot, rows, batches, onClose }: {
  selected: string[]
  snapshot: Fa450Snapshot | null
  rows: ReadonlyMap<string, Fa450SourceRow[]>
  batches: ComparisonBatch[]
  onClose: () => void
}) {
  const { token } = theme.useToken()
  const canReadArchives = useAuthStore(state => hasProductionAnomalyProduct(state.user, 'LV'))
  const [numbers, setNumbers] = useViewState<string[]>('numbers', selected, view.list(3), true)
  const [stage, setStage] = useViewState<ProcessStage>('stage', '发酵罐', view.choice(['种子罐', '发酵罐']))
  const [metric, setMetric] = useViewState<string>('metric', 'ph', view.choice(metrics.map(item => item.key)))
  const [tank, setTank] = useViewState<string | undefined>('actualTank', undefined, view.text)
  const [dates, setDates] = useViewState<[Dayjs | null, Dayjs | null] | null>('releaseDates', null, view.range)
  const [showReadings, setShowReadings] = useViewState<boolean>('readings', false, view.flag)
  const options = batches.filter(batch => numbers.includes(batch.number) ||
    ((!tank || batch.tanks.includes(tank)) &&
      (!dates?.[0] || !!batch.date && batch.date >= dates[0].format('YYYY-MM-DD')) &&
      (!dates?.[1] || !!batch.date && batch.date <= dates[1].format('YYYY-MM-DD'))))
  const details = numbers.flatMap(number => {
    const batch = batches.find(item => item.number === number)
    return batch && snapshot ? [{ ...batch, ...batchProcessReadings(snapshot, rows.get(number) ?? [], metric, stage, number) }] : []
  })
  const plotted = details.filter(detail => !detail.issue)
  const units = new Set(plotted.map(detail => detail.explicitPercent ? 'explicit-percent' : detail.unit))
  const measureName = metrics.find(item => item.key === metric)?.name ?? metric
  const option: EChartsOption = {
    animation: false,
    color: [token.colorPrimary, token.colorSuccess, token.colorWarning],
    aria: { enabled: true, label: { description: measureName + '批次对比' } },
    legend: { top: 4 },
    grid: { left: 18, right: 44, bottom: 42, top: 48, containLabel: true },
    tooltip: { trigger: 'item', confine: true, renderMode: 'richText' },
    xAxis: { type: 'value', name: '培养时长（h）', nameLocation: 'middle', nameGap: 24, min: 0 },
    yAxis: { type: 'value', name: measureName + (plotted[0]?.unit ? '（' + plotted[0].unit + '）' : ''), scale: true },
    series: plotted.map(detail => ({
      name: detail.number, type: 'line', smooth: false, connectNulls: false, showSymbol: true,
      symbolSize: 7, data: detail.points.map(point => [point.hour, point.value]),
    })),
  }
  return <Drawer open onClose={onClose} title="发酵工艺参数对比 · 洛伐他汀" size="min(1200px, 100vw)" destroyOnHidden>
    <Flex vertical gap={16}>
      <Flex gap={8} wrap align="center">
        <Select aria-label="工艺阶段" value={stage} style={{ width: 126 }}
          options={['种子罐', '发酵罐'].map(value => ({ value, label: value }))}
          onChange={setStage} />
        <Select aria-label="过程参数" value={metric} style={{ width: 140 }}
          options={metrics.map(item => ({ value: item.key, label: item.name }))} onChange={setMetric} />
        <Select aria-label="实际使用罐" placeholder="实际使用罐" allowClear value={tank} onChange={setTank} style={{ width: 140 }}
          options={[...new Set(batches.flatMap(batch => batch.tanks))].sort().map(value => ({ value, label: value }))} />
        <DatePicker.RangePicker aria-label="放罐日期范围" value={dates} onChange={setDates} />
      </Flex>
      <Select aria-label="选择对比批号" mode="multiple" maxCount={3} value={numbers} onChange={setNumbers}
        placeholder="选择同产品的 2 至 3 批" optionFilterProp="label"
        options={options.map(batch => ({ value: batch.number, label: [batch.number, batch.tanks.join('、'), batch.date].filter(Boolean).join(' · ') }))} />
      {!snapshot ? <Empty description="等待同步洛伐他汀发酵实绩" />
        : numbers.length < 2 ? <Empty description="请选择至少两个批号" />
        : units.size > 1 ? <Empty description="所选原表读数单位不一致，请核对原表" />
        : !plotted.length ? <Empty description="所选批次暂无可对齐的实测值" />
        : <ThemedSeriesChart option={option} notMerge style={{ height: 360 }} />}
      {!!details.length && <Table size="small" rowKey="number" dataSource={details} pagination={false} columns={[
        { title: '批号', render: (_, row) => canReadArchives
          ? <Link href={'/production/anomalies?' + new URLSearchParams({ product: 'LV', batch: row.number, archive: '1' })}>{row.number}</Link>
          : row.number },
        { title: '实绩罐号', render: (_, row) => row.tanks.join('、') || '—' },
        { title: '放罐日期', render: (_, row) => row.date ?? '—' },
        { title: '放罐产量（kg）', render: (_, row) => row.review ? '待核对' : row.yieldKg ?? '—' },
        { title: '采样数据', render: (_, row) => {
          if (row.issue) return row.issue
          const samples = row.points.filter(point => point.value != null)
          return `${samples.length} 个测点 · ${samples[0]?.hour}–${samples.at(-1)?.hour} h`
        } },
        { title: '来源', render: (_, row) => row.source ? <Typography.Link href={row.source} target="_blank" rel="noopener noreferrer">原表记录</Typography.Link> : '—' },
      ]} />}
      {!!plotted.length && <>
        <Button style={{ alignSelf: 'flex-start' }} onClick={() => setShowReadings(!showReadings)}>{showReadings ? '收起测点表' : '展开测点表'}</Button>
        {showReadings && <Table size="small" pagination={{ pageSize: 20 }} rowKey={row => `${row.number}-${row.hour}`}
          dataSource={plotted.flatMap(detail => detail.points.map(point => ({ ...point, number: detail.number })))}
          columns={[{ title: '批号', dataIndex: 'number' }, { title: '培养时长（h）', dataIndex: 'hour' },
            { title: '原表读数', render: (_, row) => row.raw ?? '缺测' }]} />}
      </>}
    </Flex>
  </Drawer>
}
