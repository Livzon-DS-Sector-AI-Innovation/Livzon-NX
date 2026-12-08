'use client'

import type { Ref } from 'react'
import ReactECharts from 'echarts-for-react'
import { useThemedChartProps, type ThemedChartProps } from './useThemedChartProps'

type ThemedEChartProps = ThemedChartProps & {
  ref?: Ref<ReactECharts>
}

export default function ThemedEChart({ ref, ...props }: ThemedEChartProps) {
  return <ReactECharts {...useThemedChartProps(props)} ref={ref} />
}
