'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { Modal, Spin } from 'antd'
import { getUserErrorMessage } from '@/lib/user-error'
import { MONITORING_REFRESH_MS, dischargeStandard, factorGroups, flagTone } from './monitoringDashboard'
import { MonitoringTrend } from './MonitoringTrend'
import styles from './MonitoringBoard.module.css'

const PAGE_KEY = 'environment:monitoring'

function shanghaiToday(): string {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())
}

function shiftDay(day: string, delta: number): string {
  const [year, month, date] = day.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, date + delta)).toISOString().slice(0, 10)
}

const NOTICE_ROW_PX = 56

function noticeSituation(detail: string): string {
  const lines = detail.split('\n').map((line) => line.trim()).filter(Boolean)
  const field = (name: string) => lines.find((line) => line.startsWith(name))?.slice(name.length) ?? ''
  const value = field('当前值：')
  const baseline = field('趋势值：') || field('近期水平：')
  const standard = field('标准：')
  const judge = field('判定：')
  if (!value && !judge) return detail
  return [
    value ? `当前值 ${value}` : '',
    baseline ? `趋势值 ${baseline}` : '',
    standard ? `标准 ${standard}` : '',
    judge,
  ].filter(Boolean).join(' · ')
}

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

interface Notice {
  id: string
  factor_name: string
  factor_code: string
  data_time: string | null
  detail: string
  investigation_text: string
  investigated_name: string
  investigated_at: string | null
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
  const [notices, setNotices] = useState<Notice[]>([])
  const [noticeError, setNoticeError] = useState<string>()
  const [viewingNotice, setViewingNotice] = useState<Notice | null>(null)
  const [noticeBegin, setNoticeBegin] = useState(() => shiftDay(shanghaiToday(), -6))
  const [noticeEnd, setNoticeEnd] = useState(() => shanghaiToday())
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyBegin, setHistoryBegin] = useState(() => shiftDay(shanghaiToday(), -6))
  const [historyEnd, setHistoryEnd] = useState(() => shanghaiToday())
  const [historyNotices, setHistoryNotices] = useState<Notice[]>([])
  const [historyError, setHistoryError] = useState<string>()
  const [historyLoading, setHistoryLoading] = useState(false)
  const noticePausedRef = useRef(false)
  const [noticeOffset, setNoticeOffset] = useState(0)

  const lookupHistory = useCallback(async () => {
    if (!selectedMn) return
    if (historyBegin > historyEnd) {
      setHistoryNotices([])
      setHistoryError('开始日期不能晚于结束日期')
      return
    }
    setHistoryLoading(true)
    setHistoryError(undefined)
    try {
      const params = new URLSearchParams({ mn: selectedMn, begin: historyBegin, end: historyEnd, history: 'true' })
      const response = await fetch(`/api/v1/environment/monitoring/notifications?${params}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      const data = await readJson<Notice[]>(response)
      setHistoryNotices(Array.isArray(data) ? data : [])
    } catch (error) {
      setHistoryNotices([])
      setHistoryError(getUserErrorMessage(
        error instanceof Error ? error.message : error,
        '历史调查查询失败',
      ))
    } finally {
      setHistoryLoading(false)
    }
  }, [selectedMn, historyBegin, historyEnd])

  const loadNotices = useCallback(async (mn: string) => {
    try {
      const params = new URLSearchParams({ mn, begin: noticeBegin, end: noticeEnd })
      const response = await fetch(`/api/v1/environment/monitoring/notifications?${params}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      const data = await readJson<Notice[]>(response)
      setNotices(Array.isArray(data) ? data : [])
      setNoticeError(undefined)
    } catch (error) {
      setNotices([])
      setNoticeError(getUserErrorMessage(
        error instanceof Error ? error.message : error,
        '异常通知加载失败',
      ))
    }
  }, [noticeBegin, noticeEnd])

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
    void loadNotices(selectedMn)
  }, [selectedMn, loadNotices])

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
      void loadNotices(selectedMn)
    }, MONITORING_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [selectedMn, loadLatest, loadNotices])

  const noticeTravel = Math.max(0, (notices.length - 3) * NOTICE_ROW_PX)

  const noticeIds = notices.map((notice) => notice.id).join(',')

  useEffect(() => {
    setNoticeOffset(0)
  }, [noticeIds])

  useEffect(() => {
    if (noticeTravel <= 0) return
    const timer = window.setInterval(() => {
      if (noticePausedRef.current || viewingNotice) return
      setNoticeOffset((current) => (current + NOTICE_ROW_PX > noticeTravel ? 0 : current + NOTICE_ROW_PX))
    }, 2000)
    return () => window.clearInterval(timer)
  }, [noticeTravel, viewingNotice])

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
      <section className={styles.notices}>
        <div className={styles.noticeHead}>
          <h2>异常通知{notices.length > 0 ? ` · ${notices.length}` : ''}</h2>
          <label>
            开始
            <input
              type="date"
              value={noticeBegin}
              max={noticeEnd}
              onChange={(event) => setNoticeBegin(event.target.value)}
            />
          </label>
          <label>
            结束
            <input
              type="date"
              value={noticeEnd}
              min={noticeBegin}
              max={shanghaiToday()}
              onChange={(event) => setNoticeEnd(event.target.value)}
            />
          </label>
          <button type="button" className={styles.noticeLookup} onClick={() => setHistoryOpen(true)}>
            调阅历史
          </button>
          <span className={styles.noticeWait}>页面显示所选日期，历史记录长期保存</span>
        </div>
        {noticeError ? <p className={styles.error}>{noticeError}</p> : null}
        {!noticeError && notices.length === 0 ? <p className={styles.empty}>还没有发出的异常通知</p> : null}
        <div
          className={styles.noticeList}
          onMouseEnter={() => { noticePausedRef.current = true }}
          onMouseOver={() => { noticePausedRef.current = true }}
          onMouseLeave={() => { noticePausedRef.current = false }}
          onWheel={(event) => {
            if (!noticePausedRef.current || noticeTravel <= 0) return
            setNoticeOffset((current) => {
              const next = current + (event.deltaY > 0 ? NOTICE_ROW_PX : -NOTICE_ROW_PX)
              return Math.min(noticeTravel, Math.max(0, next))
            })
          }}
        >
          <div className={styles.noticeTrack} style={{ transform: `translateY(-${noticeOffset}px)` }}>
          {notices.map((notice) => {
            const summary = notice.investigation_text
              ? `已调查：${notice.investigation_text}`
              : '待调查说明'
            return (
              <article key={notice.id} className={styles.notice}>
                <button
                  type="button"
                  className={styles.noticeToggle}
                  onClick={() => setViewingNotice(notice)}
                >
                  <span className={styles.noticeText}>
                    <span>{notice.data_time || '时间未记录'} · {notice.factor_name} {notice.factor_code}</span>
                    <span className={styles.noticeSituation}>{noticeSituation(notice.detail)}</span>
                  </span>
                  <span className={notice.investigation_text ? styles.noticeReply : styles.noticeWait}>{summary}</span>
                </button>
              </article>
            )
          })}
          </div>
        </div>
      </section>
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
      <Modal
        title="异常详情"
        open={viewingNotice !== null}
        onCancel={() => setViewingNotice(null)}
        footer={null}
      >
        {viewingNotice ? (
          <>
            <pre className={styles.noticeDetail}>{viewingNotice.detail}</pre>
            {viewingNotice.investigation_text ? (
              <p className={styles.noticeReply}>
                调查说明：{viewingNotice.investigated_name ? `${viewingNotice.investigated_name} · ` : ''}
                {viewingNotice.investigation_text}
                {viewingNotice.investigated_at ? ` · ${viewingNotice.investigated_at}` : ''}
              </p>
            ) : (
              <p className={styles.noticeWait}>待调查说明</p>
            )}
          </>
        ) : null}
      </Modal>
      <Modal
        title="调阅历史调查"
        open={historyOpen}
        onCancel={() => setHistoryOpen(false)}
        footer={null}
      >
        <div className={styles.noticeHead}>
          <label>
            开始
            <input
              type="date"
              value={historyBegin}
              max={historyEnd}
              onChange={(event) => setHistoryBegin(event.target.value)}
            />
          </label>
          <label>
            结束
            <input
              type="date"
              value={historyEnd}
              min={historyBegin}
              max={shanghaiToday()}
              onChange={(event) => setHistoryEnd(event.target.value)}
            />
          </label>
          <button type="button" className={styles.noticeLookup} onClick={() => void lookupHistory()}>
            查询
          </button>
        </div>
        {historyLoading ? <Spin /> : null}
        {historyError ? <p className={styles.error}>{historyError}</p> : null}
        {!historyLoading && !historyError && historyNotices.length === 0 ? (
          <p className={styles.empty}>这段时间没有调查记录</p>
        ) : null}
        <div className={styles.historyList}>
        {historyNotices.map((notice) => (
          <article key={notice.id} className={styles.notice}>
            <p className={styles.noticeReply}>
              {notice.data_time || '时间未记录'} · {notice.factor_name} {notice.factor_code}
            </p>
            <pre className={styles.noticeDetail}>{notice.detail}</pre>
            {notice.investigation_text ? (
              <p className={styles.noticeReply}>
                调查说明：{notice.investigated_name ? `${notice.investigated_name} · ` : ''}
                {notice.investigation_text}
                {notice.investigated_at ? ` · ${notice.investigated_at}` : ''}
              </p>
            ) : (
              <p className={styles.noticeWait}>待调查说明</p>
            )}
          </article>
        ))}
        </div>
      </Modal>
    </section>
  )
}
