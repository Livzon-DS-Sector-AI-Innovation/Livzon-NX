'use client'

import { useCallback, useEffect, useState } from 'react'
import { Segmented, Spin, Table } from 'antd'
import { renderFeishuValue } from '@/components/shared/renderFeishuValue'
import { getUserErrorMessage, readBusinessErrorCode, UserFacingError } from '@/lib/user-error'
import {
  InspectionCurves,
  hiddenReading,
  type NumericSeries,
  type StatusSeries,
} from './InspectionCurves'

const silentMessage = {
  error: (_content: string) => undefined,
}

const PAGE_KEY = 'environment:inspections'

interface InspectionTab {
  table_id: string
  tab_name: string
}

type LoadState = 'loading' | 'ready' | 'unbound' | 'credentials' | 'forbidden' | 'failed'

function stateCopy(state: LoadState): string {
  if (state === 'unbound') return '尚未在环保设置中绑定巡查台账'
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
      setPageState('ready')
    } catch (loadError) {
      if (loadError instanceof UserFacingError && loadError.message === '尚未在环保设置中绑定巡查台账') {
        setPageState('unbound')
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
  }, [])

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
        </>
      ) : null}
    </section>
  )
}
