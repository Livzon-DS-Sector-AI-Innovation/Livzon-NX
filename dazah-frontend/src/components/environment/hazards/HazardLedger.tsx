'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { Button, DatePicker, Modal, Segmented, Select, Spin, Table, Tag } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import type { TableColumnsType } from 'antd'
import { renderFeishuValue } from '@/components/shared/renderFeishuValue'
import { HazardCreateDialog } from './HazardCreateDialog'
import styles from './HazardLedger.module.css'

const silentMessage = {
  error: (_content: string) => {
    return undefined
  },
}

const PAGE_KEY = 'environment:hazards'

interface HazardTab {
  table_id: string
  tab_name: string
}

type HazardCell = string | Array<Record<string, string>>

export interface HazardRow {
  record_id: string
  values: Record<string, HazardCell>
}

function readCell(value: unknown): HazardCell | null {
  if (typeof value === 'string') return value
  if (!Array.isArray(value)) return null
  const items = value.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const record: Record<string, string> = {}
    for (const [key, field] of Object.entries(item)) {
      if (typeof field === 'string') record[key] = field
    }
    return [record]
  })
  return items
}

type LoadState = 'loading' | 'ready' | 'unbound' | 'credentials' | 'forbidden' | 'failed'

function loadState(status: number, code: string): LoadState {
  if (status === 403) return 'forbidden'
  if (code === 'ENVIRONMENT_HAZARD_UNBOUND') return 'unbound'
  if (code === 'ENVIRONMENT_HAZARD_CREDENTIALS') return 'credentials'
  return 'failed'
}

function stateCopy(state: LoadState): string {
  if (state === 'unbound') return '尚未在环保设置中绑定隐患台账'
  if (state === 'credentials') return '请先在安全管理中保存飞书应用凭证'
  if (state === 'forbidden') return '没有查看这张台账的权限'
  return '隐患台账加载失败'
}

function tabLabel(name: string): string {
  const short = name
    .replace(/^环保/, '')
    .replace(/隐患整改台账$/, '')
    .replace(/隐患隐患$/, '')
    .replace(/隐患$/, '')
    .trim()
  return short || name
}

function progressColor(value: string): string | undefined {
  if (value === '未整改') return 'error'
  if (value === '整改中') return 'warning'
  if (value === '已整改') return 'processing'
  if (value === '已验收') return 'success'
  if (value === '延期整改') return 'purple'
  return undefined
}

function levelColor(value: string): string | undefined {
  if (value === '重大') return 'error'
  if (value === '较大') return 'warning'
  return undefined
}

function cellText(value: HazardCell | undefined): string {
  if (!value) return ''
  if (typeof value === 'string') return value
  return value.map((item) => item.name || '').filter(Boolean).join('、')
}

export type HazardDateMode = '' | 'week' | 'month' | 'quarter' | 'after' | 'before' | 'between'

export interface HazardFilters {
  dateMode: HazardDateMode
  dateAnchor: string
  dateStart: string
  dateEnd: string
  workshops: string[]
  progress: string[]
  levels: string[]
  owners: string[]
}

export const emptyHazardFilters = (): HazardFilters => ({
  dateMode: '',
  dateAnchor: '',
  dateStart: '',
  dateEnd: '',
  workshops: [],
  progress: [],
  levels: [],
  owners: [],
})

export function periodBounds(mode: 'week' | 'month' | 'quarter', asOf: string): { start: string; end: string } {
  const today = dayjs(asOf)
  if (mode === 'month') {
    return {
      start: today.startOf('month').format('YYYY-MM-DD'),
      end: today.endOf('month').format('YYYY-MM-DD'),
    }
  }
  if (mode === 'quarter') {
    const start = today.month(Math.floor(today.month() / 3) * 3).startOf('month')
    return {
      start: start.format('YYYY-MM-DD'),
      end: start.add(2, 'month').endOf('month').format('YYYY-MM-DD'),
    }
  }
  const weekday = today.day()
  const monday = today.add(weekday === 0 ? -6 : 1 - weekday, 'day')
  return {
    start: monday.format('YYYY-MM-DD'),
    end: monday.add(6, 'day').format('YYYY-MM-DD'),
  }
}

export function rowMatches(row: HazardRow, filters: HazardFilters, asOf = dayjs().format('YYYY-MM-DD')): boolean {
  const date = cellText(row.values['日期']).slice(0, 10)
  if (filters.dateMode === 'week' || filters.dateMode === 'month' || filters.dateMode === 'quarter') {
    const bounds = periodBounds(filters.dateMode, asOf)
    if (!date || date < bounds.start || date > bounds.end) return false
  }
  if (filters.dateMode === 'after' && (!filters.dateAnchor || !date || date <= filters.dateAnchor)) return false
  if (filters.dateMode === 'before' && (!filters.dateAnchor || !date || date >= filters.dateAnchor)) return false
  if (filters.dateMode === 'between') {
    if (filters.dateStart && (!date || date < filters.dateStart)) return false
    if (filters.dateEnd && (!date || date > filters.dateEnd)) return false
  }
  const workshop = cellText(row.values['车间'])
  if (filters.workshops.length > 0 && !filters.workshops.includes(workshop)) return false
  const progress = cellText(row.values['整改进度'])
  if (filters.progress.length > 0 && !filters.progress.includes(progress)) return false
  if (filters.levels.length > 0 && !filters.levels.includes(cellText(row.values['隐患分级']))) return false
  if (filters.owners.length > 0 && !filters.owners.includes(cellText(row.values['责任人']))) return false
  return true
}

function uniqueValues(rows: HazardRow[], name: string): string[] {
  return [...new Set(rows.map((row) => cellText(row.values[name])).filter(Boolean))].sort()
}

function renderCell(name: string, value: string) {
  if (!value) return null
  if (name === '整改进度') {
    return <Tag color={progressColor(value)}>{value}</Tag>
  }
  if (name === '隐患分级') {
    return <Tag color={levelColor(value)}>{value}</Tag>
  }
  if (name === '隐患内容' || name === '整改措施' || name === '备注') {
    return <span className={styles.wrap}>{value}</span>
  }
  return value
}

function columnWidth(name: string): number | undefined {
  if (name === '编号') return 132
  if (name === '日期' || name === '整改完成时间') return 108
  if (name === '车间') return 112
  if (name === '隐患内容') return 140
  if (name === '整改措施') return 110
  if (name === '整改进度' || name === '隐患分级') return 88
  if (name.includes('照片')) return 96
  if (name === '责任人' || name === '复核人') return 108
  return 96
}

function knownState(value: string): LoadState {
  if (value === 'unbound' || value === 'credentials' || value === 'forbidden' || value === 'failed') return value
  return 'failed'
}

async function readBody(response: Response): Promise<unknown> {
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = body && typeof body === 'object' && 'detail' in body ? body.detail : null
    const code = detail && typeof detail === 'object' && 'error_code' in detail && typeof detail.error_code === 'string'
      ? detail.error_code
      : ''
    throw new Error(loadState(response.status, code))
  }
  if (!body || typeof body !== 'object' || !('data' in body)) throw new Error('failed')
  return body.data
}

function readTabs(data: unknown): HazardTab[] {
  if (!Array.isArray(data)) return []
  return data.flatMap((item) => {
    if (!item || typeof item !== 'object' || !('table_id' in item) || !('tab_name' in item)) return []
    if (typeof item.table_id !== 'string' || typeof item.tab_name !== 'string') return []
    return [{ table_id: item.table_id, tab_name: item.tab_name }]
  })
}

function readRecords(data: unknown): { columns: string[]; rows: HazardRow[] } {
  if (!data || typeof data !== 'object') return { columns: [], rows: [] }
  const columns = 'columns' in data && Array.isArray(data.columns)
    ? data.columns.filter((item): item is string => typeof item === 'string')
    : []
  const rows = 'rows' in data && Array.isArray(data.rows)
    ? data.rows.flatMap((item) => {
        if (!item || typeof item !== 'object' || !('record_id' in item) || typeof item.record_id !== 'string') return []
        const values = 'values' in item && item.values && typeof item.values === 'object' ? item.values : {}
        const text: Record<string, HazardCell> = {}
        for (const [key, value] of Object.entries(values)) {
          const cell = readCell(value)
          if (cell !== null) text[key] = cell
        }
        return [{ record_id: item.record_id, values: text }]
      })
    : []
  return { columns, rows }
}

export function HazardLedger() {
  const [tabs, setTabs] = useState<HazardTab[]>([])
  const [activeId, setActiveId] = useState<string>()
  const [columns, setColumns] = useState<string[]>([])
  const [rows, setRows] = useState<HazardRow[]>([])
  const [pageState, setPageState] = useState<LoadState>('loading')
  const [tableState, setTableState] = useState<LoadState>('loading')
  const [filters, setFilters] = useState<HazardFilters>(emptyHazardFilters)
  const [dateAnchor, setDateAnchor] = useState<Dayjs | null>(null)
  const [dateRange, setDateRange] = useState<[Dayjs, Dayjs] | null>(null)
  const [openedId, setOpenedId] = useState<string>()
  const [creating, setCreating] = useState(false)

  const loadRecords = useCallback(async (tableId: string) => {
    setTableState('loading')
    setColumns([])
    setRows([])
    try {
      const params = new URLSearchParams({ table_id: tableId })
      const response = await fetch(`/api/v1/environment/hazards/records?${params}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      const data = readRecords(await readBody(response))
      setColumns(data.columns)
      setRows(data.rows)
      setTableState('ready')
    } catch (error) {
      setTableState(error instanceof Error ? knownState(error.message) : 'failed')
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    async function load() {
      setPageState('loading')
      try {
        const response = await fetch('/api/v1/environment/hazards/tabs', {
          headers: { 'X-Dazah-Page-Key': PAGE_KEY },
        })
        const data = readTabs(await readBody(response))
        if (cancelled) return
        setTabs(data)
        const first = data[0]?.table_id
        setActiveId(first)
        setPageState('ready')
        if (first) await loadRecords(first)
      } catch (error) {
        if (!cancelled) setPageState(error instanceof Error ? knownState(error.message) : 'failed')
      }
    }
    void load()
    return () => { cancelled = true }
  }, [loadRecords])

  const visibleRows = rows.filter((row) => rowMatches(row, filters))
  const tableRows = visibleRows.map((row) => ({ record_id: row.record_id, ...row.values }))
  const opened = rows.find((row) => row.record_id === openedId)
  const renderValue = (name: string, value: HazardCell | undefined) => {
    if (Array.isArray(value)) {
      return renderFeishuValue(value, silentMessage, { fieldName: name })
    }
    return renderCell(name, value ?? '')
  }
  const tableColumns = useMemo<TableColumnsType<(typeof tableRows)[number]>>(
    () => columns.map((name) => ({
      title: name,
      dataIndex: name,
      width: columnWidth(name),
      fixed: name === '编号' ? 'left' : undefined,
      onCell: () => ({ className: name === '隐患内容' || name === '整改措施' ? styles.wrapCell : undefined }),
      render: (value: unknown) => {
        if (Array.isArray(value)) {
          return renderFeishuValue(value, silentMessage, { fieldName: name })
        }
        return renderCell(name, typeof value === 'string' ? value : '')
      },
    })),
    [columns],
  )

  return (
    <section className={styles.page}>
      <h1 className={styles.title}>环保隐患</h1>
      {pageState === 'loading' ? (
        <div className={styles.board}><div className={styles.state}><Spin /></div></div>
      ) : null}
      {pageState !== 'loading' && pageState !== 'ready' ? (
        <div className={styles.board}><div className={styles.state}>{stateCopy(pageState)}</div></div>
      ) : null}
      {pageState === 'ready' ? (
        <div className={styles.board}>
          <div className={styles.toolbar}>
            <div className={styles.tabs}>
              <Segmented
                value={activeId}
                options={tabs.map((tab) => ({
                  value: tab.table_id,
                  label: <span title={tab.tab_name}>{tabLabel(tab.tab_name)}</span>,
                }))}
                onChange={(value) => {
                  const tableId = String(value)
                  setActiveId(tableId)
                  void loadRecords(tableId)
                }}
              />
            </div>
            <Button type="primary" size="small" disabled={!activeId} onClick={() => setCreating(true)}>
              新建
            </Button>
          </div>
          {tableState === 'ready' ? (
            <div className={styles.filters}>
              <Select
                size="small"
                allowClear
                className={styles.filter}
                placeholder="日期"
                value={filters.dateMode || undefined}
                options={[
                  { value: 'week', label: '本周' },
                  { value: 'month', label: '本月' },
                  { value: 'quarter', label: '本季度' },
                  { value: 'after', label: '大于某天' },
                  { value: 'before', label: '小于某天' },
                  { value: 'between', label: '时间段' },
                ]}
                onChange={(mode) => {
                  const dateMode = (mode || '') as HazardDateMode
                  setDateAnchor(null)
                  setDateRange(null)
                  setFilters((current) => ({
                    ...current,
                    dateMode,
                    dateAnchor: '',
                    dateStart: '',
                    dateEnd: '',
                  }))
                }}
              />
              {filters.dateMode === 'after' || filters.dateMode === 'before' ? (
                <DatePicker
                  size="small"
                  inputReadOnly
                  allowClear
                  value={dateAnchor}
                  placeholder="选择日期"
                  onChange={(value) => {
                    setDateAnchor(value)
                    setFilters((current) => ({
                      ...current,
                      dateAnchor: value ? value.format('YYYY-MM-DD') : '',
                    }))
                  }}
                />
              ) : null}
              {filters.dateMode === 'between' ? (
                <DatePicker.RangePicker
                  size="small"
                  inputReadOnly
                  allowClear
                  value={dateRange}
                  placeholder={['开始日期', '结束日期']}
                  onChange={(dates) => {
                    const start = dates?.[0]
                    const end = dates?.[1]
                    if (!start || !end) {
                      setDateRange(null)
                      setFilters((current) => ({ ...current, dateStart: '', dateEnd: '' }))
                      return
                    }
                    setDateRange([start, end])
                    setFilters((current) => ({
                      ...current,
                      dateStart: start.format('YYYY-MM-DD'),
                      dateEnd: end.format('YYYY-MM-DD'),
                    }))
                  }}
                />
              ) : null}
              <Select
                size="small"
                mode="multiple"
                allowClear
                className={styles.filter}
                placeholder="车间"
                value={filters.workshops}
                options={uniqueValues(rows, '车间').map((value) => ({ value, label: value }))}
                onChange={(workshops) => setFilters((current) => ({ ...current, workshops }))}
              />
              <Select
                size="small"
                mode="multiple"
                allowClear
                className={styles.filter}
                placeholder="整改情况"
                value={filters.progress}
                options={uniqueValues(rows, '整改进度').map((value) => ({ value, label: value }))}
                onChange={(progress) => setFilters((current) => ({ ...current, progress }))}
              />
              {columns.includes('隐患分级') ? (
                <Select
                  size="small"
                  mode="multiple"
                  allowClear
                  className={styles.filter}
                  placeholder="隐患分级"
                  value={filters.levels}
                  options={uniqueValues(rows, '隐患分级').map((value) => ({ value, label: value }))}
                  onChange={(levels) => setFilters((current) => ({ ...current, levels }))}
                />
              ) : null}
              {columns.includes('责任人') ? (
                <Select
                  size="small"
                  mode="multiple"
                  allowClear
                  className={styles.filter}
                  placeholder="责任人"
                  value={filters.owners}
                  options={uniqueValues(rows, '责任人').map((value) => ({ value, label: value }))}
                  onChange={(owners) => setFilters((current) => ({ ...current, owners }))}
                />
              ) : null}
              <Button size="small" onClick={() => { setDateAnchor(null); setDateRange(null); setFilters(emptyHazardFilters()) }}>重置</Button>
            </div>
          ) : null}
          {tableState === 'loading' ? <div className={styles.state}><Spin /></div> : null}
          {tableState !== 'loading' && tableState !== 'ready' ? <div className={styles.state}>{stateCopy(tableState)}</div> : null}
          {tableState === 'ready' ? (
            <Table
              className={styles.table}
              rowKey="record_id"
              size="small"
              dataSource={tableRows}
              columns={tableColumns}
              pagination={{
                pageSize: 20,
                showSizeChanger: false,
                showTotal: (total) => `共 ${total} 条`,
              }}
              scroll={{ x: 'max-content' }}
              locale={{ emptyText: rows.length === 0 ? '暂无记录' : '没有符合条件的记录' }}
              onRow={(record) => ({
                onClick: () => setOpenedId(record.record_id),
              })}
            />
          ) : null}
          <HazardCreateDialog
            open={creating}
            tableId={activeId}
            onClose={() => setCreating(false)}
            onCreated={() => {
              if (activeId) void loadRecords(activeId)
            }}
          />
          <Modal
            title={opened ? cellText(opened.values['编号']) || '隐患详情' : '隐患详情'}
            open={Boolean(opened)}
            footer={null}
            width={720}
            onCancel={() => setOpenedId(undefined)}
            destroyOnHidden
          >
            {opened ? (
              <dl className={styles.detail}>
                {columns.map((name) => (
                  <div key={name} className={styles.detailRow}>
                    <dt>{name}</dt>
                    <dd>{renderValue(name, opened.values[name]) || '—'}</dd>
                  </div>
                ))}
              </dl>
            ) : null}
          </Modal>
        </div>
      ) : null}
    </section>
  )
}
