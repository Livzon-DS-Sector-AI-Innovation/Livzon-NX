'use client'

import { useEffect, useMemo, useState } from 'react'
import { useAppearance } from '@/lib/useAppearance'
import { Button, InputNumber, Select, Segmented, Spin, Table } from 'antd'
import ThemedEChart from '@/components/shared/ThemedEChart'
import styles from './MonitoringBoard.module.css'
import { MONITORING_REFRESH_MS, dischargeStandard } from './monitoringDashboard'

const PAGE_KEY = 'environment:monitoring'
const PERIODS = [
  { label: '日', value: 'day' },
  { label: '周', value: 'week' },
  { label: '月', value: 'month' },
  { label: '季度', value: 'quarter' },
] as const

type Period = (typeof PERIODS)[number]['value']

interface TrendPoint {
  time: string
  factor: string
  code: string
  unit: string
  value: number
  flag_label: string
}

interface TrendFinding {
  time: string
  factor: string
  code: string
  condition: 'anomaly' | 'rising'
  label: string
  text: string
  listed?: string
}

function themeColor(name: string, fallback: string) {
  if (typeof window === 'undefined') return fallback
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback
}

function escapeHtml(value: string) {
  return value.replace(/[&<>"']/g, (char) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char] || char
  ))
}

export function MonitoringTrend({ mn }: { mn?: string }) {
  const { resolved } = useAppearance()
  const [period, setPeriod] = useState<Period>('day')
  const [points, setPoints] = useState<TrendPoint[]>([])
  const [findings, setFindings] = useState<TrendFinding[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string>()
  const [factors, setFactors] = useState<string[]>([])
  const [flags, setFlags] = useState<string[]>([])
  const [minValue, setMinValue] = useState<number | null>(null)
  const [maxValue, setMaxValue] = useState<number | null>(null)

  useEffect(() => {
    if (!mn) return
    let cancelled = false
    const load = (quiet: boolean) => {
      if (!quiet) {
        setLoading(true)
        setError(undefined)
      }
      const params = new URLSearchParams({ mn, period })
      void fetch(`/api/v1/environment/monitoring/trend?${params}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
        .then(async (response) => {
          const body: { data?: { points?: TrendPoint[]; findings?: TrendFinding[] }; message?: string } = await response.json().catch(() => ({}))
          if (!response.ok) throw new Error(body.message || '历史趋势加载失败')
          if (cancelled) return
          setPoints(body.data?.points ?? [])
          setFindings(body.data?.findings ?? [])
          if (quiet) return
          try {
            const explained = new URLSearchParams({ mn, period, explain: 'true' })
            const follow = await fetch(`/api/v1/environment/monitoring/trend?${explained}`, {
              headers: { 'X-Dazah-Page-Key': PAGE_KEY },
            })
            const followBody: { data?: { findings?: TrendFinding[] } } = await follow.json().catch(() => ({}))
            if (!cancelled && follow.ok && followBody.data?.findings) setFindings(followBody.data.findings)
          } catch {
            // 规则结论已经标在图上，模型说明失败时保留它。
          }
        })
        .catch((reason: unknown) => {
          if (cancelled || quiet) return
          setPoints([])
          setFindings([])
          setError(reason instanceof Error ? reason.message : '历史趋势加载失败')
        })
        .finally(() => {
          if (!cancelled && !quiet) setLoading(false)
        })
    }
    load(false)
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return
      load(true)
    }, MONITORING_REFRESH_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [mn, period])

  const filtered = useMemo(() => points.filter((point) => {
    if (factors.length && !factors.includes(point.factor)) return false
    if (flags.length && !flags.includes(point.flag_label)) return false
    if (minValue != null && point.value < minValue) return false
    if (maxValue != null && point.value > maxValue) return false
    return true
  }), [points, factors, flags, minValue, maxValue])

  const markColor = useMemo(() => ({
    rising: themeColor('--color-warning', '#dd5b00'),
    anomaly: themeColor('--color-error', '#e03131'),
    ring: themeColor('--color-canvas', '#ffffff'),
  }), [resolved])
  const visibleKeys = new Set(filtered.map((point) => `${point.time}\0${point.factor}`))
  const visibleFindings = findings.filter((item) => visibleKeys.has(`${item.time}\0${item.factor}`))
  const findingAt = new Map(visibleFindings.map((item) => [`${item.time}\0${item.factor}`, item]))
  const factorOptions = [...new Set(points.map((point) => point.factor))].map((value) => ({ value, label: value }))
  const flagOptions = [...new Set(points.map((point) => point.flag_label).filter(Boolean))].map((value) => ({ value, label: value }))
  const seriesNames = [...new Set(filtered.map((point) => point.factor))]
  const option = {
    tooltip: {
      trigger: 'axis',
      formatter: (params: unknown) => {
        const rows = (Array.isArray(params) ? params : [params]) as Array<{
          marker?: string
          seriesName?: string
          axisValueLabel?: string
          value?: [string, number]
        }>
        const time = rows[0]?.value?.[0] || rows[0]?.axisValueLabel || ''
        const lines = rows.map((item) => `${item.marker || ''}${item.seriesName || ''}：${item.value?.[1] ?? ''}`)
        const notes = visibleFindings
          .filter((item) => item.time === time)
          .map((item) => `${escapeHtml(item.factor)}：${escapeHtml(item.text)}`)
        return [escapeHtml(String(time)), ...lines, ...notes].join('<br/>')
      },
    },
    legend: { type: 'scroll', top: 0 },
    grid: { left: 48, right: 16, top: 36, bottom: 28 },
    xAxis: { type: 'time' },
    yAxis: { type: 'value', scale: true },
    series: seriesNames.map((factor) => ({
      name: factor,
      type: 'line',
      showSymbol: true,
      data: filtered.filter((point) => point.factor === factor).map((point) => {
        const hit = findingAt.get(`${point.time}\0${point.factor}`)
        if (!hit) return { value: [point.time, point.value], symbolSize: filtered.length < 80 ? 4 : 0 }
        return {
          value: [point.time, point.value],
          symbol: 'circle',
          symbolSize: 11,
          itemStyle: {
            color: hit.condition === 'rising' ? markColor.rising : markColor.anomaly,
            borderColor: markColor.ring,
            borderWidth: 1,
          },
        }
      }),
    })),
  }

  const rows = useMemo(() => {
    const byTime = new Map<string, { time: string; values: Record<string, TrendPoint> }>()
    for (const point of filtered) {
      const row = byTime.get(point.time) ?? { time: point.time, values: {} }
      row.values[point.factor] = point
      byTime.set(point.time, row)
    }
    return [...byTime.values()].map((row) => {
      const marks = [...new Set(Object.values(row.values).map((item) => item.flag_label).filter((label) => label && label !== '正常'))]
      const severe = marks.some((label) => label === '故障' || label === '停运' || label === '超限')
      return { ...row, flagText: marks.length ? marks.join('、') : '正常', tone: marks.length === 0 ? 'ok' : severe ? 'bad' : 'warn' }
    })
  }, [filtered])
  const shownFactors = [...new Set(filtered.map((point) => point.factor))]

  function formatNumber(value: number) {
    return String(Math.round(value * 1000) / 1000)
  }

  function exportCsv() {
    const header = ['时间', ...shownFactors.map((factor) => {
      const sample = filtered.find((point) => point.factor === factor)
      const standard = dischargeStandard(sample?.code || '')
      return standard ? `${factor}(标准${standard.text})` : factor
    }), '标记']
    const lines = [
      header.join(','),
      ...rows.map((row) => [
        row.time,
        ...shownFactors.map((factor) => row.values[factor] ? formatNumber(row.values[factor].value) : ''),
        row.flagText,
      ].join(',')),
    ]
    const blob = new Blob([`\uFEFF${lines.join('\n')}`], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `污染源历史-${period}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="m-0 text-base font-semibold text-[var(--color-ink)]">历史趋势</h2>
        <Segmented options={[...PERIODS]} value={period} onChange={(value) => setPeriod(value as Period)} />
      </div>
      {loading ? <Spin /> : null}
      {error ? <p className="text-sm text-[var(--color-error)]">{error}</p> : null}
      {!loading && filtered.length === 0 ? <p className="text-sm text-[var(--color-slate)]">该范围内没有历史数据</p> : null}
      {filtered.length > 0 ? <ThemedEChart option={option} style={{ height: 280 }} notMerge lazyUpdate /> : null}
      {filtered.length > 0 ? (
        <div className={styles.findings}>
          <p className={styles.findingHint}>圆点标在超出全部历史趋势线正负 6 倍标准差的位置。趋势线随数据增加重算，图上只显示测点。趋势线高于标准时按标准判断。</p>
          {visibleFindings.filter((item) => item.listed !== '0').length === 0 ? <p className={styles.findingEmpty}>这段历史没有需要关注的趋势</p> : visibleFindings.filter((item) => item.listed !== '0').slice().reverse().map((item) => (
            <p key={`${item.time}-${item.code}-${item.condition}`} className={styles.finding}>
              <span>{item.time}</span>
              <span>{item.factor}</span>
              <span className={item.condition === 'rising' ? styles.flagWarn : styles.flagBad}>{item.label}</span>
              <span>{item.text}</span>
            </p>
          ))}
        </div>
      ) : null}
      <div className="mb-2 mt-3 flex flex-wrap items-center gap-2">
        <Select
          mode="multiple"
          allowClear
          placeholder="因子"
          aria-label="因子"
          className="min-w-40"
          options={factorOptions}
          value={factors}
          onChange={setFactors}
        />
        <Select
          mode="multiple"
          allowClear
          placeholder="标记"
          aria-label="标记"
          className="min-w-28"
          options={flagOptions}
          value={flags}
          onChange={setFlags}
        />
        <InputNumber aria-label="最小值" placeholder="最小值" value={minValue} onChange={setMinValue} />
        <InputNumber aria-label="最大值" placeholder="最大值" value={maxValue} onChange={setMaxValue} />
        <Button onClick={exportCsv} disabled={!filtered.length}>导出筛选结果</Button>
      </div>
      <Table
        className={styles.ledger}
        size="middle"
        rowKey="time"
        dataSource={rows}
        scroll={{ x: true }}
        pagination={{ pageSize: 12, showSizeChanger: false }}
        rowClassName={(row) => row.tone === 'bad' ? styles.rowBad : row.tone === 'warn' ? styles.rowWarn : ''}
        columns={[
          { title: '时间', dataIndex: 'time', fixed: 'left', width: 168 },
          ...shownFactors.map((factor) => {
            const sample = filtered.find((point) => point.factor === factor)
            const standard = dischargeStandard(sample?.code || '')
            return {
              title: (
                <span className={styles.colHead}>
                  <span>
                    {factor}
                    <span className={styles.code}>{sample?.unit}</span>
                  </span>
                  {standard ? (
                    <span className={styles.colStandard}>
                      标准 {standard.text}
                      {standard.detail ? <span className={styles.code}>{standard.detail}</span> : null}
                    </span>
                  ) : null}
                </span>
              ),
              align: 'right' as const,
              render: (_: unknown, row: (typeof rows)[number]) => {
                const item = row.values[factor]
                return item ? formatNumber(item.value) : '—'
              },
            }
          }),
          {
            title: '标记',
            fixed: 'right' as const,
            width: 88,
            render: (_: unknown, row: (typeof rows)[number]) => (
              <span className={row.tone === 'bad' ? styles.flagBad : row.tone === 'warn' ? styles.flagWarn : undefined}>{row.flagText}</span>
            ),
          },
        ]}
        locale={{ emptyText: loading ? '加载中' : '该范围内没有历史数据' }}
      />
    </section>
  )
}
