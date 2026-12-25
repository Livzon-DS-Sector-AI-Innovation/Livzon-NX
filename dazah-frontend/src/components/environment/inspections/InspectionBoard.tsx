'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { Modal, Segmented, Spin, Table } from 'antd'
import { renderFeishuValue } from '@/components/shared/renderFeishuValue'
import { getUserErrorMessage, readBusinessErrorCode, UserFacingError } from '@/lib/user-error'
import {
  InspectionCurves,
  hiddenReading,
  type NumericSeries,
  type StatusSeries,
} from './InspectionCurves'
import styles from './InspectionBoard.module.css'

const silentMessage = {
  error: (_content: string) => undefined,
}

const PAGE_KEY = 'environment:inspections'
const NOTICE_ROW_PX = 56

function noticeSituation(detail: string): string {
  const breaches = detail.match(/判定：超出标准/g)?.length ?? 0
  const missing = detail.match(/判定：未巡查|判定：今天没有巡查记录|判定：巡查记录没有读到/g)?.length ?? 0
  const parts = [
    breaches > 0 ? `超出标准 ${breaches} 项` : '',
    missing > 0 ? `未巡查 ${missing} 项` : '',
  ].filter(Boolean)
  return parts.join(' · ') || detail.split('\n')[0] || detail
}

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

interface InspectionTab {
  table_id: string
  tab_name: string
}

type LoadState = 'loading' | 'ready' | 'unbound' | 'unsynced' | 'credentials' | 'forbidden' | 'failed'

interface Notice {
  id: string
  workshop: string
  notify_day: string
  detail: string
  investigation_text: string
  investigated_name: string
  investigated_at: string | null
}

function readNotices(data: unknown): Notice[] {
  if (!Array.isArray(data)) return []
  return data.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const record = item as Partial<Notice>
    if (typeof record.id !== 'string' || typeof record.detail !== 'string') return []
    return [{
      id: record.id,
      workshop: typeof record.workshop === 'string' ? record.workshop : '',
      notify_day: typeof record.notify_day === 'string' ? record.notify_day : '',
      detail: record.detail,
      investigation_text: typeof record.investigation_text === 'string' ? record.investigation_text : '',
      investigated_name: typeof record.investigated_name === 'string' ? record.investigated_name : '',
      investigated_at: typeof record.investigated_at === 'string' ? record.investigated_at : null,
    }]
  })
}

function stateCopy(state: LoadState): string {
  if (state === 'unbound') return '尚未在环保设置中绑定巡查台账'
  if (state === 'unsynced') return '巡查台账尚未同步'
  if (state === 'credentials') return '请先在安全管理中保存飞书应用凭证'
  if (state === 'forbidden') return '没有查看这张台账的权限'
  return '巡查记录加载失败'
}

async function readBody(response: Response): Promise<unknown> {
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const code = readBusinessErrorCode(body) || ''
    const message = body && typeof body === 'object' && 'message' in body && typeof body.message === 'string'
      ? body.message
      : ''
    if (code === 'ENVIRONMENT_INSPECTION_UNBOUND') throw new UserFacingError('尚未在环保设置中绑定巡查台账')
    if (code === 'ENVIRONMENT_INSPECTION_UNSYNCED') throw new UserFacingError('巡查台账尚未同步')
    if (code === 'ENVIRONMENT_INSPECTION_CREDENTIALS') throw new UserFacingError('请先在安全管理中保存飞书应用凭证')
    if (response.status === 403) throw new UserFacingError(getUserErrorMessage(new Error(message), '没有查看这张台账的权限', 403))
    throw new UserFacingError(getUserErrorMessage(message ? new Error(message) : new Error(''), stateCopy('failed'), response.status))
  }
  if (!body || typeof body !== 'object' || !('data' in body)) {
    throw new UserFacingError('巡查记录加载失败')
  }
  return body.data
}

function readTabs(data: unknown): InspectionTab[] {
  if (!Array.isArray(data)) return []
  return data.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const record = item as { table_id?: unknown; tab_name?: unknown }
    if (typeof record.table_id !== 'string' || typeof record.tab_name !== 'string') return []
    return [{ table_id: record.table_id, tab_name: record.tab_name }]
  })
}

function withinRange(day: string, range: 'all' | '30') {
  if (range === 'all') return true
  const today = new Date()
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 29)
  const parsed = new Date(`${day}T00:00:00`)
  return parsed >= start
}

export function InspectionBoard() {
  const [tabs, setTabs] = useState<InspectionTab[]>([])
  const [activeId, setActiveId] = useState<string>()
  const [range, setRange] = useState<'all' | '30'>('all')
  const [pageState, setPageState] = useState<LoadState>('loading')
  const [error, setError] = useState('')
  const [columns, setColumns] = useState<string[]>([])
  const [rows, setRows] = useState<Array<{ record_id: string; values: Record<string, unknown> }>>([])
  const [numeric, setNumeric] = useState<NumericSeries[]>([])
  const [status, setStatus] = useState<StatusSeries[]>([])
  const [notices, setNotices] = useState<Notice[]>([])
  const [noticeBegin, setNoticeBegin] = useState(() => shiftDay(shanghaiToday(), -6))
  const [noticeEnd, setNoticeEnd] = useState(() => shanghaiToday())
  const [noticeError, setNoticeError] = useState('')
  const [viewingNotice, setViewingNotice] = useState<Notice | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyBegin, setHistoryBegin] = useState(() => shiftDay(shanghaiToday(), -6))
  const [historyEnd, setHistoryEnd] = useState(() => shanghaiToday())
  const [historyNotices, setHistoryNotices] = useState<Notice[]>([])
  const [historyError, setHistoryError] = useState('')
  const [historyLoading, setHistoryLoading] = useState(false)
  const noticePausedRef = useRef(false)
  const [noticeOffset, setNoticeOffset] = useState(0)

  const loadNotices = useCallback(async (tableId: string) => {
    const headers = { 'X-Dazah-Page-Key': PAGE_KEY }
    const params = new URLSearchParams({ table_id: tableId, begin: noticeBegin, end: noticeEnd })
    try {
      const response = await fetch(`/api/v1/environment/inspections/notifications?${params}`, { headers })
      setNotices(readNotices(await readBody(response)))
      setNoticeError('')
    } catch (loadError) {
      setNotices([])
      setNoticeError(getUserErrorMessage(loadError, '异常通知加载失败'))
    }
  }, [noticeBegin, noticeEnd])

  const lookupHistory = useCallback(async () => {
    if (!activeId) return
    if (historyBegin > historyEnd) {
      setHistoryNotices([])
      setHistoryError('开始日期不能晚于结束日期')
      return
    }
    setHistoryLoading(true)
    setHistoryError('')
    try {
      const params = new URLSearchParams({ table_id: activeId, begin: historyBegin, end: historyEnd })
      const response = await fetch(`/api/v1/environment/inspections/notifications?${params}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      setHistoryNotices(readNotices(await readBody(response)))
    } catch (loadError) {
      setHistoryNotices([])
      setHistoryError(getUserErrorMessage(loadError, '历史调查查询失败'))
    } finally {
      setHistoryLoading(false)
    }
  }, [activeId, historyBegin, historyEnd])

  const loadWorkshop = useCallback(async (tableId: string) => {
    setError('')
    const headers = { 'X-Dazah-Page-Key': PAGE_KEY }
    const params = new URLSearchParams({ table_id: tableId })
    try {
      const [recordsResponse, seriesResponse] = await Promise.all([
        fetch(`/api/v1/environment/inspections/records?${params}`, { headers }),
        fetch(`/api/v1/environment/inspections/series?${params}`, { headers }),
      ])
      const records = await readBody(recordsResponse) as {
        columns?: string[]
        rows?: Array<{ record_id: string; values: Record<string, unknown> }>
      }
      const series = await readBody(seriesResponse) as { numeric?: NumericSeries[]; status?: StatusSeries[] }
      setColumns((records.columns || []).filter((column) => column !== '原文'))
      setRows(records.rows || [])
      setNumeric(series.numeric || [])
      setStatus(series.status || [])
      await loadNotices(tableId)
      setPageState('ready')
    } catch (loadError) {
      if (loadError instanceof UserFacingError && loadError.message === '尚未在环保设置中绑定巡查台账') {
        setPageState('unbound')
        return
      }
      if (loadError instanceof UserFacingError && loadError.message === '巡查台账尚未同步') {
        setPageState('unsynced')
        return
      }
      if (loadError instanceof UserFacingError && loadError.message === '请先在安全管理中保存飞书应用凭证') {
        setPageState('credentials')
        return
      }
      if (loadError instanceof UserFacingError && loadError.message === '没有查看这张台账的权限') {
        setPageState('forbidden')
        return
      }
      setPageState('failed')
      setError(getUserErrorMessage(loadError, '巡查记录加载失败'))
    }
  }, [loadNotices])

  useEffect(() => {
    if (!activeId || pageState !== 'ready') return
    void loadNotices(activeId)
  }, [activeId, loadNotices, pageState])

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

  useEffect(() => {
    let cancelled = false
    async function load() {
      setPageState('loading')
      try {
        const response = await fetch('/api/v1/environment/inspections/tabs', {
          headers: { 'X-Dazah-Page-Key': PAGE_KEY },
        })
        const data = readTabs(await readBody(response))
        if (cancelled) return
        setTabs(data)
        setActiveId(data[0]?.table_id)
        if (!data[0]) {
          setPageState('ready')
          return
        }
        await loadWorkshop(data[0].table_id)
      } catch (loadError) {
        if (cancelled) return
        if (loadError instanceof UserFacingError && loadError.message === '尚未在环保设置中绑定巡查台账') {
          setPageState('unbound')
          return
        }
        if (loadError instanceof UserFacingError && loadError.message === '巡查台账尚未同步') {
          setPageState('unsynced')
          return
        }
        setPageState('failed')
        setError(getUserErrorMessage(loadError, '巡查记录加载失败'))
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [loadWorkshop])

  const workshop = tabs.find((tab) => tab.table_id === activeId)?.tab_name || ''
  const shownNumeric = numeric.map((series) => ({
    ...series,
    points: series.points.filter((point) => withinRange(point.date, range)),
  }))
  const shownStatus = status.map((series) => ({
    ...series,
    points: series.points.filter((point) => withinRange(point.date, range)),
  }))
  const tableColumns = columns.filter(
    (column) =>
      column !== '原文' && !hiddenReading(column, workshop),
  )

  return (
    <section>
      <h1 className="mb-4 text-[22px] font-semibold text-[var(--color-ink)]">设施巡查</h1>
      {pageState === 'loading' ? <Spin /> : null}
      {pageState !== 'loading' && pageState !== 'ready' ? <p className="text-sm text-[var(--color-ink)]">{stateCopy(pageState)}</p> : null}
      {error ? <p className="mb-3 text-sm text-[var(--color-ink)]">{error}</p> : null}
      {pageState === 'ready' && tabs.length > 0 ? (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <Segmented
              value={activeId}
              options={tabs.map((tab) => ({ label: tab.tab_name, value: tab.table_id }))}
              onChange={(value) => {
                const next = String(value)
                setActiveId(next)
                void loadWorkshop(next)
              }}
            />
            <Segmented
              value={range}
              options={[{ label: '全部', value: 'all' }, { label: '近 30 天', value: '30' }]}
              onChange={(value) => setRange(value === '30' ? '30' : 'all')}
            />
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
                          <span>{notice.notify_day || '日期未记录'} · {notice.workshop || workshop}</span>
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
          <InspectionCurves workshop={workshop} numeric={shownNumeric} status={shownStatus} />
          <Table
            className="mt-4"
            rowKey="record_id"
            pagination={false}
            scroll={{ x: true }}
            dataSource={rows}
            columns={tableColumns.map((column) => ({
              title: column,
              dataIndex: ['values', column],
              render: (value: unknown) => renderFeishuValue(value, silentMessage, { fieldName: column }),
            }))}
          />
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
                  {notice.notify_day || '日期未记录'} · {notice.workshop || workshop}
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
        </>
      ) : null}
    </section>
  )
}
