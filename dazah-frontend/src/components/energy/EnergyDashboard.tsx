'use client'

import { useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { BarChartOutlined, CalendarOutlined, FireOutlined, LineChartOutlined, PieChartOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { Button, Card, Empty, Segmented, Skeleton, Statistic, Tag, Typography, theme } from 'antd'
import ThemedEChart from '@/components/shared/ThemedEChart'
import { DAILY_USAGE_DATASET, ledgerRequest, reportQuery, type WorkbookReport } from '@/lib/api/energy-ledger'
import { coverageOption, shareOption, trendOption } from './dashboard-data'
import { DAILY_USAGE_GROUPS, STEAM_SHARE_KEY, dashboardPeriods, displayMetric, monthlyOption, summarizeMetric, summarizeSteamComposition, type DailyUsageField } from './dashboard-summary'
import { EnergyPeriodSelect } from './EnergyPeriodSelect'
import { resolveMonth } from './energy-period'
import styles from './EnergyDashboard.module.css'

function dailyUsageQuery(year: number, month: number) {
  return reportQuery({ year, month, dataset: DAILY_USAGE_DATASET })
}

function knownUnit(unit: string | undefined) {
  return unit && !['待确认', '原表数值单位'].includes(unit) ? unit : undefined
}

export function EnergyDashboard() {
  const { token } = theme.useToken()
  const params = useSearchParams()
  const client = useQueryClient()
  const period = resolveMonth(new URLSearchParams(params))
  const periods = dashboardPeriods(period.year, period.month)
  const [selected, setSelected] = useState<DailyUsageField['key']>('6')
  const [comparison, setComparison] = useState('total')
  const currentQuery = dailyUsageQuery(period.year, period.month)
  const current = useQuery({ queryKey: ['energy-ledger', 'workbook', currentQuery], queryFn: () => ledgerRequest<WorkbookReport>(`/reporting/workbook?${currentQuery}`), staleTime: 60_000 })
  const history = useQueries({ queries: periods.slice(0, -1).map(value => {
    const query = dailyUsageQuery(value.year, value.month)
    return { queryKey: ['energy-ledger', 'workbook', query], queryFn: () => ledgerRequest<WorkbookReport>(`/reporting/workbook?${query}`), staleTime: 60_000, enabled: Boolean(current.data?.columns.length) }
  }) })
  const requests = [...history, current]
  const data = current.data
  const groups = data?.columns.length ? DAILY_USAGE_GROUPS.map(group => ({
    label: group.label,
    fields: group.fields.map(field => ({ field, summary: summarizeMetric(data, field.key) })),
  })) : []
  const fields = groups.flatMap(group => group.fields)
  const active = fields.find(item => item.field.key === selected)
  const boiler = fields.find(item => item.field.key === '2')?.summary
  const supplied = fields.find(item => item.field.key === '3')?.summary
  const composition = boiler && supplied ? summarizeSteamComposition(boiler, supplied) : null
  const coverage = fields.filter(item => item.summary.column).map(({ field, summary }) => ({
    label: field.label,
    available: summary.available,
  }))
  const metric = active?.summary
  const label = active?.field.label
  const ratio = selected === STEAM_SHARE_KEY
  const periodLabel = `${period.month} 月`
  const sourceUnit = metric?.unit ?? '待确认'
  const unit = knownUnit(sourceUnit)
  const comparisonAvailable = requests.some(({ data: report }) => {
    if (!report) return false
    const summary = summarizeMetric(report, selected)
    return summary.unit === sourceUnit && (ratio ? summary.share : summary.total) !== null
  })

  function changePeriod(year: number, month: number) {
    const query = new URLSearchParams(params)
    query.set('year', String(year))
    query.set('month', String(month))
    window.history.replaceState(null, '', `/energy?${query}`)
  }

  return <div className={styles.dashboard}>
    <header className={styles.header}>
      <Typography.Title level={3}>能源仪表盘</Typography.Title>
      <div className={styles.controls}>
        <EnergyPeriodSelect year={period.year} month={period.month} onYear={year => changePeriod(year, period.month)} onMonth={month => changePeriod(period.year, month)} />
        <Button icon={<ReloadOutlined aria-hidden />} onClick={() => void client.invalidateQueries({ queryKey: ['energy-ledger', 'workbook'] })} loading={current.isFetching}>刷新</Button>
      </div>
    </header>
    <section aria-label="月度能源概览" className={styles.overview}>
      <Typography.Title level={4}>{periodLabel}能源概览</Typography.Title>
      {current.isPending && <Skeleton active />}
      {current.isError && !data && <Empty description={current.error.message} />}
      {data && !data.columns.length && <Empty description={`${period.year} 年 ${period.month} 月暂无已配置的能源字段`} />}
      {groups.length > 0 && <div className={styles.metricGroups}>{groups.map((group, index) =>
        <section key={group.label} aria-label={group.label} className={styles.metricGroup}>
          <Typography.Title level={5} className={styles.groupHeading}>
            {index === 0 ? <FireOutlined aria-hidden /> : <ThunderboltOutlined aria-hidden />}
            {group.label}
          </Typography.Title>
          <div className={`${styles.metrics} ${index === 0 ? styles.steamMetrics : styles.otherMetrics}`}>
            {group.fields.map(({ field, summary }) => {
              const share = field.key === STEAM_SHARE_KEY
              const fieldUnit = knownUnit(summary.unit)
              const days = share ? summary.shareDays : summary.available
              return <Button type="text" key={field.key} className={styles.metric} aria-pressed={selected === field.key} onClick={() => setSelected(field.key)}>
                <span className={styles.metricLabel}>{field.label}</span>
                <span className={styles.metricValue}>{displayMetric(share ? summary.share : summary.total, share)}{!share && fieldUnit && <span className={styles.metricUnit}>{fieldUnit}</span>}</span>
                <span className={styles.metricHint}>{share ? '月占比' : '月累计'} · {days} 天</span>
              </Button>
            })}
          </div>
        </section>
      )}</div>}
    </section>
    {metric && label && <div className={styles.charts}>
        <Card size="small" title={<span className={styles.chartTitle}><LineChartOutlined aria-hidden />{`${label}每日趋势`}</span>} className={styles.chart}>
          <div className={styles.facts}>
            <Statistic title={ratio ? '本月占比' : '日均用量'} value={displayMetric(ratio ? metric.share : metric.average, ratio)} suffix={ratio ? undefined : unit} />
            <Statistic title={`${ratio ? '最高日占比' : '最高日用量'}${metric.peak ? ` · ${metric.peak.date.slice(5)}` : ''}`} value={displayMetric(metric.peak?.value ?? null, ratio)} suffix={ratio ? undefined : unit} />
            <Tag>已统计 {metric.available} 天</Tag>
          </div>
          {metric.available ? <ThemedEChart option={trendOption(label, unit ?? '数值', ratio ? metric.points.map(point => ({ ...point, value: point.value === null ? null : point.value * 100 })) : metric.points)} style={{ height: 250 }} /> : <Empty className={styles.emptyChart} description="本月暂无有效日数据" />}
        </Card>
        <Card size="small" title={<span className={styles.chartTitle}><PieChartOutlined aria-hidden />蒸汽来源构成</span>}
          extra={composition?.days ? <Tag>同日有效 {composition.days} 天</Tag> : undefined} className={styles.chart}>
          {composition && composition.total > 0 ? <>
            <ThemedEChart option={{
              ...shareOption('蒸汽来源构成', composition.parts),
              color: [token.colorPrimary, token.colorInfo],
            }} style={{ height: 224 }} />
            <div className={styles.compositionValues}>
              {composition.parts.map(({ name, value }) => <div key={name}>
                <Typography.Text type="secondary">{name}</Typography.Text>
                <strong>{displayMetric(value)}{knownUnit(boiler?.unit) && <span className={styles.metricUnit}>{knownUnit(boiler?.unit)}</span>}</strong>
                <Typography.Text type="secondary">{displayMetric(value / composition.total, true)}</Typography.Text>
              </div>)}
            </div>
          </> : <Empty className={styles.emptyChart} description="暂无可对比的蒸汽来源用量" />}
        </Card>
        <Card size="small" title={<span className={styles.chartTitle}><BarChartOutlined aria-hidden />{`${label}月度对比`}</span>}
          extra={!ratio ? <Segmented size="small" aria-label="月度对比口径" value={comparison} onChange={setComparison} options={[{ value: 'total', label: '月累计' }, { value: 'average', label: '日均' }]} /> : undefined} className={styles.chart}>
          {comparisonAvailable ? <ThemedEChart option={monthlyOption(label, sourceUnit, requests.map(request => request.data), selected, comparison === 'average', periods)} style={{ height: 260 }} /> : <Empty className={styles.emptyChart} description="暂无月度对比数据" />}
        </Card>
        <Card size="small" title={<span className={styles.chartTitle}><CalendarOutlined aria-hidden />数据覆盖</span>} className={styles.chart}>
          <ThemedEChart option={coverageOption(coverage, metric.days, [token.colorPrimary, token.colorBorder])} style={{ height: 260 }} />
        </Card>
      </div>}
  </div>
}
