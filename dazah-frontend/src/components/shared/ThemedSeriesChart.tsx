'use client'

import * as echarts from 'echarts/core'
import { BarChart, LineChart, PieChart } from 'echarts/charts'
import {
  AriaComponent, DataZoomComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent,
} from 'echarts/components'
import { LegacyGridContainLabel } from 'echarts/features'
import { CanvasRenderer } from 'echarts/renderers'
import EChartsReactCore from 'echarts-for-react/lib/core'
import { useThemedChartProps, type ThemedChartProps } from './useThemedChartProps'

echarts.use([
  BarChart, LineChart, PieChart, AriaComponent, DataZoomComponent, GridComponent,
  LegendComponent, MarkLineComponent, TooltipComponent, LegacyGridContainLabel, CanvasRenderer,
])

export default function ThemedSeriesChart(props: ThemedChartProps) {
  return <EChartsReactCore {...useThemedChartProps(props)} echarts={echarts} />
}
