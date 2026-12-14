'use client'

import { useState } from 'react'
import { Modal } from 'antd'
import ThemedEChart from '@/components/shared/ThemedEChart'
import { useAppearance } from '@/lib/useAppearance'
import styles from './InspectionCurves.module.css'

export interface SeriesPoint {
  date: string
  value: number
  outlier?: boolean
  trend?: boolean
}

export interface NumericSeries {
  name: string
  unit: string
  standard?: string
  limits?: number[]
  points: SeriesPoint[]
}

export interface StatusPoint {
  date: string
  value: string
  tone: string
}

export interface StatusSeries {
  name: string
  points: StatusPoint[]
}

function formatValue(value: number) {
  const abs = Math.abs(value)
  const digits = abs >= 100 ? 1 : 2
  return new Intl.NumberFormat('zh-CN', {
    maximumFractionDigits: digits,
    minimumFractionDigits: 0,
  }).format(value)
}

function formatDelta(value: number) {
  const sign = value > 0 ? '+' : ''
  return `${sign}${formatValue(value)}`
}

function titleOf(name: string, unit: string) {
  return unit && name.endsWith(unit) ? name.slice(0, -unit.length) : name
}

export function isRuntime(name: string) {
  return name.includes('已运行小时') || name.includes('运行时间') || name.includes('时长')
}

export function hiddenReading(name: string, workshop = '') {
  return isRuntime(name)
    || name.includes('环保螺旋板')
    || name.includes('螺旋板温度是否超标')
    || (workshop.includes('203') && name.includes('还原电位'))
}

function outlierWord(series: NumericSeries) {
  return series.standard ? '超出标准' : '超出趋势'
}

function alertText(series: NumericSeries) {
  const breaches = series.points.filter((point) => point.outlier).length
  const trends = series.points.filter((point) => point.trend).length
  const parts: string[] = []
  if (breaches > 0) parts.push(`${breaches} 个${outlierWord(series)}`)
  if (trends > 0) parts.push(`${trends} 个超出趋势`)
  return parts.join(' · ')
}

function latestTone(points: StatusPoint[]) {
  for (let index = points.length - 1; index >= 0; index -= 1) {
    if (points[index]?.value) return points[index]
  }
  return points[points.length - 1]
}

function formatAxis(value: number) {
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 }).format(value)
}

function yExtent(points: SeriesPoint[], limits: number[]) {
  const values = [...points.map((point) => point.value), ...limits]
  const min = Math.min(...values)
  const max = Math.max(...values)
  const pad = (max - min) * 0.12 || 1
  return { min: min - pad, max: max + pad }
}

function standardLines(limits: number[], showLabel: boolean) {
  return {
    markLine: {
      silent: true,
      symbol: 'none',
      data: limits.map((value) => ({
        yAxis: value,
        label: { show: showLabel, formatter: String(value), color: '#e03131', fontSize: 11 },
        lineStyle: { color: '#e03131', type: 'dashed', width: 1 },
      })),
    },
  }
}

function detailOption(series: NumericSeries, color: string) {
  const limits = series.limits ?? []
  return {
    animationDuration: 480,
    grid: { left: 52, right: showLimitLabel(limits) ? 56 : 24, top: 24, bottom: 32 },
    tooltip: {
      trigger: 'axis',
      backgroundColor: 'var(--color-canvas)',
      borderColor: 'var(--color-hairline)',
      textStyle: { color: 'var(--color-ink)' },
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: series.points.map((point) => point.date.slice(5)),
      axisLine: { lineStyle: { color: 'var(--color-hairline)' } },
      axisTick: { show: false },
      axisLabel: { color: 'var(--color-slate)', fontSize: 12 },
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value',
      scale: false,
      ...yExtent(series.points, limits),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: 'var(--color-slate)', fontSize: 12, formatter: formatAxis },
      splitLine: { lineStyle: { color: 'var(--color-hairline-soft)' } },
    },
    series: [
      {
        type: 'line',
        name: series.name,
        data: series.points.map((point) => point.value),
        smooth: 0.25,
        symbol: 'none',
        lineStyle: { width: 2.5, color },
        ...standardLines(limits, true),
      },
      markedSeries(
        series.points,
        10,
        true,
        series.standard ? '超出标准' : '超出趋势',
        '#e03131',
        (point) => Boolean(point.outlier),
      ),
      markedSeries(series.points, 10, true, '超出趋势', '#e8590c', (point) => Boolean(point.trend)),
    ],
  }
}

function markedSeries(
  points: SeriesPoint[],
  size: number,
  shortDate: boolean,
  label: string,
  color: string,
  pick: (point: SeriesPoint) => boolean,
) {
  return {
    type: 'scatter',
    name: label,
    data: points
      .filter(pick)
      .map((point) => [shortDate ? point.date.slice(5) : point.date, point.value]),
    symbolSize: size,
    itemStyle: { color },
    z: 4,
  }
}

function showLimitLabel(limits: number[]) {
  return limits.length > 0
}

function sparkOption(series: NumericSeries, color: string) {
  const limits = series.limits ?? []
  return {
    animationDuration: 480,
    grid: { left: 0, right: 0, top: 8, bottom: 0 },
    xAxis: {
      type: 'category',
      show: false,
      boundaryGap: false,
      data: series.points.map((point) => point.date),
    },
    yAxis: { type: 'value', show: false, scale: false, ...yExtent(series.points, limits) },
    series: [
      {
        type: 'line',
        data: series.points.map((point) => point.value),
        smooth: 0.35,
        symbol: 'none',
        lineStyle: { width: 2, color },
        ...standardLines(limits, false),
      },
      markedSeries(
        series.points,
        7,
        false,
        series.standard ? '超出标准' : '超出趋势',
        '#e03131',
        (point) => Boolean(point.outlier),
      ),
      markedSeries(series.points, 7, false, '超出趋势', '#e8590c', (point) => Boolean(point.trend)),
    ],
  }
}

export function InspectionCurves({
  workshop,
  numeric,
  status,
}: {
  workshop: string
  numeric: NumericSeries[]
  status: StatusSeries[]
}) {
  const { resolved } = useAppearance()
  const color = resolved === 'dark' ? '#a99bf5' : '#5645d4'
  const readings = numeric.filter((series) => !hiddenReading(series.name, workshop))
  const states = status.filter((series) => !hiddenReading(series.name, workshop))
  const [opened, setOpened] = useState<NumericSeries | null>(null)

  return (
    <div className={styles.board}>
      {readings.length === 0 ? (
        <p className={styles.emptyNote}>
          {workshop === '热动站' ? '热动站没有数值列' : '该车间没有数值列'}
        </p>
      ) : (
        <>
          <h2 className={styles.sectionLabel}>数值</h2>
          <div className={styles.metrics}>
            {readings.map((series) => {
              const latest = series.points[series.points.length - 1]
              const previous = series.points[series.points.length - 2]
              const delta = latest && previous ? latest.value - previous.value : null
              const marks = alertText(series)
              return (
                <button
                  key={series.name}
                  type="button"
                  className={styles.card}
                  disabled={!latest}
                  onClick={() => latest && setOpened(series)}
                >
                  <span className={styles.name}>{titleOf(series.name, series.unit)}</span>
                  {latest ? (
                    <>
                      <span className={styles.valueRow}>
                        <span className={styles.value}>{formatValue(latest.value)}</span>
                        {series.unit ? <span className={styles.unit}>{series.unit}</span> : null}
                      </span>
                      <p className={styles.delta}>
                        {series.standard ? `标准 ${series.standard} · ` : null}
                        {delta === null ? latest.date : `较上次 ${formatDelta(delta)} · ${latest.date}`}
                        {marks ? <span className={styles.alert}> · {marks}</span> : null}
                      </p>
                      <ThemedEChart option={sparkOption(series, color)} style={{ height: 64, width: '100%' }} />
                    </>
                  ) : (
                    <p className={styles.emptyNote}>该时段没有数值</p>
                  )}
                </button>
              )
            })}
          </div>
          <Modal
            open={Boolean(opened)}
            title={opened?.name}
            footer={null}
            width={880}
            destroyOnHidden
            onCancel={() => setOpened(null)}
          >
            {opened && opened.points.length > 0 ? (
              <>
                <p className={styles.range}>
                  {opened.points[0]?.date} 至 {opened.points[opened.points.length - 1]?.date}
                  {opened.standard ? ` · 标准 ${opened.standard}` : ''}
                  {alertText(opened) ? ` · ${alertText(opened)}` : ''}
                </p>
                <ThemedEChart option={detailOption(opened, color)} style={{ height: 420 }} />
              </>
            ) : null}
          </Modal>
        </>
      )}
      {states.length > 0 ? <h2 className={styles.sectionLabel}>状态</h2> : null}
      <div className={styles.statusGrid}>
        {states.map((series) => {
          const current = latestTone(series.points)
          const recent = series.points.slice(-21)
          const tone = current?.tone || 'empty'
          const valueClass = {
            normal: styles.valueNormal,
            abnormal: styles.valueAbnormal,
            neutral: styles.valueNeutral,
            empty: styles.valueEmpty,
          }[tone] || styles.valueEmpty
          const dotClass = {
            normal: styles.dotNormal,
            abnormal: styles.dotAbnormal,
            neutral: styles.dotNeutral,
            empty: styles.dotEmpty,
          }
          return (
            <section key={series.name} className={styles.statusCard}>
              <h3 className={styles.statusName}>{series.name}</h3>
              <span className={`${styles.statusValue} ${valueClass}`}>
                {current?.value || '空'}
              </span>
              <div className={styles.dots}>
                {recent.map((point) => (
                  <span
                    key={`${series.name}-${point.date}`}
                    title={`${point.date} ${point.value || '空'}`}
                    className={`${styles.dot} ${dotClass[point.tone as keyof typeof dotClass] || styles.dotEmpty}`}
                  />
                ))}
              </div>
            </section>
          )
        })}
      </div>
    </div>
  )
}
