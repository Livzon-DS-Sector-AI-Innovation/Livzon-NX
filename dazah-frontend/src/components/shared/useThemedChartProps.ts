'use client'

import { useMemo } from 'react'
import type { EChartsReactProps } from 'echarts-for-react'
import { useAppearance } from '@/lib/useAppearance'
import { adaptChartAppearance } from '@/lib/chartAppearance'
import { registerAgentChart } from '@/lib/agent-chart-data'

export type ThemedChartProps = Omit<EChartsReactProps, 'option' | 'echarts'> & {
  option: unknown
}

export function useThemedChartProps({ option, theme, onChartReady, ...props }: ThemedChartProps) {
  const { resolved } = useAppearance()
  const adapted = useMemo(() => option && typeof option === 'object'
    ? adaptChartAppearance(option, resolved) : {}, [option, resolved])

  return {
    ...props,
    option: adapted,
    theme: resolved === 'dark' ? 'dark' : theme,
    'data-agent-chart-loading': props.showLoading ? true : undefined,
    onChartReady: (chart: Parameters<NonNullable<EChartsReactProps['onChartReady']>>[0]) => {
      registerAgentChart(chart)
      onChartReady?.(chart)
    },
  }
}
