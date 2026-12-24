import { useViewState, view } from '@/components/shared/PageViewState'
import { createContext, memo, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import Link from 'next/link'
import { Button, Drawer, Segmented, Slider, Space, Switch, theme, Typography } from 'antd'
import type { EChartsOption, EChartsType, LineSeriesOption } from 'echarts'
import dayjs from 'dayjs'
import { getScheduleDailySummary, type ScheduleDailyQueryParams } from '@/actions/production'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import type { ScheduleDailyOverview } from '@/types/production'
import { compareYieldDays, monthlyComparison, yieldGroups, yieldPoints, type YieldMode, type YieldComparisonDay, type YieldPoint } from './scheduleYieldTrendData'
import styles from './ScheduleTrackingViews.module.css'

const windowSize = 20
const emptyMessage = '当前筛选范围内暂无已录入放罐日期和单批产量的记录'
const formatKg = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
type TrendProps = { data: ScheduleDailyOverview; query: ScheduleDailyQueryParams }
const LegendHost = createContext<HTMLDivElement | null>(null)

type Display = { mode: YieldMode; monthly: boolean }
function allowCombined(mode: YieldMode, query: ScheduleDailyQueryParams) {
  return mode === 'sum' && !query.ferment_tank_no && !query.seed_tank_no && !query.tank_no && !query.batch_no
}

function scopedPoints(data: ScheduleDailyOverview, mode: YieldMode, query: ScheduleDailyQueryParams) {
  const tank = query.ferment_tank_no?.trim().toUpperCase()
  if (query.product !== 'FA' || !tank) return yieldPoints(data, allowCombined(mode, query))
  // Keep a disputed batch visible in history, without attributing output to two tanks.
  const batches = data.batches.filter(b => {
    if (b.review_reason) return false
    if (b.actual_tanks?.length) return b.actual_tanks.length === 1 && b.actual_tanks[0] === tank
    const dumps = b.events.filter(e => e.stage === 'dump' && e.tank_no)
    // Some schedules only include the fermentation stage. Keep the server's exact tank match.
    return !dumps.length || dumps.every(e => e.tank_no?.trim().toUpperCase() === tank)
  })
  return yieldPoints({ ...data, batches })
}

function Statistics({ points, prior, mode }: { points: YieldPoint[]; prior?: YieldPoint[]; mode: YieldMode }) {
  if (!points.length) return null
  const amounts = points.map(p => p.kg)
  const sum = amounts.reduce((a, b) => a + b, 0)
  const mean = sum / points.length
  const previous = prior?.length ? prior.reduce((s, p) => s + p.kg, 0) / (mode === 'sum' ? 1 : prior.length) : null
  const delta = previous == null ? null : (mode === 'sum' ? sum : mean) - previous
  return <Space size={18} wrap>
    <Typography.Text>{points.length} {mode === 'sum' ? '条' : '批'} · 合计 {formatKg.format(sum)} kg</Typography.Text>
    {mode !== 'sum' && <Typography.Text>批均 {formatKg.format(mean)} kg · 最低 {formatKg.format(Math.min(...amounts))} · 最高 {formatKg.format(Math.max(...amounts))} kg</Typography.Text>}
    {delta != null && <Typography.Text>同期 {prior?.length} 条 · {mode === 'sum' ? '总量' : '批均'}同比 {delta > 0 ? '+' : ''}{formatKg.format(delta)} kg{previous ? '（' + formatKg.format(delta * 100 / previous) + '%）' : ''}</Typography.Text>}
  </Space>
}

function amountText(amount: YieldComparisonDay['current'], total = false) {
  return amount ? formatKg.format(total ? amount.sum : amount.sum / amount.count) + ' kg（' + amount.count + ' 批）' : '无记录'
}

function yieldAxisBounds({ min, max }: { min: number; max: number }) {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= 0) return { min: 0, max: 1 }
  // 用可见产量的量级留白，即使几批产量很接近，也不会把微小差异放大到整张图。
  const padding = max * 0.08
  const unit = 10 ** (Math.floor(Math.log10(max)) - 1)
  return {
    min: Math.max(0, Math.floor((min - padding) / unit) * unit),
    max: Math.ceil((max + padding) / unit) * unit,
  }
}

function TrendChart({ labels, series, description, records, product }: {
  records: (index: number, series: number) => YieldPoint[]; product: string
  labels: string[]; series: LineSeriesOption[]; description?: string
}) {
  const [selected, setSelected] = useState<YieldPoint[]>([])
  const [chart, setChart] = useState<EChartsType | null>(null)
  useEffect(() => {
    if (!chart || chart.isDisposed()) return
    // 侧栏动画和窗口缩放可能合并为首次尺寸通知，不能跳过这次实际宽度变化。
    const container = chart.getDom()
    const fit = () => {
      const width = container.clientWidth
      if (width > 0 && !chart.isDisposed() && width !== chart.getWidth()) {
        chart.resize({ width })
      }
    }
    fit()
    const observer = new ResizeObserver(fit)
    observer.observe(container)
    return () => observer.disconnect()
  }, [chart])
  const legendHost = useContext(LegendHost)
  const { token } = theme.useToken()
  const colors = [token.colorPrimary, token.colorSuccess]
  const option: EChartsOption = {
    aria: { enabled: true, label: { description } },
    color: colors,
    tooltip: { trigger: 'axis', confine: true, valueFormatter: value => String(value) + ' kg' },
    grid: { left: 8, right: 16, top: 38, bottom: 34, containLabel: true },
    xAxis: {
      type: 'category', name: '实际放罐日期', nameLocation: 'middle', nameGap: 25,
      data: labels, axisLabel: { formatter: value => value.slice(0, 10), hideOverlap: true },
    },
    yAxis: {
      type: 'value',
      name: 'kg',
      min: extent => yieldAxisBounds(extent).min,
      max: extent => yieldAxisBounds(extent).max,
    },
    series: series.map(line => ({
      type: 'line',
      symbol: 'circle',
      symbolSize: 6,
      smooth: 0.1,
      smoothMonotone: 'x',
      ...line,
    })),
  }
  return (
    <>
      {legendHost && createPortal(
        <div role="group" aria-label="产量图例" className={styles.trendLegend}>
          {series.map((line, index) => (
            <span key={String(line.name)}>
              <i aria-hidden="true" className={line.symbol === 'diamond' ? styles.priorMarker : undefined}
                style={{ color: colors[index] }} />
              {line.name}
            </span>
          ))}
        </div>,
        legendHost,
      )}
      <Drawer title="放罐产量明细" open={!!selected.length} onClose={() => setSelected([])}>
        {selected.map(p => <Typography.Paragraph key={p.batch}>
          {p.date} · <Link href={'/production/anomalies?' + new URLSearchParams({ product, batch: p.batch })} target="_blank">{p.batch}</Link> · {formatKg.format(p.kg)} kg
        </Typography.Paragraph>)}
      </Drawer>
      <ThemedSeriesChart
        autoResize={false}
        onChartReady={setChart}
        onEvents={{ click: ({ dataIndex, seriesIndex }: { dataIndex: number; seriesIndex: number }) => setSelected(records(dataIndex, seriesIndex)) }}
        option={option}
        notMerge
        style={{ height: 205 }}
      />
    </>
  )
}

function YearComparison({ points, query, from, to, mode, monthly }: Display & {
  points: YieldPoint[]; query: ScheduleDailyQueryParams; from: string; to: string
}) {
  const [attempt, setAttempt] = useState(0)
  const [response, setResponse] = useState<{
    source: YieldPoint[]; attempt: number; prior: YieldPoint[] | null
  }>()
  const bounded = !!query.date_from && !!query.date_to
  const previousStart = dayjs(from).subtract(1, 'year')
  const priorFrom = (previousStart.format('MM-DD') === from.slice(5) ? previousStart :
    previousStart.add(1, 'day')).format('YYYY-MM-DD')
  const priorTo = dayjs(to).subtract(1, 'year').format('YYYY-MM-DD')
  const hasPriorDates = priorFrom <= priorTo
  useEffect(() => {
    if (!bounded || !hasPriorDates) return // 不限日期的结果已经包含同一组罐号的去年数据。
    let active = true
    // 跨闰日可能让原本 92 天的同期多一天，沿用接口支持的全历史查询。
    const unrestricted = !query.tank_no && !query.seed_tank_no && !query.ferment_tank_no &&
      dayjs(priorTo).diff(priorFrom, 'day') >= 92
    getScheduleDailySummary({
      ...query,
      date_from: unrestricted ? undefined : priorFrom,
      date_to: unrestricted ? undefined : priorTo,
    }).then(result => {
      if (active) setResponse({
        source: points, attempt, prior: result.code === 200 ? scopedPoints(result.data, mode, query) : null,
      })
    }).catch(() => {
      if (active) setResponse({ source: points, attempt, prior: null })
    })
    return () => { active = false }
  }, [attempt, bounded, hasPriorDates, priorFrom, priorTo, points, query, mode])

  const loaded = response?.source === points && response.attempt === attempt
  const prior = bounded && hasPriorDates ? (loaded ? response.prior : undefined) : points
  const aligned = useMemo(() => compareYieldDays(points, prior ?? [], from, to), [from, points, prior, to])
  const days = monthly ? monthlyComparison(aligned) : aligned
  const total = mode === 'sum'
  const inRange = points.filter(p => p.date >= from && p.date <= to)
  const previous = (prior ?? []).filter(p => {
    const date = dayjs(p.date).add(1, 'year').format('YYYY-MM-DD')
    return date >= from && date <= to && date.slice(5) === p.date.slice(5)
  })
  const series = (['current', 'prior'] as const).map((period): LineSeriesOption => ({
    name: (period === 'current' ? '本期' : '去年同期') + (total ? '总产量' : '平均单批产量'),
    lineStyle: { type: period === 'current' ? 'solid' : 'dashed' },
    symbol: period === 'current' ? 'circle' : 'diamond',
    data: days.map(day => {
      const amount = day[period]
      return amount ? (total ? amount.sum : amount.sum / amount.count) : null
    }),
    tooltip: { valueFormatter: (_, index) => amountText(days[index]?.[period], total) },
  }))
  let status: ReactNode
  if (prior === undefined) status = '正在加载去年同期产量…'
  else if (prior === null) status = <Space>
    <Typography.Text type="danger">去年同期产量加载失败</Typography.Text>
    <Button type="link" size="small" onClick={() => setAttempt(n => n + 1)}>重试</Button>
  </Space>
  else if (!days.length) status = '本期和去年同期均无单批产量记录'
  else if (!days.some(day => day.prior)) status = '去年同期暂无单批产量记录'
  else if (!days.some(day => day.current)) status = '本期暂无单批产量记录'
  const description = days.filter(day => day.current || day.prior).map(day =>
    day.date + '，本期' + amountText(day.current, total) + '，去年同期' + amountText(day.prior, total),
  ).join('。')
  return (
    <>
      <div className={styles.comparisonPeriod}>
        {from} 至 {to} · {hasPriorDates ? '对比 ' + priorFrom + ' 至 ' + priorTo : '去年无对应日期'}
      </div>
      <Statistics points={inRange} prior={previous} mode={mode} />
      {days.length > 0 && <TrendChart product={query.product} records={(index, series) => (series ? previous : inRange).filter(p =>
        (series ? dayjs(p.date).add(1, 'year').format('YYYY-MM-DD') : p.date).startsWith(days[index].date))} labels={days.map(day => day.date)} series={series} description={description} />}
      {typeof status === 'string' ? <Typography.Text type="secondary">{status}</Typography.Text> : status}
    </>
  )
}

function TrendWindow({ data, query, compare, mode, monthly }: TrendProps & Display & { compare: boolean }) {
  const points = useMemo(() => scopedPoints(data, mode, query), [data, mode, query])
  const groups = yieldGroups(points, mode, monthly)
  const label = mode === 'batch' ? '单批放罐产量' : (monthly ? '月' : '日') + (mode === 'sum' ? '总产量' : '平均单批产量')
  const unit = mode === 'batch' ? '批' : monthly ? '月' : '天'
  const [selection, setSelection] = useState<number[] | null>(null)
  const last = groups.length - 1
  const end = Math.min(selection?.[1] ?? last, last)
  const start = Math.max(0, Math.min(selection?.[0] ?? end - windowSize + 1, end))
  const visible = groups.slice(start, end + 1)
  const from = query.date_from ?? groups[start]?.records[0]?.date
  const to = query.date_to ?? groups[end]?.records.at(-1)?.date
  return (
    <>
      {compare && from && to ? (
        <YearComparison mode={mode} monthly={monthly} points={points} query={query} from={from} to={to} />
      ) : visible.length ? (
        <>
          <Statistics points={visible.flatMap(g => g.records)} mode={mode} />
          <TrendChart product={query.product} records={i => visible[i].records} labels={visible.map(p => p.label)}
            series={[{ name: label, data: visible.map(p => p.kg) }]} />
        </>
      ) : <Typography.Text type="secondary">{emptyMessage}</Typography.Text>}
      {groups.length > windowSize && (!compare || !query.date_from) && (
        <div className={styles.trendWindow}>
          <Slider range={{ draggableTrack: true }} min={0} max={last} value={[start, end]}
            onChange={setSelection} ariaLabelForHandle={['起始批次', '结束批次']}
            tooltip={{ formatter: i => i == null ? '' : groups[i]?.label }} />
          <Typography.Text type="secondary">第 {start + 1}–{end + 1} {unit} / 共 {groups.length} {unit}</Typography.Text>
        </div>
      )}
    </>
  )
}

export default memo(function ScheduleYieldTrend({ data, query }: TrendProps) {
  const [mode, setMode] = useViewState<YieldMode>('trend', 'batch', view.choice(['batch', 'sum', 'average']))
  const [monthly, setMonthly] = useViewState<boolean>('monthly', false, view.flag)
  const [compare, setCompare] = useViewState<boolean>('yearCompare', false, view.flag)
  const [legendHost, setLegendHost] = useState<HTMLDivElement | null>(null)
  const canCompare = !query.batch_no
  return (
    <section className={styles.trend} aria-label="产量趋势">
      <div className={styles.trendHeader}>
        <h3>产量趋势{query.product === 'FA' && query.ferment_tank_no && ' · ' + query.ferment_tank_no + '（按实绩或排产放罐，排除待核对）'}</h3>
        <div className={styles.trendControls}>
          <Segmented<YieldMode> size="small" value={mode} onChange={setMode}
            options={[{ label: '单批', value: 'batch' }, { label: '总产量', value: 'sum' }, { label: '平均单批', value: 'average' }]} />
          {mode !== 'batch' && <Segmented size="small" options={['按日', '按月']} value={monthly ? '按月' : '按日'} onChange={v => setMonthly(v === '按月')} />}
          {!canCompare && <Typography.Text type="secondary">清除批号后可对比去年同期</Typography.Text>}
          <div ref={setLegendHost} className={styles.legendHost} />
          <label>对比去年同期 <Switch size="small" aria-label="对比去年同期" disabled={!canCompare}
            checked={canCompare && compare} onChange={setCompare} /></label>
        </div>
      </div>
      <LegendHost.Provider value={legendHost}>
        <TrendWindow mode={mode} monthly={mode !== 'batch' && monthly} key={JSON.stringify([query, mode, monthly])} data={data} query={query} compare={canCompare && compare} />
      </LegendHost.Provider>
    </section>
  )
})
