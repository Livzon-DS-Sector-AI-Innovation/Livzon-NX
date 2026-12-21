'use client'

import { useSaveField, useViewFields, view } from '@/components/shared/PageViewState'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  App,
  AutoComplete,
  Button,
  Checkbox,
  DatePicker,
  Drawer,
  Input,
  Select,
  Space,
  Spin,
  Tabs,
  Typography,
} from 'antd'
import { DownloadOutlined } from '@ant-design/icons'
import type { Dayjs } from 'dayjs'
import dayjs from 'dayjs'
import {
  dismissScheduleChange,
  dismissScheduleNote,
  getScheduleDailySummary,
  getScheduleTodos,
  restoreScheduleChange,
  restoreScheduleNote,
  type ScheduleDailyQueryParams,
} from '@/actions/production'
import type { ScheduleDailyOverview, ScheduleTodos } from '@/types/production'
import ScheduleAnomalyLedger from './ScheduleAnomalyLedger'
import ScheduleAnomalyFormModal from './ScheduleAnomalyFormModal'
import ScheduleTodoPanel, { type AnomalyRegisterTarget } from './ScheduleTodoPanel'
import { BatchTracking, DailyTracking, registerTarget } from './ScheduleTrackingViews'
import ScheduleYieldTrend from './ScheduleYieldTrend'

type Range = [Dayjs, Dayjs]
const tankLabels = { seed: '种子罐', ferment: '发酵罐' } as const
const tankKinds = ['seed', 'ferment'] as const
const emptyFilters = { batch: '', seed: '', ferment: '' }
type Filters = typeof emptyFilters
const hasTankNumber = (filters: Filters) => Boolean(filters.seed.trim() || filters.ferment.trim())
// 未操作日期时显示近期记录，单查批号或罐号时查全部历史。手动清空的日期保持不限。
function resolveRange(chosen: Range | null | undefined, filters: Filters, initial: Range) {
  if (chosen !== undefined) return chosen
  return filters.batch.trim() || hasTankNumber(filters) ? null : initial
}
const defaultRange = (): Range => [dayjs().subtract(6, 'day'), dayjs().add(25, 'day')]
const asDates = (range: Range) => ({
  date_from: range[0].format('YYYY-MM-DD'),
  date_to: range[1].format('YYYY-MM-DD'),
})

type TankOptions = { seed: string[]; ferment: string[] }

function collectTankOptions(data: ScheduleDailyOverview, previous?: TankOptions): TankOptions {
  const numbers = { seed: new Set(previous?.seed), ferment: new Set(previous?.ferment) }
  for (const row of data.batches) {
    row.actual_tanks?.forEach(tank => numbers.ferment.add(tank))
    for (const item of [...row.events, ...row.changes, ...row.anomalies]) {
      if (!item.stage) continue
      const group = item.stage === 'seed' || item.stage === 'seed2' ? numbers.seed : numbers.ferment
      if (item.tank_no) group.add(item.tank_no)
      if ('new_tank_no' in item && item.new_tank_no) group.add(item.new_tank_no)
    }
    for (const item of row.missing) {
      if (item.tank_no) numbers.ferment.add(item.tank_no)
    }
  }
  return { seed: [...numbers.seed].sort(), ferment: [...numbers.ferment].sort() }
}

export default function ScheduleDailyTable({
  productCode,
  initialBatch = '',
  initialTank = '',
  allDates = false,
  mode,
  onViewChange,
  visibleProducts,
  canOperate,
  canExport,
  canReadActuals,
}: {
  initialBatch?: string
  initialTank?: string
  allDates?: boolean
  productCode: string
  mode: 'daily' | 'batch' | 'ledger'
  onViewChange: (mode: 'daily' | 'batch' | 'ledger') => void
  visibleProducts: ReadonlyArray<{ key: string; label: string }>
  canOperate: boolean
  canExport: boolean
  canReadActuals: boolean
}) {
  const { message } = App.useApp()
  const [ledgerRevision, setLedgerRevision] = useState(0)
  const [initialRange] = useState<Range>(defaultRange)
  const fields = useViewFields()
  const [start] = useState(() => {
    const sameProduct = !fields?.get('product') || fields.get('product') === productCode
    const read = (name: string) => sameProduct ? fields?.get(name) : undefined
    const filters = {
      batch: (read('batch') ?? initialBatch).slice(0, 64),
      seed: (read('seed') ?? '').slice(0, 64),
      ferment: (read('tank') ?? initialTank).slice(0, 64),
    }
    const dates = view.dates(read('dates') ?? '')
    const valid = dates && (hasTankNumber(filters) || dates[1].diff(dates[0], 'day') < 92)
    const chosen = valid ? dates : allDates || read('all') === '1' ? null : undefined
    const range = resolveRange(chosen, filters, initialRange)
    const status = ['已关联', '仅有实绩', '待录入', '产量缺失', '待核对'].find(v => v === read('status'))
    const query: ScheduleDailyQueryParams = {
      product: productCode,
      ...(filters.batch ? { batch_no: filters.batch } : {}),
      ...(filters.ferment ? { ferment_tank_no: filters.ferment } : {}),
      ...(filters.seed ? { seed_tank_no: filters.seed } : {}),
      ...(range ? asDates(range) : {}),
      ...(status ? { data_status: status } : {}),
      ...(read('pending') === '1' ? { only_pending: true } : {}),
      ...(read('hideBlank') === '1' ? { hide_blank: true } : {}),
    }
    return { filters, chosen, query }
  })
  const [chosenRange, setChosenRange] = useState<Range | null | undefined>(start.chosen)
  const [filters, setFilters] = useState(start.filters)
  const range = resolveRange(chosenRange, filters, initialRange)
  const [query, setQuery] = useState(start.query)
  useSaveField('batch', query.batch_no)
  useSaveField('tank', query.ferment_tank_no)
  useSaveField('seed', query.seed_tank_no)
  useSaveField('dates', view.range.write(chosenRange))
  useSaveField('all', chosenRange === null ? '1' : undefined)
  useSaveField('status', query.data_status)
  useSaveField('pending', query.only_pending ? '1' : undefined)
  useSaveField('hideBlank', query.hide_blank ? '1' : undefined)
  const [result, setResult] = useState<{
    data: ScheduleDailyOverview
    query: ScheduleDailyQueryParams
  } | null>(null)
  const data = result?.data
  const [tankOptions, setTankOptions] = useState<TankOptions>({ seed: [], ferment: [] })
  const [todos, setTodos] = useState<ScheduleTodos | null>(null)
  const [todoError, setTodoError] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [todoOpen, setTodoOpen] = useState(false)
  const [register, setRegister] = useState<AnomalyRegisterTarget | null>(null)
  const latestRequest = useRef<symbol | null>(null)

  const refreshAll = useCallback(async () => {
    const id = Symbol()
    latestRequest.current = id
    setLoading(true)
    setError('')
    const summary =
      mode === 'ledger'
        ? Promise.resolve()
        : getScheduleDailySummary(query)
            .then((res) => {
              if (id !== latestRequest.current) return
              if (res.code !== 200) throw Error(res.message || '加载失败')
              setResult({ data: res.data, query })
              const filtered = query.batch_no || query.seed_tank_no || query.ferment_tank_no
              setTankOptions(previous => collectTankOptions(res.data, filtered ? previous : undefined))
            })
            .catch(() => {
              if (id === latestRequest.current) {
                setError('汇总加载失败，请重新查询')
                setResult(null)
              }
            })
            .finally(() => {
              if (id === latestRequest.current) setLoading(false)
            })
    const pending = getScheduleTodos(productCode)
      .then((res) => {
        if (id !== latestRequest.current) return
        if (res.code !== 200) throw Error()
        setTodos(res.data)
        setTodoError(false)
      })
      .catch(() => {
        if (id === latestRequest.current) {
          setTodoError(true)
          setTodos(null)
        }
      })
    await Promise.all([summary, pending])
  }, [productCode, query, mode])

  useEffect(() => {
    let active = true
    void Promise.resolve().then(() => {
      if (active) void refreshAll()
    })
    const handleFocus = () => {
      void refreshAll()
    }
    window.addEventListener('focus', handleFocus)
    return () => {
      active = false
      latestRequest.current = null
      window.removeEventListener('focus', handleFocus)
    }
  }, [refreshAll])

  const runTodoAction = async (
    key: string,
    action: () => Promise<{ code: number; message?: string }>,
    success: string,
  ) => {
    setBusyKey(key)
    try {
      const result = await action()
      if (result.code !== 200) {
        message.error(result.message || '操作失败')
        return
      }
      message.success(success)
      await refreshAll()
    } catch {
      message.error('操作失败，请重新查询处理结果')
    } finally {
      setBusyKey(null)
    }
  }
  const apply = useCallback((
    next: Filters,
    nextRange = resolveRange(chosenRange, next, initialRange),
  ) => {
    if (
      !hasTankNumber(next) && nextRange &&
      nextRange[1].startOf('day').diff(nextRange[0].startOf('day'), 'day') >= 92
    ) {
      message.warning('一次最多查询 92 天，请缩小日期范围')
      return false
    }
    setQuery(previous => ({
      ...previous,
      ...(nextRange ? asDates(nextRange) : { date_from: undefined, date_to: undefined }),
      batch_no: next.batch.trim() || undefined,
      seed_tank_no: next.seed.trim() || undefined,
      ferment_tank_no: next.ferment.trim() || undefined,
    }))
    return true
  }, [chosenRange, initialRange, message])
  useEffect(() => {
    if (
      filters.batch.trim() === (query.batch_no ?? '') &&
      filters.seed.trim() === (query.seed_tank_no ?? '') &&
      filters.ferment.trim() === (query.ferment_tank_no ?? '')
    ) return
    const timer = window.setTimeout(() => apply(filters), 500)
    return () => window.clearTimeout(timer)
  }, [apply, filters, query.batch_no, query.seed_tank_no, query.ferment_tank_no])

  const editFilter = (field: keyof Filters, value = '', selected = false) => {
    const next = { ...filters, [field]: value }
    setFilters(next)
    if (selected || !value) apply(next)
  }
  const reset = () => {
    setChosenRange(undefined)
    setFilters(emptyFilters)
    setQuery({ product: productCode, ...asDates(initialRange) })
  }
  const params = new URLSearchParams({
    product: productCode,
    view: mode,
  })
  if (query.date_from && query.date_to) {
    params.set('date_from', query.date_from)
    params.set('date_to', query.date_to)
  }
  if (query.seed_tank_no) params.set('seed_tank_no', query.seed_tank_no)
  if (query.ferment_tank_no) params.set('ferment_tank_no', query.ferment_tank_no)
  if (query.batch_no) params.set('batch_no', query.batch_no)
  if (query.data_status) params.set('data_status', query.data_status)
  if (query.only_pending) params.set('only_pending', 'true')
  if (query.hide_blank) params.set('hide_blank', 'true')
  const actions = {
    onRegister: canOperate ? setRegister : undefined,
    onRestore: canOperate
      ? (id: string) =>
          void runTodoAction(
            'restore-change:' + id,
            () => restoreScheduleChange(productCode, id),
            '已撤销标记，这处变动重新进入待处理',
          )
      : undefined,
  }
  const todoCount = todos
    ? todos.drafts.filter((d) => d.status === 'pending').length +
      todos.changes.length +
      todos.missing.length
    : 0

  const trackingPanel = (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr)', gap: 16 }}>
      <Space wrap size={8}>
        <DatePicker.RangePicker
          style={{ width: 238 }}
          value={range}
          allowClear
          placeholder={['不限开始', '不限结束']}
          onChange={(r) => {
            const selected: Range | null = r?.[0] && r[1] ? [r[0], r[1]] : null
            if (apply(filters, selected)) setChosenRange(selected)
          }}
        />
        <Input
          placeholder="批号"
          value={filters.batch}
          allowClear
          maxLength={64}
          style={{ width: 112 }}
          onChange={(e) => editFilter('batch', e.target.value)}
          onPressEnter={() => apply(filters)}
        />
        {tankKinds.map(kind => (
          <AutoComplete
            key={kind}
            aria-label={tankLabels[kind]}
            placeholder={tankLabels[kind]}
            value={filters[kind]}
            allowClear
            maxLength={64}
            style={{ width: 88 }}
            onChange={value => editFilter(kind, value)}
            onSelect={value => editFilter(kind, value, true)}
            options={tankOptions[kind]
              .filter(value => value.toUpperCase().includes(filters[kind].trim().toUpperCase()))
              .map(value => ({ value }))}
          />
        ))}
        {canReadActuals && <Select aria-label="数据状态" placeholder="数据状态" allowClear
          style={{ width: 116 }} value={query.data_status}
          options={['已关联', '仅有实绩', '待录入', '产量缺失', '待核对'].map(value => ({ value, label: value }))}
          onChange={value => setQuery({ ...query, data_status: value })} />}
        <Button onClick={() => apply(filters)}>查询</Button>
        <Button onClick={reset}>重置</Button>
        <Checkbox
          checked={!!query.only_pending}
          onChange={(e) => setQuery({ ...query, only_pending: e.target.checked })}
        >
          只看待补录
        </Checkbox>
        {mode === 'daily' && (
          <Checkbox
            checked={!!query.hide_blank}
            onChange={(e) => setQuery({ ...query, hide_blank: e.target.checked })}
          >
            隐藏无安排的日子
          </Checkbox>
        )}
        {canExport && (
          <Button
            icon={<DownloadOutlined />}
            href={'/api/v1/production/schedule-anomalies/daily/export?' + params}
            data-testid="daily-export"
          >
            导出 Excel
          </Button>
        )}
      </Space>
      {data && (
        <Space wrap size={20}>
          {mode === 'batch' ? (
            <Typography.Text strong>{data.batches.length} 个批次</Typography.Text>
          ) : (
            <Typography.Text>
              待补录 {data.days.filter((d) => d.status === 'pending' || d.missing.length).length} 天
            </Typography.Text>
          )}
          <Typography.Text>
            排产变动 {data.days.reduce((n, d) => n + d.changes.length, 0)} 处
          </Typography.Text>
          <Typography.Text>
            异常登记 {data.days.reduce((n, d) => n + d.anomalies.length, 0)} 条
          </Typography.Text>
          {data.plan_uploaded_at && (
            <Typography.Text type="secondary">
              排产更新于 {dayjs(data.plan_uploaded_at).format('YYYY-MM-DD HH:mm')}
            </Typography.Text>
          )}
        </Space>
      )}
      <Spin spinning={loading}>
        {error ? (
          <Typography.Text type="danger">{error}</Typography.Text>
        ) : (
          data &&
          (mode === 'batch' ? (
            <>
              {canReadActuals && <ScheduleYieldTrend data={data} query={result.query} />}
              <BatchTracking product={productCode}
                rows={data.batches}
                hasTurn={['MV', 'LV'].includes(productCode)}
                {...actions}
              />
            </>
          ) : (
            <DailyTracking product={productCode}
              days={data.days}
              rows={data.batches}
              hasTurn={['MV', 'LV'].includes(productCode)}
              {...actions}
            />
          ))
        )}
      </Spin>
    </div>
  )
  return (
    <>
      <Tabs
        activeKey={mode}
        onChange={(key) => onViewChange(key as typeof mode)}
        destroyOnHidden
        tabBarExtraContent={
          <Space wrap>
            {' '}
            <Button onClick={() => setTodoOpen(true)}>
              待处理事项{todoCount ? '（' + todoCount + '）' : ''}
            </Button>
            {canOperate && (
              <Button type="primary" onClick={() => setRegister(registerTarget(null, null))}>
                登记异常
              </Button>
            )}
          </Space>
        }
        items={[
          { key: 'batch', label: '按批次跟踪', children: mode === 'batch' ? trackingPanel : null },
          { key: 'daily', label: '按日期汇总', children: mode === 'daily' ? trackingPanel : null },
          {
            key: 'ledger',
            label: '异常台账',
            children: (
              <ScheduleAnomalyLedger currentProduct={productCode}
                visibleProducts={visibleProducts}
                canOperate={canOperate}
                canExport={canExport}
                refreshVersion={ledgerRevision}
                externalRegistration
                onChanged={refreshAll}
              />
            ),
          },
        ]}
      />
      <Drawer
        title="待处理事项"
        open={todoOpen}
        onClose={() => setTodoOpen(false)}
        size="large"
        destroyOnHidden
      >
        {todoError ? (
          <Typography.Text type="danger">待处理事项加载失败，请重新查询</Typography.Text>
        ) : !todos ? (
          <Spin />
        ) : !todos.drafts.length && !todos.changes.length && !todos.missing.length ? (
          <Typography.Text type="secondary">当前产品没有待处理事项</Typography.Text>
        ) : (
          <ScheduleTodoPanel
            drafts={todos.drafts}
            changes={todos.changes}
            missing={todos.missing}
            canOperate={canOperate}
            busyKey={busyKey}
            onRegister={setRegister}
            onDismissNote={(draft) =>
              void runTodoAction(
                `dismiss-note:${draft.note_key}`,
                () =>
                  dismissScheduleNote({
                    product: productCode,
                    note_key: draft.note_key,
                    text: draft.text,
                  }),
                '已忽略该备注',
              )
            }
            onRestoreNote={(draft) =>
              void runTodoAction(
                `restore-note:${draft.note_key}`,
                () => restoreScheduleNote(productCode, draft.note_key),
                '已恢复该备注',
              )
            }
            onDismissChange={(change) =>
              void runTodoAction(
                `dismiss-change:${change.id}`,
                () => dismissScheduleChange(productCode, change.id),
                '已标记为不用处理',
              )
            }
          />
        )}
      </Drawer>
      <ScheduleAnomalyFormModal
        productCode={productCode}
        open={register !== null}
        initialDate={register?.date ?? null}
        initialBatchNo={register?.batchNo}
        initialStage={register?.stage}
        initialTankNo={register?.tankNo}
        initialType={register?.type}
        initialReason={register?.reason}
        noteKey={register?.noteKey}
        onCancel={() => setRegister(null)}
        onSaved={async () => {
          setRegister(null)
          if (mode === 'ledger') setLedgerRevision((n) => n + 1)
          await refreshAll()
        }}
      />
    </>
  )
}
