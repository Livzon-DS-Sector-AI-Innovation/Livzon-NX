'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { Modal } from 'antd'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import { getUserErrorMessage } from '@/lib/user-error'
import styles from './EnvironmentHome.module.css'

const PAGE_KEY = 'environment:home'
const REFRESH_MS = 60_000

type SectionStatus = 'ready' | 'empty' | 'unbound' | 'unsynced' | 'unavailable'

interface HourPoint {
  time: string
  value: number | null
  flag_label: string
  result?: string
  over?: boolean
  percent: number | null
}

interface FactorSeries {
  code: string
  name: string
  unit: string
  standard: string
  low: number | null
  high: number | null
  points: HourPoint[]
}

interface StationBlock {
  mn: string
  name: string
  is_online: boolean
  attention: boolean
  factors: FactorSeries[]
}

interface HazardItem {
  tab: string
  date: string
  workshop: string
  content: string
  level: string
  progress: string
  owner: string
}

interface HazardTab {
  name: string
  open_count: number
  major_count: number
  counts: Record<string, number>
  items: HazardItem[]
}

interface InspectionItem {
  workshop: string
  position: string
  date: string
  text: string
}

interface Overview {
  monitoring: {
    status: SectionStatus
    online_count: number
    station_count: number
    attention_count: number
    stations: StationBlock[]
  }
  hazards: {
    status: SectionStatus
    open_count: number
    major_count: number
    tabs: HazardTab[]
  }
  inspections: {
    status: SectionStatus
    recorded_count: number
    workshop_count: number
    exception_count: number
    items: InspectionItem[]
  }
}

type Detail =
  | { kind: 'stations'; title: string; stations: StationBlock[] }
  | { kind: 'hazards'; items: HazardItem[] }
  | { kind: 'inspections' }

function pointResult(point: HourPoint): string {
  if (point.result) return point.result
  return point.over ? '超标' : '正常'
}

function isOverview(value: unknown): value is Overview {
  return Boolean(value && typeof value === 'object' && 'monitoring' in value && 'hazards' in value && 'inspections' in value)
}

function statusCopy(section: 'hazards' | 'inspections', status: SectionStatus): string {
  if (section === 'hazards' && status === 'unbound') return '尚未在环保设置中绑定隐患台账'
  if (section === 'hazards' && status === 'unsynced') return '隐患台账尚未同步'
  if (section === 'inspections' && status === 'unbound') return '尚未在环保设置中绑定巡查台账'
  if (section === 'inspections' && status === 'unsynced') return '巡查台账尚未同步'
  if (section === 'inspections' && status === 'unavailable') return '巡查记录暂时读不到'
  return ''
}

function themeColor(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value || fallback
}

export function EnvironmentHome() {
  const [overview, setOverview] = useState<Overview | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [section, setSection] = useState<'monitoring' | 'hazards'>('monitoring')
  const [stationMn, setStationMn] = useState<string>()
  const [factorCode, setFactorCode] = useState<string | null>(null)
  const [hazardTab, setHazardTab] = useState('全部')
  const [detail, setDetail] = useState<Detail | null>(null)

  const load = useCallback(async () => {
    try {
      const response = await fetch('/api/v1/environment/overview', {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      const body: unknown = await response.json().catch(() => null)
      const message = body && typeof body === 'object' && 'message' in body && typeof body.message === 'string'
        ? body.message
        : undefined
      if (!response.ok) {
        throw new Error(getUserErrorMessage(message, undefined, response.status))
      }
      const data = body && typeof body === 'object' && 'data' in body ? body.data : null
      if (!isOverview(data)) {
        throw new Error(getUserErrorMessage(undefined, undefined, 502))
      }
      setOverview(data)
      setError('')
      setStationMn((current) => current && data.monitoring.stations.some((item) => item.mn === current)
        ? current
        : data.monitoring.stations[0]?.mn)
    } catch (loadError) {
      setError(getUserErrorMessage(loadError, '环保首页加载失败'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [load])

  const station = overview?.monitoring.stations.find((item) => item.mn === stationMn)
  const factors = station?.factors ?? []
  const selected = factors.find((item) => item.code === factorCode) ?? null
  const hazard = overview?.hazards.tabs.find((item) => item.name === hazardTab) ?? overview?.hazards.tabs[0]
  const chart = useMemo(() => {
    if (!station) return null
    const shown = selected ? [selected] : factors.filter((item) => item.points.some((point) => point.percent != null))
    const categories = [...new Set(shown.flatMap((item) => item.points.map((point) => point.time)))]
    const standard = selected
      ? [selected.low, selected.high].flatMap((value, index) => value == null ? [] : [{
          yAxis: value,
          name: index === 0 ? `下限 ${selected.standard}` : selected.standard,
          lineStyle: { type: 'dashed' as const },
          label: { formatter: index === 0 ? `下限 ${selected.low}` : selected.standard },
        }])
      : []
    return {
      tooltip: { trigger: 'axis' },
      legend: { show: false },
      grid: { left: 48, right: 24, top: 24, bottom: 28 },
      xAxis: { type: 'category', data: categories },
      yAxis: {
        type: 'value',
        scale: Boolean(selected),
        axisLabel: { formatter: selected ? `{value}` : '{value}%' },
      },
      series: shown.map((item) => ({
        name: item.name,
        type: 'line',
        showSymbol: true,
        data: categories.map((time) => {
          const point = item.points.find((entry) => entry.time === time)
          return selected ? point?.value ?? null : point?.percent ?? null
        }),
        markLine: standard.length ? { symbol: 'none', data: standard } : undefined,
      })),
    }
  }, [factors, selected, station])

  const pie = useMemo(() => {
    if (!hazard) return null
    const slices = [
      { name: '未整改', value: hazard.counts['未整改'] ?? 0, itemStyle: { color: themeColor('--color-error', '#e03131') } },
      { name: '整改中', value: hazard.counts['整改中'] ?? 0, itemStyle: { color: themeColor('--color-warning', '#dd5b00') } },
      { name: '延期整改', value: hazard.counts['延期整改'] ?? 0, itemStyle: { color: themeColor('--color-primary', '#5645d4') } },
    ].filter((item) => item.value > 0)
    return {
      tooltip: { trigger: 'item' },
      legend: { bottom: 0 },
      series: [{ type: 'pie', radius: ['46%', '68%'], data: slices }],
    }
  }, [hazard])

  const inspections = overview?.inspections

  return (
    <section className={styles.page}>
      <h1 className={styles.title}>环保管理</h1>
      {error ? <p className={styles.note}>{error}</p> : null}
      {loading && !overview ? <p className={styles.note}>正在加载</p> : null}
      {overview ? (
        <>
          <div className={styles.stats}>
            <button type="button" className={styles.stat} onClick={() => setDetail({ kind: 'stations', title: '监测站点', stations: overview.monitoring.stations })}>
              <span className={styles.statValue}>{overview.monitoring.online_count}/{overview.monitoring.station_count}</span>
              <span className={styles.statLabel}>监测站点在线</span>
            </button>
            <button type="button" className={styles.stat} onClick={() => setDetail({ kind: 'stations', title: '今天要看的站点', stations: overview.monitoring.stations.filter((item) => item.attention) })}>
              <span className={styles.statValue}>{overview.monitoring.attention_count}</span>
              <span className={styles.statLabel}>今天要看的站点</span>
            </button>
            <button type="button" className={styles.stat} onClick={() => setDetail({ kind: 'hazards', items: overview.hazards.tabs.find((item) => item.name === '全部')?.items ?? [] })}>
              <span className={styles.statValue}>{overview.hazards.open_count}</span>
              <span className={styles.statLabel}>未关闭隐患，重大 {overview.hazards.major_count}</span>
            </button>
            <button type="button" className={styles.stat} onClick={() => setDetail({ kind: 'inspections' })}>
              <span className={styles.statValue}>{inspections?.exception_count ?? 0}</span>
              <span className={styles.statLabel}>今日巡查异常，{inspections?.recorded_count ?? 0}/{inspections?.workshop_count ?? 0} 车间已记录</span>
            </button>
          </div>
          <div className={styles.tabs} role="tablist" aria-label="环保首页图">
            <button type="button" role="tab" aria-selected={section === 'monitoring'} className={section === 'monitoring' ? styles.tabOn : styles.tab} onClick={() => setSection('monitoring')}>监测</button>
            <button type="button" role="tab" aria-selected={section === 'hazards'} className={section === 'hazards' ? styles.tabOn : styles.tab} onClick={() => setSection('hazards')}>隐患</button>
          </div>
          {section === 'monitoring' ? (
            <div className={styles.panel}>
              <div className={styles.toolbar}>
                <div className={styles.tabs}>
                  {overview.monitoring.stations.map((item) => (
                    <button
                      key={item.mn}
                      type="button"
                      className={item.mn === station?.mn ? styles.tabOn : styles.tab}
                      onClick={() => { setStationMn(item.mn); setFactorCode(null) }}
                    >
                      {item.name}
                    </button>
                  ))}
                </div>
                <button type="button" className={styles.detail} onClick={() => station && setDetail({ kind: 'stations', title: `${station.name} 今天的小时数据`, stations: [station] })}>查看明细</button>
              </div>
              {overview.monitoring.status === 'empty' ? <p className={styles.note}>{overview.monitoring.station_count ? '今天还没有小时数据' : '尚未同步监测数据'}</p> : null}
              {station && chart ? <ThemedSeriesChart option={chart} style={{ height: 280 }} /> : null}
              <div className={styles.legend}>
                {factors.map((item) => (
                  <button
                    key={item.code}
                    type="button"
                    className={factorCode === item.code ? styles.tabOn : styles.tab}
                    onClick={() => setFactorCode(factorCode === item.code ? null : item.code)}
                  >
                    {item.name}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className={styles.panel}>
              <div className={styles.toolbar}>
                <div className={styles.tabs}>
                  {overview.hazards.tabs.map((item) => (
                    <button key={item.name} type="button" className={item.name === hazard?.name ? styles.tabOn : styles.tab} onClick={() => setHazardTab(item.name)}>
                      {item.name}
                    </button>
                  ))}
                </div>
                <button type="button" className={styles.detail} onClick={() => setDetail({ kind: 'hazards', items: hazard?.items ?? [] })}>查看明细</button>
              </div>
              {overview.hazards.status !== 'ready' ? <p className={styles.note}>{statusCopy('hazards', overview.hazards.status)}</p> : null}
              {hazard && pie && hazard.open_count > 0 ? <ThemedSeriesChart option={pie} style={{ height: 280 }} /> : null}
              {overview.hazards.status === 'ready' && hazard?.open_count === 0 ? <p className={styles.note}>没有未关闭隐患</p> : null}
            </div>
          )}
          <div className={styles.panel}>
            <div className={styles.toolbar}>
              <h2 className={styles.heading}>今日巡查</h2>
              <button type="button" className={styles.detail} onClick={() => setDetail({ kind: 'inspections' })}>查看明细</button>
            </div>
            {inspections && inspections.status !== 'ready' ? <p className={styles.note}>{statusCopy('inspections', inspections.status)}</p> : null}
            {inspections?.status === 'ready' ? (
              <p className={styles.note}>{inspections.recorded_count}/{inspections.workshop_count} 个车间今日已有记录。{inspections.exception_count ? '' : '今日巡查正常'}</p>
            ) : null}
            {inspections?.items.length ? (
              <table className={styles.table}>
                <thead>
                  <tr><th>日期</th><th>车间</th><th>位置</th><th>说明</th></tr>
                </thead>
                <tbody>
                  {inspections.items.slice(0, 5).map((item) => (
                    <tr key={`${item.workshop}-${item.position}-${item.date}`}>
                      <td>{item.date}</td>
                      <td>{item.workshop}</td>
                      <td>{item.position}</td>
                      <td>{item.text}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </div>
        </>
      ) : null}
      <Modal
        open={detail !== null}
        title={detail?.kind === 'stations' ? detail.title : detail?.kind === 'hazards' ? '未关闭隐患' : '今日巡查异常'}
        footer={detail ? (
          <Link href={detail.kind === 'stations' ? '/environment/monitoring' : detail.kind === 'hazards' ? '/environment/hazards' : '/environment/inspections'}>
            进入整页
          </Link>
        ) : null}
        onCancel={() => setDetail(null)}
        width={760}
      >
        {detail?.kind === 'stations' ? (
          <table className={styles.table}>
            <thead><tr><th>站点</th><th>小时</th><th>因子</th><th>测值</th><th>标准</th><th>结果</th></tr></thead>
            <tbody>
              {detail.stations.flatMap((place) => place.factors.flatMap((item) => item.points.map((point) => (
                <tr key={`${place.mn}-${item.code}-${point.time}`}>
                  <td>{place.name}</td>
                  <td>{point.time}</td>
                  <td>{item.name}</td>
                  <td>{point.value ?? '—'} {item.unit}</td>
                  <td>{item.standard || '—'}</td>
                  <td>{pointResult(point)}</td>
                </tr>
              ))))}
            </tbody>
          </table>
        ) : null}
        {detail?.kind === 'hazards' ? (
          <table className={styles.table}>
            <thead><tr><th>台账</th><th>日期</th><th>车间</th><th>隐患内容</th><th>分级</th><th>整改进度</th><th>责任人</th></tr></thead>
            <tbody>
              {detail.items.map((item) => (
                <tr key={`${item.tab}-${item.date}-${item.content}`}>
                  <td>{item.tab}</td><td>{item.date}</td><td>{item.workshop}</td><td>{item.content}</td><td>{item.level}</td><td>{item.progress}</td><td>{item.owner}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        {detail?.kind === 'inspections' ? (
          <table className={styles.table}>
            <thead><tr><th>日期</th><th>车间</th><th>位置</th><th>说明</th></tr></thead>
            <tbody>
              {(inspections?.items ?? []).map((item) => (
                <tr key={`${item.workshop}-${item.position}-${item.date}`}>
                  <td>{item.date}</td><td>{item.workshop}</td><td>{item.position}</td><td>{item.text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </Modal>
    </section>
  )
}
