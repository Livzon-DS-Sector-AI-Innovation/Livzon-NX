'use client'

import { useCallback, useEffect, useState } from 'react'
import { Spin } from 'antd'
import { getUserErrorMessage } from '@/lib/user-error'
import { MONITORING_REFRESH_MS, dischargeStandard, factorGroups, flagTone } from './monitoringDashboard'
import { MonitoringTrend } from './MonitoringTrend'
import styles from './MonitoringBoard.module.css'

const PAGE_KEY = 'environment:monitoring'

interface Station {
  mn: string
  name: string
  pollute_type_name: string
  oper_state_name: string
  is_online: boolean
  latest_data_time: string | null
  last_sync_at?: string | null
}

interface FactorColumn {
  code: string
  name: string
  unit: string
}

interface ReadingValue {
  value: number | null
  flag_label: string
}

interface ReadingRow {
  data_time: string
  values: Record<string, ReadingValue>
}

interface Readings {
  is_online: boolean
  columns: FactorColumn[]
  rows: ReadingRow[]
}

function formatValue(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—'
  return String(Math.round(value * 10000) / 10000)
}

async function readJson<T>(response: Response): Promise<T> {
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const message = body && typeof body === 'object' && 'message' in body && typeof body.message === 'string'
      ? body.message
      : undefined
    throw new Error(getUserErrorMessage(message, undefined, response.status))
  }
  if (!body || typeof body !== 'object' || !('data' in body)) {
    throw new Error(getUserErrorMessage(undefined, undefined, 502))
  }
  return body.data as T
}

export function MonitoringBoard() {
  const [stations, setStations] = useState<Station[]>([])
  const [selectedMn, setSelectedMn] = useState<string>()
  const [latest, setLatest] = useState<Readings | null>(null)
  const [loadingStations, setLoadingStations] = useState(true)
  const [loadingLatest, setLoadingLatest] = useState(false)
  const [stationError, setStationError] = useState<string>()

  const loadLatest = useCallback(async (mn: string, quiet = false) => {
    if (!quiet) {
      setLoadingLatest(true)
      setLatest(null)
    }
    try {
      const params = new URLSearchParams({ mn, granularity: 'realtime' })
      const response = await fetch(`/api/v1/environment/monitoring/readings?${params}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      setLatest(await readJson<Readings>(response))
      if (quiet) setStationError(undefined)
    } catch (error) {
      if (!quiet) {
        setStationError(getUserErrorMessage(
          error instanceof Error ? error.message : error,
          '监测数据加载失败',
        ))
      }
    } finally {
      if (!quiet) setLoadingLatest(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    async function load() {
      setLoadingStations(true)
      setStationError(undefined)
      try {
        const response = await fetch('/api/v1/environment/monitoring/stations', {
          headers: { 'X-Dazah-Page-Key': PAGE_KEY },
        })
        const data = await readJson<Station[]>(response)
        if (cancelled) return
        setStations(data)
        const first = data[0]?.mn
        setSelectedMn(first)
        if (first) await loadLatest(first)
      } catch (error) {
        if (!cancelled) {
          setStationError(getUserErrorMessage(
            error instanceof Error ? error.message : error,
            '站点加载失败',
          ))
        }
      } finally {
        if (!cancelled) setLoadingStations(false)
      }
    }
    void load()
    return () => { cancelled = true }
  }, [loadLatest])

  useEffect(() => {
    if (!selectedMn) return
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return
      void fetch('/api/v1/environment/monitoring/stations', {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
        .then((response) => readJson<Station[]>(response))
        .then((data) => setStations(data))
        .catch(() => undefined)
      void loadLatest(selectedMn, true)
    }, MONITORING_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [selectedMn, loadLatest])

  const selected = stations.find((station) => station.mn === selectedMn)
  const latestRow = latest?.rows[0]
  const groups = factorGroups(latest?.columns ?? [])

  return (
    <section className={styles.page}>
      <h1 className={styles.title}>污染源自动监控</h1>
      {stationError ? <p className={styles.error}>{stationError}</p> : null}
      <div className={styles.stations}>
        {stations.map((station) => {
          const active = station.mn === selectedMn
          return (
            <button
              key={station.mn}
              type="button"
              className={styles.station}
              aria-pressed={active}
              onClick={() => {
                setSelectedMn(station.mn)
                void loadLatest(station.mn)
              }}
            >
              <span className={styles.stationName}>{station.name}</span>
              <span className={styles.stationMeta}>
                {station.pollute_type_name} · {station.oper_state_name} · {station.is_online ? '在线' : '离线'}
              </span>
              <span className={styles.stationTime}>最新 {station.latest_data_time || '—'}</span>
            </button>
          )
        })}
      </div>
      <section className={styles.dashboard} aria-busy={loadingStations || loadingLatest}>
        <div className={styles.dashHeader}>
          <h2>{selected ? `${selected.name}实时监测` : '实时监测'}</h2>
          <p className={styles.dashMeta}>
            {selected && !selected.is_online ? '离线，显示最后一条' : selected?.is_online ? '在线' : ''}
            {latestRow?.data_time ? ` · ${latestRow.data_time}` : ''}
            {selected?.last_sync_at ? ` · 数据截至 ${selected.last_sync_at}` : ''}
          </p>
        </div>
        {loadingStations || loadingLatest ? <Spin /> : null}
        {!loadingStations && !loadingLatest && groups.length === 0 ? (
          <p className={styles.empty}>{stationError ? '加载失败' : stations.length === 0 ? '尚未同步监测数据' : '暂无监测数据'}</p>
        ) : null}
        {groups.map((group) => (
          <div key={group.title} className={styles.group}>
            <h3>{group.title}</h3>
            <div className={group.emphasis ? styles.emphasis : styles.secondary}>
              {group.columns.map((column) => {
                const reading = latestRow?.values[column.code]
                const tone = flagTone(reading?.flag_label || '')
                const standard = dischargeStandard(column.code)
                return (
                  <article key={column.code} className={styles.metric}>
                    <div className={styles.metricName}>
                      {column.name}
                      <span className={styles.code}>{column.code}</span>
                    </div>
                    <div className={styles.metricValue}>{formatValue(reading?.value)}</div>
                    {standard ? (
                      <div className={styles.standard}>
                        标准 {standard.text}
                        {standard.detail ? <span className={styles.code}>{standard.detail}</span> : null}
                      </div>
                    ) : null}
                    <div className={styles.metricMeta}>
                      <span>{column.unit || '—'}</span>
                      {reading?.flag_label ? (
                        <span className={tone === 'ok' ? styles.ok : tone === 'warn' ? styles.warn : tone === 'bad' ? styles.bad : undefined}>
                          {' '}· {reading.flag_label}
                        </span>
                      ) : null}
                    </div>
                  </article>
                )
              })}
            </div>
          </div>
        ))}
      </section>
      <MonitoringTrend mn={selectedMn} />
    </section>
  )
}
