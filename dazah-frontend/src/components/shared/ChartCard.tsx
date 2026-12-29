import type { ReactNode } from 'react'
import { Card, Empty, type CardProps, type EmptyProps } from 'antd'
import type { EChartsOption } from 'echarts'
import ThemedEChart from './ThemedEChart'
import type { ThemedChartProps } from './useThemedChartProps'

interface ChartCardProps extends Pick<CardProps, 'title' | 'extra' | 'style' | 'styles'> {
  option?: EChartsOption
  height?: number
  chartProps?: Pick<ThemedChartProps, 'opts' | 'notMerge' | 'lazyUpdate' | 'onEvents'>
  emptyProps: Pick<EmptyProps, 'description' | 'image' | 'style'>
  children?: ReactNode
}

export function ChartCard({ option, height = 320, chartProps, emptyProps, children, ...card }: ChartCardProps) {
  return (
    <Card size="small" {...card}>
      {option ? (
        <>
          <ThemedEChart option={option} style={{ height }} {...chartProps} />
          {children}
        </>
      ) : <Empty {...emptyProps} />}
    </Card>
  )
}
