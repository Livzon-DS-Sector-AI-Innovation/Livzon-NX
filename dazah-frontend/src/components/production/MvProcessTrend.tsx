'use client'

import { useMemo } from 'react'
import { Card, theme, Typography } from 'antd'
import type { EChartsOption } from 'echarts'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import { mvProcessSeries, type MvProcessGroup } from '@/lib/mv-process-series'

type Values = Record<string, string | number | null | undefined>

function ProcessChart({ series, metric, color, emptyText }: {
  series: ReturnType<typeof mvProcessSeries>[number]
  metric: string
  color: string
  emptyText: string
}) {
  const option = useMemo<EChartsOption>(() => ({
    animation: false,
    aria: { enabled: true, label: { description: `${series.title} ${metric}实测曲线` } },
    color: [color],
    tooltip: {
      trigger: 'axis',
      confine: true,
      renderMode: 'richText',
      valueFormatter: (_, index) => String(series.points[index]?.raw ?? '无记录'),
    },
    grid: { left: 16, right: 18, top: 16, bottom: 46, containLabel: true },
    xAxis: {
      type: 'category',
      name: '原表记录时点',
      nameLocation: 'middle',
      nameGap: 27,
      boundaryGap: false,
      data: series.points.map(point => point.label),
      axisLabel: { hideOverlap: true, margin: 11 },
    },
    yAxis: {
      type: 'value',
      name: ['补甘油量', '补豆油', '补糖量'].includes(metric) ? 'L' : undefined,
      axisLabel: {
        show: series.hasValues,
        formatter: series.percentages ? '{value}%' : '{value}',
      },
      splitLine: { show: series.hasValues },
      scale: true,
    },
    series: [{
      type: 'line',
      name: metric,
      data: series.points.map(point => point.value),
      symbol: 'circle',
      symbolSize: 7,
      showSymbol: true,
      connectNulls: false,
      smooth: false,
      lineStyle: { width: 2 },
    }],
  }), [color, metric, series])

  return (
    <Card size="small" title={series.title} styles={{ body: { padding: 8 } }}>
      <div className="relative">
        <ThemedSeriesChart option={option} notMerge style={{ height: 240 }} />
        {!series.hasValues && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center pb-10">
            <Typography.Text type="secondary">{emptyText}</Typography.Text>
          </div>
        )}
      </div>
    </Card>
  )
}

export default function MvProcessTrend({ metric, groups, values, emptyText }: {
  metric: string
  groups: readonly MvProcessGroup[]
  values: Values
  emptyText: string
}) {
  const results = useMemo(() => mvProcessSeries(groups, values)
    .filter(series => series.points.length > 0), [groups, values])
  const { token } = theme.useToken()
  if (results.length === 0) return <Typography.Text type="secondary">{emptyText}</Typography.Text>

  return (
    <div className={results.length > 1 ? 'grid grid-cols-1 gap-3 lg:grid-cols-2' : undefined}>
      {results.map((series, index) => (
        <ProcessChart
          key={series.title}
          metric={metric}
          series={series}
          color={index === 0 ? token.colorPrimary : token.colorSuccess}
          emptyText={emptyText}
        />
      ))}
    </div>
  )
}
