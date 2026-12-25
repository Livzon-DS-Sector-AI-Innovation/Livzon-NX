import { Collapse, Empty, Segmented, Select, theme } from 'antd'
import ThemedEChart from '@/components/shared/ThemedEChart'
import { formatAmount, type WorkbookReport } from '@/lib/api/energy-ledger'
import { trendOption, workbookMetric } from './dashboard-data'
import { readableWorkbookNumber } from './workbook-view'
import { isTemperature } from './workbookQuality'
import styles from './EnergyWorkbookGrid.module.css'

type ChartType = 'line' | 'bar'

export function EnergyWorkbookTrend({ report, field, onFieldChange, chartType, onChartTypeChange }: {
  report: WorkbookReport
  field?: string
  onFieldChange: (field: string) => void
  chartType: ChartType
  onChartTypeChange: (type: ChartType) => void
}) {
  const { token } = theme.useToken()
  const column = report.columns.find(item => item.key === field) ?? report.columns[0]
  if (!column) return null

  const metric = workbookMetric(report, column.key)
  const points = isTemperature(column) ? metric.points : metric.points.map(point => point.value !== null && point.value < 0 ? { ...point, value: null } : point)
  const available = points.filter(point => point.value !== null).length
  const isBar = chartType === 'bar'
  const unit = column.unit || '数值'
  const option = trendOption(column.label, unit, points, metric.reading && !isBar)

  return <section className={styles.trendPanel} aria-label={`${column.label}每日趋势`}>
    <div className={styles.trendControls}>
      <Select
        aria-label="趋势字段"
        showSearch={{ optionFilterProp: 'label' }}
        className={styles.trendField}
        value={column.key}
        options={report.columns.map(item => ({ value: item.key, label: item.label }))}
        onChange={onFieldChange}
      />
      <Segmented
        aria-label="图表类型"
        value={chartType}
        onChange={onChartTypeChange}
        options={[{ label: '折线图', value: 'line' }, { label: '柱状图', value: 'bar' }]}
      />
      <span className={styles.trendCoverage}>有值 {available} / {points.length} 天</span>
    </div>
    {available ? <ThemedEChart
      style={{ height: 'clamp(240px, 40vh, 386px)' }}
      notMerge
      option={{
        ...option,
        animation: false,
        color: [token.colorPrimary],
        tooltip: { trigger: 'axis', confine: true, renderMode: 'richText' },
        grid: { left: 16, right: 22, top: 34, bottom: 50, containLabel: true },
        xAxis: { type: 'category', data: points.map(point => point.date.slice(5)) },
        series: isBar ? [{ name: column.label, type: 'bar', barMaxWidth: 26, data: points.map(point => point.value) }] : option.series,
      }}
    /> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前字段暂无可绘制的数值" />}
    {available > 0 && <Collapse className={styles.trendValues} size="small" ghost items={[{
      key: 'daily-values', label: '查看每日数值',
      children: <dl aria-label={`${column.label}每日数值`}>
        {points.map(point => <div key={point.date}>
          <dt>{point.date}</dt>
          <dd>{point.value === null ? '—' : [readableWorkbookNumber(formatAmount(point.raw)), column.unit].filter(Boolean).join(' ')}</dd>
        </div>)}
      </dl>,
    }]} />}
  </section>
}
