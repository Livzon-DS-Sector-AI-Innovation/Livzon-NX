'use client'

import { useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { BarChartOutlined, CalendarOutlined, LineChartOutlined, PieChartOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Empty, Segmented, Skeleton, Statistic, Tag, Typography, theme } from 'antd'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import { DAILY_USAGE_DATASET, ledgerRequest, reportQuery, type WorkbookReport } from '@/lib/api/energy-ledger'
import { coverageOption, shareOption, trendOption } from './dashboard-data'
import { DAILY_USAGE_GROUPS, STEAM_SHARE_KEY, dashboardPeriods, daysInMonth, displayMetric, excludedDates, formatPercentagePoint, monthlyOption, summarizeMetric, summarizeSteamComposition, type DailyUsageField } from './dashboard-summary'
import { AnnualEnergyOverview } from './AnnualEnergyOverview'
import { EnergyMetricCards } from './EnergyMetricCards'
import { EnergyPeriodSelect } from './EnergyPeriodSelect'
import { resolveMonth } from './energy-period'
import styles from './EnergyDashboard.module.css'

function dailyUsageQuery(year: number, month: number) {
  return reportQuery({ year, month, dataset: DAILY_USAGE_DATASET })
}

// Limit workbook reads across refreshes and discard queued work after a year change.
function createWorkbookQueue() {
  const waiting: (() => void)[] = []
  let active = 0
  return async (query: string, signal: AbortSignal) => {
    if (active >= 3) await new Promise<void>(resolve => waiting.push(resolve))
    else active++
    try {
      signal.throwIfAborted()
      return await ledgerRequest<WorkbookReport>(`/reporting/workbook?${query}`, { signal })
    } finally {
      const next = waiting.shift()
      if (next) next()
      else active--
    }
  }
}

export function EnergyDashboard() {
  const { token } = theme.useToken()
  const params = useSearchParams()
  const client = useQueryClient()
  const period = resolveMonth(new URLSearchParams(params))
  const [readWorkbook] = useState(createWorkbookQueue)
  const [view, setView] = useState(() => Number(params.get('month')) === period.month ? 'monthly' : 'annual')
  const annual = view === 'annual'
  const periods = dashboardPeriods(period.year, period.month)
  const [selected, setSelected] = useState<DailyUsageField['key']>('6')
  const [comparison, setComparison] = useState('total')
  const months = annual
    ? Array.from({ length: 12 }, (_, index) => ({ year: period.year, month: index + 1 }))
    : periods.slice(0, -1)
  const currentQuery = dailyUsageQuery(period.year, period.month)
  const current = useQuery({ queryKey: ['energy-ledger', 'workbook', currentQuery], queryFn: () => ledgerRequest<WorkbookReport>(`/reporting/workbook?${currentQuery}`), staleTime: 60_000, enabled: !annual })
  const history = useQueries({ queries: months.map(value => {
    const query = dailyUsageQuery(value.year, value.month)
    return { queryKey: ['energy-ledger', 'workbook', query], queryFn: ({ signal }: { signal: AbortSignal }) => readWorkbook(query, signal), staleTime: 60_000, enabled: annual || current.data !== undefined }
  }) })
  const requests = [...history, current]
  const data = annual ? undefined : current.data
  const fields = data ? DAILY_USAGE_GROUPS.flatMap(group =>
    group.fields.map(field => ({ field, summary: summarizeMetric(data, field.key) }))
  ) : []
  const active = fields.find(item => item.field.key === selected)
  const boiler = fields.find(item => item.field.key === '2')?.summary
  const supplied = fields.find(item => item.field.key === '3')?.summary
  const composition = boiler && supplied ? summarizeSteamComposition(boiler, supplied) : null
  const coverage = fields.map(({ field, summary }) => ({
    label: field.label,
    available: summary.available,
  }))
  const metric = active?.summary
  const label = active?.field.label
  const ratio = selected === STEAM_SHARE_KEY
  const periodLabel = `${period.month} 月`
  const ratioSummaryLabel = fields.find(item => item.field.key === STEAM_SHARE_KEY)?.summary.numericShare ? '日值均值' : '月占比'
  const steamParts = composition && composition.total > 0 ? composition.parts : []

  function changePeriod(year: number, month: number) {
    const query = new URLSearchParams(params)
    query.set('year', String(year))
    query.set('month', String(month))
    window.history.replaceState(null, '', `/energy?${query}`)
  }

  return <div className={styles.dashboard}>
    <header className={styles.header}>
      <div className={styles.view}>
        <Typography.Title level={3}>能源仪表盘</Typography.Title>
        <Segmented aria-label="仪表盘视图" value={view} onChange={setView}
          options={[{ value: 'annual', label: '年度概览' }, { value: 'monthly', label: '月度概览' }]} />
      </div>
      <div className={styles.controls}>
        <EnergyPeriodSelect hideMonth={annual} year={period.year} month={period.month} onYear={year => changePeriod(year, period.month)} onMonth={month => changePeriod(period.year, month)} />
        <Button icon={<ReloadOutlined aria-hidden />} onClick={() => void client.invalidateQueries({ queryKey: ['energy-ledger', 'workbook'] })} loading={annual ? history.some(query => query.isFetching) : current.isFetching}>刷新</Button>
      </div>
    </header>
    {annual ? <AnnualEnergyOverview year={period.year} queries={history} selected={selected} onSelect={setSelected} onMonth={month => {
      changePeriod(period.year, month)
      setView('monthly')
    }} /> : <section aria-label="月度能源概览" className={styles.overview}>
      <div className={styles.view}>
        <Typography.Title level={4}>{periodLabel}能源概览</Typography.Title>
        <Tag>全月 {daysInMonth(period.year, period.month)} 天</Tag>
      </div>
      {current.isPending && <Skeleton active />}
      {current.isError && !data && <Empty description={current.error.message} />}
      {fields.length > 0 && <EnergyMetricCards selected={selected} onSelect={setSelected}>{field => {
        const summary = fields.find(item => item.field.key === field.key)?.summary
        if (!summary) return null
        const share = field.key === STEAM_SHARE_KEY
        const days = share ? summary.shareDays : summary.available
        return <>
          <span className={styles.metricValue}>{displayMetric(share ? summary.share : summary.total, share)}</span>
          <span className={styles.metricHint}>{share ? ratioSummaryLabel : '月累计'} · {days}/{summary.days} 天</span>
        </>
      }}</EnergyMetricCards>}
    </section>}
    {metric && label && <div className={styles.charts}>
        <Card size="small" title={<span className={styles.chartTitle}><LineChartOutlined aria-hidden />{`${label}每日趋势`}</span>} className={styles.chart}>
          <div className={styles.facts}>
            <Statistic title={ratio ? ratioSummaryLabel : '日均用量'} value={displayMetric(ratio ? metric.share : metric.average, ratio)} />
            <Statistic title={`${ratio ? '最高日占比' : '最高日用量'}${metric.peak ? ` · ${metric.peak.date.slice(5)}` : ''}`} value={displayMetric(metric.peak?.value ?? null, ratio)} />
            <div>
              <Tag>已统计 {metric.available} 天 / 共 {metric.days} 天</Tag>
              {!metric.complete && metric.available > 0 && <div className={styles.metricHint}>{excludedDates(metric)}</div>}
            </div>
          </div>
          <ThemedSeriesChart option={ratio ? {
            ...trendOption(label, '%', metric.points.map(point => ({ ...point, value: point.value === null ? null : point.value * 100 }))),
            tooltip: { trigger: 'axis', valueFormatter: formatPercentagePoint },
          } : trendOption(label, '数值', metric.points)} style={{ height: 250 }} />
        </Card>
        <Card size="small" title={<span className={styles.chartTitle}><PieChartOutlined aria-hidden />蒸汽来源构成</span>}
          extra={composition?.days ? <Tag>同日有效 {composition.days} 天</Tag> : undefined} className={styles.chart}>
          <ThemedSeriesChart option={{
            ...shareOption('蒸汽来源构成', steamParts),
            color: [token.colorPrimary, token.colorInfo],
          }} style={{ height: 224 }} />
          {composition && <div className={styles.compositionValues}>
            {composition.parts.map(({ name, value }) => <div key={name}>
              <Typography.Text type="secondary">{name}</Typography.Text>
              <strong>{displayMetric(composition.days ? value : null)}</strong>
              <Typography.Text type="secondary">{displayMetric(composition.total > 0 ? value / composition.total : null, true)}</Typography.Text>
            </div>)}
          </div>}
        </Card>
        <Card size="small" title={<span className={styles.chartTitle}><BarChartOutlined aria-hidden />{`${label}月度对比`}</span>}
          extra={!ratio ? <Segmented size="small" aria-label="月度对比口径" value={comparison} onChange={setComparison} options={[{ value: 'total', label: '月累计' }, { value: 'average', label: '日均' }]} /> : undefined} className={styles.chart}>
          <ThemedSeriesChart option={monthlyOption(label, requests.map(request => request.data), selected, comparison === 'average', periods)} style={{ height: 260 }} />
        </Card>
        <Card size="small" title={<span className={styles.chartTitle}><CalendarOutlined aria-hidden />数据覆盖</span>} className={styles.chart}>
          <ThemedSeriesChart option={coverageOption(coverage, metric.days, [token.colorPrimary, token.colorBorder])} style={{ height: 260 }} />
        </Card>
      </div>}
  </div>
}
