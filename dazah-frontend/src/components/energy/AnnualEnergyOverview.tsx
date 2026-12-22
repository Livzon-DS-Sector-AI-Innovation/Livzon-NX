import { useState } from 'react'
import { BarChartOutlined, CalendarOutlined, LineChartOutlined, PieChartOutlined } from '@ant-design/icons'
import { Button, Card, Empty, Segmented, Skeleton, Statistic, Tag, Typography, theme } from 'antd'
import type { UseQueryResult } from '@tanstack/react-query'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import type { WorkbookReport } from '@/lib/api/energy-ledger'
import { getUserErrorMessage } from '@/lib/user-error'
import { coverageOption } from './dashboard-data'
import { DAILY_USAGE_GROUPS, daysInMonth, displayMetric, STEAM_SHARE_KEY, summarizeMetric, type DailyUsageField } from './dashboard-summary'
import { EnergyMetricCards } from './EnergyMetricCards'
import styles from './EnergyDashboard.module.css'

const fields = DAILY_USAGE_GROUPS.flatMap(group => [...group.fields])
const months = Array.from({ length: 12 }, (_, i) => `${i + 1}月`)

function annualMetric(year: number, field: DailyUsageField, reports: (WorkbookReport | undefined)[]) {
  const ratio = field.key === STEAM_SHARE_KEY
  const points = reports.map(report => {
    if (!report) return null
    const metric = summarizeMetric(report, field.key)
    return {
      value: ratio && metric.numericShare ? null : ratio ? metric.share : metric.total,
      days: ratio && metric.numericShare ? 0 : ratio ? metric.shareDays : metric.available,
      supplied: metric.supplied,
      steamTotal: metric.steamTotal,
      unit: ratio ? '' : displayUnit(metric.column?.unit?.trim() ?? ''),
    }
  })
  // Placeholder units belong to the same field. Never add conflicting explicit units.
  const units = new Set(points.flatMap(point => point?.value != null ? [point.unit] : []))
  if (units.size === 2) units.delete('')
  const split = units.size > 1
  const series = [...units].map(unit => {
    const values = points.map(point => point?.value != null && (!split || point.unit === unit) ? point : null)
    const days = values.reduce((sum, point) => sum + (point?.days ?? 0), 0)
    const sum = values.reduce((total, point) => total + ((ratio ? point?.supplied : point?.value) ?? 0), 0)
    const steamTotal = values.reduce((total, point) => total + (point?.steamTotal ?? 0), 0)
    const validMonths = months.filter((_, index) => values[index])
    return { unit, values, validMonths, days, amount: ratio ? sum / steamTotal : sum }
  })
  return { year, field, ratio, points, series, days: points.reduce((sum, point) => sum + (point?.days ?? 0), 0) }
}

function displayUnit(unit: string) {
  return unit === '待确认' || unit === '原表数值单位' ? '' : unit
}

function TrendCharts({ metric, series, average, onMonth }: {
  metric: ReturnType<typeof annualMetric>
  series: ReturnType<typeof annualMetric>['series'][number]
  average: boolean
  onMonth: (month: number) => void
}) {
  const { unit, days, amount, values } = series
  const { field, ratio } = metric
  const label = field.label
  const unitLabel = unit
  const mode = ratio ? '月占比' : average ? '日均' : '月累计'
  const data = values.map(point => {
    if (point?.value == null) return null
    const value = average && !ratio ? point.value / point.days : point.value
    return ratio ? value * 100 : value
  })
  if (series.validMonths.length === 1) {
    const index = values.findIndex(Boolean)
    return <div className={styles.singleMonth}>
      <Button type="link" size="small" onClick={() => onMonth(index + 1)}>{months[index]}{label}</Button>
      {unitLabel && <Tag>{unitLabel}</Tag>}
      <span>{mode} <strong>{displayMetric(data[index])}{ratio ? '%' : ''}</strong></span>
      <Typography.Text type="secondary">有效 {days}/{daysInMonth(metric.year, index + 1)} 天</Typography.Text>
    </div>
  }
  const peak = Math.max(...data.filter(value => value !== null))
  const peakMonth = months[data.indexOf(peak)]
  const parts = values.flatMap((point, index) => point?.value ? [{ name: months[index], value: point.value }] : [])
  function openMonth(event: { name: string }) {
    const index = months.indexOf(event.name)
    if (index >= 0) onMonth(index + 1)
  }
  return <div className={ratio ? styles.overview : styles.charts}>
    <Card size="small" className={styles.chart} title={<span className={styles.chartTitle}><LineChartOutlined aria-hidden />{label}月度趋势</span>}
      extra={unitLabel ? <Tag>{unitLabel}</Tag> : undefined}>
      <div className={styles.facts}>
        <Statistic title={ratio ? '外供占比' : '日均用量'} value={displayMetric(ratio ? amount : amount / days, ratio)} />
        <Statistic title={`最高${mode} · ${peakMonth}`} value={displayMetric(peak)} suffix={ratio ? '%' : undefined} />
        <Tag>{series.validMonths.length} 个月 · {days} 天</Tag>
      </div>
      <ThemedSeriesChart notMerge onEvents={{ click: openMonth }} style={{ height: 222 }} option={{
        animation: false, aria: { enabled: true, label: { description: label + mode + '，' + months.map((month, i) =>
          month + ' ' + displayMetric(data[i]) + (ratio && data[i] !== null ? '%' : '')).join('，') } },
        tooltip: { trigger: 'axis', valueFormatter: (value: number | null) => displayMetric(value) + (ratio && value !== null ? '%' : '') },
        legend: { bottom: 0, selectedMode: false },
        grid: { left: 12, right: 22, top: 30, bottom: 42, containLabel: true },
        xAxis: { type: 'category', data: months },
        yAxis: { type: 'value', scale: true, axisLabel: { formatter: ratio ? '{value}%' : '{value}' } },
        series: [{ type: 'line', name: label + mode, data: data.map(value => value === null ? null : Number(value.toFixed(2))), symbolSize: 8, connectNulls: false }],
      }} />
    </Card>
    {!ratio && <Card size="small" className={styles.chart} title={<span className={styles.chartTitle}><PieChartOutlined aria-hidden />{label}各月用量占比</span>}
      extra={unitLabel ? <Tag>{unitLabel}</Tag> : undefined}>
      {parts.length === 0 ? <Empty description="用量为零，暂无占比" /> : <ThemedSeriesChart notMerge onEvents={{ click: openMonth }} option={{
        animation: false, aria: { enabled: true },
        tooltip: { trigger: 'item', valueFormatter: (value: number) => displayMetric(value) },
        legend: { type: 'scroll', bottom: 0, selectedMode: false },
        series: [{
          name: label, type: 'pie', radius: ['38%', '62%'], center: ['50%', '44%'], data: parts,
          label: { formatter: '{b} {d}%' }, percentPrecision: 1, minShowLabelAngle: 6,
          emptyCircleStyle: { color: 'var(--color-hairline)' },
        }],
      }} style={{ height: 272 }} />}
    </Card>}
  </div>
}

export function AnnualEnergyOverview({ year, queries, selected, onSelect, onMonth }: {
  year: number
  queries: UseQueryResult<WorkbookReport>[]
  selected: DailyUsageField['key']
  onSelect: (key: DailyUsageField['key']) => void
  onMonth: (month: number) => void
}) {
  const { token } = theme.useToken()
  const [mode, setMode] = useState('total')
  const reports = queries.map(query => query.isError ? undefined : query.data)
  const metrics = fields.map(field => annualMetric(year, field, reports))
  const active = metrics.find(metric => metric.field.key === selected) ?? metrics[0]
  const pending = queries.some(query => query.isPending)
  const loaded = reports.filter(Boolean).length
  const partial = reports.includes(undefined)
  const calendarDays = months.map((_, index) => daysInMonth(year, index + 1))
  const days = calendarDays.reduce((sum, value, index) => reports[index] ? sum + value : sum, 0)
  const dayLabels = months.map((month, index) => {
    const point = active.points[index]
    const valid = point ? `有效 ${point.days} 天` : queries[index].isError ? '加载失败' : '加载中'
    return `${month}，${valid}，全月 ${calendarDays[index]} 天`
  })
  const coverage = metrics.map(metric => ({ label: metric.field.label, available: metric.days }))
  return <>
    <section className={styles.overview} aria-label="年度能源概览">
      <div className={styles.header}>
        <Typography.Title level={4}>{year} 年能源概览</Typography.Title>
        {!active.ratio && <Segmented aria-label="月度趋势口径" value={mode} onChange={setMode} options={[
          { label: '月累计', value: 'total' }, { label: '日均', value: 'average' },
        ]} />}
      </div>
      {queries.map(({ error }, index) => error && <Typography.Text type="danger" key={index}>
        {months[index]} · {getUserErrorMessage(error.message, '加载失败，请刷新重试')}
      </Typography.Text>)}
      {pending && !loaded && <Skeleton active paragraph={{ rows: 1 }} />}
      {pending && loaded > 0 && <Typography.Text type="secondary">已加载 {loaded} / 12 个月</Typography.Text>}
      {days > 0 && <EnergyMetricCards selected={selected} onSelect={onSelect}>{field => {
        const metric = metrics.find(item => item.field.key === field.key)
        if (!metric?.series.length) return <><span className={styles.metricValue}>—</span><span className={styles.metricHint}>暂无有效数据</span></>
        if (metric.series.length > 1) return <><span className={styles.metricValue}>—</span><span className={styles.metricHint}>单位不一致 · {metric.days} 天</span></>
        const { unit, amount, days } = metric.series[0]
        return <span className={styles.annualValue}>
          <span className={styles.metricValue}>{displayMetric(amount, metric.ratio)}</span>
          <span className={styles.metricHint}>{[
            metric.ratio ? '外供占比' : partial ? '小计' : '年累计',
            unit,
            `${days} 天`,
          ].filter(Boolean).join(' · ')}</span>
        </span>
      }}</EnergyMetricCards>}
    </section>
    {days > 0 && <>
      {active.series.map(series => <TrendCharts key={series.unit} series={series} metric={active} average={mode === 'average'} onMonth={onMonth} />)}
      {!active.series.length && !pending && <Empty description={`${active.field.label}暂无有效数据`} />}
      <div className={styles.charts}>
        <Card size="small" className={styles.chart} title={<span className={styles.chartTitle}><BarChartOutlined aria-hidden />{active.field.label}每月有效天数 / 全月天数</span>}>
          <div className={styles.dayScroll}><div className={styles.dayPlot}>
          <ThemedSeriesChart notMerge onEvents={{ click: ({ dataIndex }: { dataIndex: number }) => onMonth(dataIndex + 1) }} style={{ height: 240 }} option={{
            animation: false, aria: { enabled: true, label: { description: dayLabels.join('，') } },
            tooltip: { trigger: 'axis', valueFormatter: (value: number) => `${value} 天` }, color: [token.colorPrimary, token.colorBorder],
            legend: { top: 0, selectedMode: false },
            grid: { left: 36, right: 12, top: 54, bottom: 6 },
            xAxis: { type: 'category', data: months, axisLabel: { show: false } }, yAxis: { type: 'value', max: Math.max(...calendarDays), minInterval: 1 },
            series: [
              { name: '有效天数', type: 'bar', stack: 'days', data: active.points.map(point => point?.days ?? null) },
              {
                name: '无有效值', type: 'bar', stack: 'days',
                data: active.points.map((point, i) => point ? calendarDays[i] - point.days : null),
                label: {
                  show: true, position: 'top', color: token.colorText,
                  formatter: ({ dataIndex }: { dataIndex: number }) => {
                    const point = active.points[dataIndex]
                    return point ? `${point.days}/${calendarDays[dataIndex]}` : ''
                  },
                },
              },
            ],
          }} />
          <div className={styles.months}>{months.map((month, index) => <Button key={month} aria-label={dayLabels[index]} type="link" size="small" onClick={() => onMonth(index + 1)}>{month}</Button>)}</div>
          </div></div>
        </Card>
        <Card size="small" className={styles.chart} title={<span className={styles.chartTitle}><CalendarOutlined aria-hidden />年度数据覆盖</span>} extra={<Tag>{partial ? '已加载' : '全年'} {days} 天</Tag>}>
          <ThemedSeriesChart option={coverageOption(coverage, days, [token.colorPrimary, token.colorBorder])} style={{ height: 268 }} />
        </Card>
      </div>
    </>}
  </>
}
