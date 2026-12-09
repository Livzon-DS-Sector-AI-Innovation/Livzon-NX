import { createContext, memo, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Button, Slider, Space, Switch, theme, Typography } from 'antd'
import type { EChartsOption, LineSeriesOption } from 'echarts'
import dayjs from 'dayjs'
import { getScheduleDailySummary, type ScheduleDailyQueryParams } from '@/actions/production'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import type { ScheduleDailyOverview } from '@/types/production'
import { compareYieldDays, yieldPoints, type YieldComparisonDay, type YieldPoint } from './scheduleYieldTrendData'
import styles from './ScheduleTrackingViews.module.css'

const windowSize = 20
const emptyMessage = '当前筛选范围内暂无已录入放罐日期和单批产量的记录'
const formatKg = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
type TrendProps = { data: ScheduleDailyOverview; query: ScheduleDailyQueryParams }
const LegendHost = createContext<HTMLDivElement | null>(null)

function amountText(amount: YieldComparisonDay['current']) {
  return amount ? formatKg.format(amount.sum / amount.count) + ' kg（' + amount.count + ' 批）' : '无记录'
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

function TrendChart({ labels, series, description }: {
  labels: string[]; series: LineSeriesOption[]; description?: string
}) {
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
      <ThemedSeriesChart option={option} notMerge style={{ height: 205 }} />
    </>
  )
}

function YearComparison({ points, query, from, to }: {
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
        source: points, attempt, prior: result.code === 200 ? yieldPoints(result.data) : null,
      })
    }).catch(() => {
      if (active) setResponse({ source: points, attempt, prior: null })
    })
    return () => { active = false }
  }, [attempt, bounded, hasPriorDates, priorFrom, priorTo, points, query])

  const loaded = response?.source === points && response.attempt === attempt
  const prior = bounded && hasPriorDates ? (loaded ? response.prior : undefined) : points
  const days = useMemo(() => compareYieldDays(points, prior ?? [], from, to), [from, points, prior, to])
  const series = (['current', 'prior'] as const).map((period): LineSeriesOption => ({
    name: period === 'current' ? '本期平均单批产量' : '去年同期平均单批产量',
    lineStyle: { type: period === 'current' ? 'solid' : 'dashed' },
    symbol: period === 'current' ? 'circle' : 'diamond',
    data: days.map(day => {
      const amount = day[period]
      return amount ? amount.sum / amount.count : null
    }),
    tooltip: { valueFormatter: (_, index) => amountText(days[index]?.[period]) },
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
    day.date + '，本期' + amountText(day.current) + '，去年同期' + amountText(day.prior),
  ).join('。')
  return (
    <>
      <div className={styles.comparisonPeriod}>
        {from} 至 {to} · {hasPriorDates ? '对比 ' + priorFrom + ' 至 ' + priorTo : '去年无对应日期'}
      </div>
      {days.length > 0 && <TrendChart labels={days.map(day => day.date)} series={series} description={description} />}
      {typeof status === 'string' ? <Typography.Text type="secondary">{status}</Typography.Text> : status}
    </>
  )
}

function TrendWindow({ data, query, compare }: TrendProps & { compare: boolean }) {
  const points = useMemo(() => yieldPoints(data), [data])
  const [selection, setSelection] = useState<number[] | null>(null)
  const last = points.length - 1
  const end = Math.min(selection?.[1] ?? last, last)
  const start = Math.max(0, Math.min(selection?.[0] ?? end - windowSize + 1, end))
  const visible = points.slice(start, end + 1)
  const from = query.date_from ?? points[start]?.date
  const to = query.date_to ?? points[end]?.date
  return (
    <>
      {compare && from && to ? (
        <YearComparison points={points} query={query} from={from} to={to} />
      ) : visible.length ? (
        <TrendChart labels={visible.map(p => p.date + ' · ' + p.batch)}
          series={[{ name: '单批放罐产量', data: visible.map(p => p.kg) }]} />
      ) : <Typography.Text type="secondary">{emptyMessage}</Typography.Text>}
      {points.length > windowSize && (!compare || !query.date_from) && (
        <div className={styles.trendWindow}>
          <Slider range={{ draggableTrack: true }} min={0} max={last} value={[start, end]}
            onChange={setSelection} ariaLabelForHandle={['起始批次', '结束批次']}
            tooltip={{ formatter: i => i == null ? '' : points[i]?.date + ' · ' + points[i]?.batch }} />
          <Typography.Text type="secondary">第 {start + 1}–{end + 1} 批 / 共 {points.length} 批</Typography.Text>
        </div>
      )}
    </>
  )
}

export default memo(function ScheduleYieldTrend({ data, query }: TrendProps) {
  const [compare, setCompare] = useState(false)
  const [legendHost, setLegendHost] = useState<HTMLDivElement | null>(null)
  const canCompare = !query.batch_no
  return (
    <section className={styles.trend} aria-label="产量趋势">
      <div className={styles.trendHeader}>
        <h3>产量趋势</h3>
        <div className={styles.trendControls}>
          {!canCompare && <Typography.Text type="secondary">清除批号后可对比去年同期</Typography.Text>}
          <div ref={setLegendHost} className={styles.legendHost} />
          <label>对比去年同期 <Switch size="small" aria-label="对比去年同期" disabled={!canCompare}
            checked={canCompare && compare} onChange={setCompare} /></label>
        </div>
      </div>
      <LegendHost.Provider value={legendHost}>
        <TrendWindow key={JSON.stringify(query)} data={data} query={query} compare={canCompare && compare} />
      </LegendHost.Provider>
    </section>
  )
})
