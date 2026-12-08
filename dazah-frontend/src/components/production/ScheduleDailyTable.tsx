'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  App,
  Button,
  Checkbox,
  DatePicker,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { DownloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { Dayjs } from 'dayjs'
import dayjs from 'dayjs'
import {
  dismissScheduleChange,
  dismissScheduleNote,
  getScheduleDailySummary,
  getScheduleTodos,
  restoreScheduleChange,
  restoreScheduleNote,
} from '@/actions/production'
import type {
  ScheduleAnomalyStage,
  ScheduleDailyChange,
  ScheduleDailyDay,
  ScheduleDailyEvent,
  ScheduleDailyOverview,
  ScheduleTodos,
} from '@/types/production'
import { useProductContextStore } from '@/stores/product-context'
import ScheduleAnomalyFormModal from './ScheduleAnomalyFormModal'
import ScheduleTodoPanel, { type AnomalyRegisterTarget } from './ScheduleTodoPanel'

const { Text } = Typography

// 与后端一致：一次最多查三个月
const MAX_RANGE_DAYS = 92
// 默认看最近一周到往后四周：既能看到刚发生的变化，也能看到接下来的安排
const defaultRange = (): [Dayjs, Dayjs] => [
  dayjs().subtract(6, 'day'),
  dayjs().add(25, 'day'),
]
const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

const STATUS_COLORS: Record<ScheduleDailyDay['status'], string> = {
  pending: 'warning',
  explained: 'success',
  registered: 'processing',
  normal: 'default',
  blank: 'default',
}

/** 排产表上的安排时刻：有时刻显示到分，只有日期的只显示月日 */
function formatPlannedAt(value?: string | null): string {
  if (!value) return '—'
  const moment = dayjs(value)
  return moment.hour() === 0 && moment.minute() === 0
    ? moment.format('MM-DD')
    : moment.format('MM-DD HH:mm')
}

function formatClock(value?: string | null): string {
  return value ? dayjs(value).format('MM-DD HH:mm') : ''
}

/** 安排阶段 → 异常登记阶段（二级种子归到种子） */
function toAnomalyStage(stage: ScheduleDailyEvent['stage']): ScheduleAnomalyStage {
  return stage === 'seed2' ? 'seed' : stage
}

interface DayRow extends ScheduleDailyDay {
  key: string
}

/**
 * 排产按日期汇总：一天一行，把当天的排产安排、换表变动、异常登记放在一起看。
 * 表格上方集中列出待处理事项（待确认的减批备注、待补录原因的变动、漏录的进罐），
 * 处理完就不再出现；待补录的日子也可以直接登记原因（带好日期和批号）。
 * 当前产品由页面级产品导航（BoardNavBlocks）决定。
 */
export default function ScheduleDailyTable({
  canOperate,
  canExport,
}: {
  /** 是否可登记异常（无权限时不显示"补录原因"） */
  canOperate: boolean
  /** 是否可导出 Excel（导出是单独授权的敏感操作，与操作权限分开） */
  canExport: boolean
}) {
  const { message } = App.useApp()
  const productCode = useProductContextStore((state) => state.productCode)
  const [range, setRange] = useState<[Dayjs, Dayjs]>(defaultRange)
  const [onlyPending, setOnlyPending] = useState(false)
  const [hideBlank, setHideBlank] = useState(false)

  const [data, setData] = useState<ScheduleDailyOverview | null>(null)
  const [todos, setTodos] = useState<ScheduleTodos | null>(null)
  const [loading, setLoading] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  // 请求序号：切换日期或产品后，晚返回的旧响应不能覆盖新结果
  const requestIdRef = useRef(0)
  // 正在提交的待处理操作（按钮转圈），同一时间只提交一个
  const [busyKey, setBusyKey] = useState<string | null>(null)

  const [register, setRegister] = useState<AnomalyRegisterTarget | null>(null)

  const loadTodos = useCallback(async (product: string, requestId: number) => {
    const response = await getScheduleTodos(product)
    if (requestId !== requestIdRef.current) return
    // 待处理事项只是辅助提示：拉不到不影响汇总表使用
    if (response.code === 200) setTodos(response.data)
  }, [])

  const loadRange = useCallback(
    async (product: string, target: [Dayjs, Dayjs]) => {
      const requestId = (requestIdRef.current += 1)
      setLoading(true)
      setLoadError(null)
      try {
        const response = await getScheduleDailySummary({
          product,
          date_from: target[0].format('YYYY-MM-DD'),
          date_to: target[1].format('YYYY-MM-DD'),
        })
        if (requestId !== requestIdRef.current) return
        if (response.code !== 200) {
          setLoadError(response.message || '加载失败，请重试')
          return
        }
        setData(response.data)
        setLoaded(true)
      } finally {
        if (requestId === requestIdRef.current) setLoading(false)
      }
    },
    [],
  )

  // 汇总与待处理事项一起刷新：登记、忽略、标记之后两边都要跟着变
  const refreshAll = useCallback(
    async (product: string, target: [Dayjs, Dayjs]) => {
      // loadRange 一调用就把请求序号加一；待处理事项按同一个序号判断新旧
      const pending = loadRange(product, target)
      await Promise.all([pending, loadTodos(product, requestIdRef.current)])
    },
    [loadRange, loadTodos],
  )

  useEffect(() => {
    if (!productCode) return
    // 推迟到微任务，避免 effect 内同步 setState 触发级联渲染
    void Promise.resolve().then(() => refreshAll(productCode, defaultRange()))
    // 初始加载与产品切换时按默认范围拉取；日期范围由查询按钮生效
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [productCode])

  // 待处理的操作（忽略 / 恢复 / 不用处理 / 撤销）：成功后刷新汇总与待处理事项
  const runTodoAction = useCallback(
    async (
      key: string,
      action: () => Promise<{ code: number; message?: string }>,
      successText: string,
    ) => {
      setBusyKey(key)
      try {
        const response = await action()
        if (response.code !== 200) {
          message.error(response.message || '操作失败，请重试')
          return
        }
        message.success(successText)
        await refreshAll(productCode, range)
      } finally {
        setBusyKey(null)
      }
    },
    [message, productCode, range, refreshAll],
  )

  const handleQuery = () => {
    // 含首尾两天的跨度
    const span = range[1].startOf('day').diff(range[0].startOf('day'), 'day') + 1
    if (span > MAX_RANGE_DAYS) {
      message.warning(`一次最多查询 ${MAX_RANGE_DAYS} 天，请缩小日期范围`)
      return
    }
    void loadRange(productCode, range)
  }

  const handleReset = () => {
    const next = defaultRange()
    setRange(next)
    void loadRange(productCode, next)
  }

  // 只有一处未说明的变动时把批号和阶段一并带上；多处时只带日期，由登记人自己填
  const registerTarget = useCallback((row: DayRow) => {
    const unresolved = row.changes.filter(
      (change) => !change.explained && !change.restored && !change.dismissed,
    )
    const single = unresolved.length === 1 ? unresolved[0] : null
    setRegister({
      date: row.date,
      batchNo: single?.batch_no ?? null,
      stage: single ? toAnomalyStage(single.stage) : null,
      tankNo: single?.tank_no ?? null,
      type: null,
      reason: null,
      noteKey: null,
    })
  }, [])

  const restoreDismissed = useCallback(
    (change: ScheduleDailyChange) =>
      runTodoAction(
        `restore-change:${change.id}`,
        () => restoreScheduleChange(productCode, change.id),
        '已撤销标记，这处变动重新进入待处理',
      ),
    [productCode, runTodoAction],
  )

  const tableColumns = useMemo<ColumnsType<DayRow>>(() => {
    const columns: ColumnsType<DayRow> = [
      {
        title: '日期',
        dataIndex: 'date',
        key: 'date',
        width: 150,
        fixed: 'left',
        render: (value: string) => {
          const isToday = value === dayjs().format('YYYY-MM-DD')
          return (
            <Space size={6}>
              <Text strong={isToday} style={{ whiteSpace: 'nowrap' }}>
                {dayjs(value).format('MM-DD')} {WEEKDAYS[dayjs(value).day()]}
              </Text>
              {isToday && (
                <Tag color="processing" style={{ marginRight: 0 }}>
                  今天
                </Tag>
              )}
            </Space>
          )
        },
      },
      {
        title: '状态',
        dataIndex: 'status',
        key: 'status',
        width: 92,
        render: (_: unknown, row) =>
          row.status === 'blank' ? (
            <Text type="secondary">无安排</Text>
          ) : (
            <Tag color={STATUS_COLORS[row.status]} style={{ marginRight: 0 }}>
              {row.status_label}
            </Tag>
          ),
      },
      {
        title: '排产安排（当前）',
        dataIndex: 'events',
        key: 'events',
        width: 330,
        render: (events: ScheduleDailyEvent[]) =>
          events.length ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {events.map((event, index) => (
                <div key={`${event.stage}-${event.batch_no}-${index}`}>
                  <Tag style={{ marginRight: 6 }}>{event.stage_label}</Tag>
                  <Text delete={event.change_kind === 'removed'}>
                    {event.batch_no}
                    {event.tank_no ? ` · ${event.tank_no}` : ''}
                    {event.planned_time ? ` · ${event.planned_time}` : ''}
                  </Text>{' '}
                  {event.change_kind === 'removed' && (
                    <Tag style={{ marginRight: 0 }}>已取消</Tag>
                  )}
                  {event.change_kind === 'added' && (
                    <Tag color="processing" style={{ marginRight: 0 }}>
                      新加
                    </Tag>
                  )}
                  {event.change_kind === 'moved' && (
                    <Tag color="warning" style={{ marginRight: 6 }}>
                      调整
                    </Tag>
                  )}
                  {event.moved_from && (
                    <Text type="secondary">从 {event.moved_from} 挪来</Text>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <Text type="secondary">—</Text>
          ),
      },
      {
        title: '实际进罐',
        dataIndex: 'events',
        key: 'actual',
        width: 170,
        render: (events: ScheduleDailyEvent[]) => {
          const lines = events
            .filter((event) => event.stage === 'ferment')
            .map((event) => ({
              batchNo: event.batch_no,
              inoculated: formatClock(event.actual_inoculated_at),
              dumped: formatClock(event.actual_dumped_at),
              // 安排日已过却没有实际记录：标成未录入，不和"还没到时间"混在一起
              missing: event.actual_missing === true,
            }))
            .filter((line) => line.inoculated || line.dumped || line.missing)
          if (!lines.length) return <Text type="secondary">—</Text>
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {lines.map((line) => (
                <div key={line.batchNo}>
                  {line.missing ? (
                    <Text type="secondary">未录入</Text>
                  ) : (
                    line.inoculated || '—'
                  )}
                  {line.dumped && (
                    <Text type="secondary">　放罐 {line.dumped}</Text>
                  )}
                </div>
              ))}
            </div>
          )
        },
      },
      {
        title: '排产变动',
        dataIndex: 'changes',
        key: 'changes',
        width: 340,
        render: (changes: ScheduleDailyChange[]) =>
          changes.length ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {changes.map((change) => (
                <div key={change.id}>
                  <Tooltip
                    title={
                      change.recorded_at
                        ? `换表时间：${formatClock(change.recorded_at)}${
                            change.recorded_by_name
                              ? `（${change.recorded_by_name}）`
                              : ''
                          }`
                        : ''
                    }
                  >
                    <Text>
                      {change.change_label}　{change.stage_label} {change.batch_no}
                      {change.tank_no ? ` · ${change.tank_no}` : ''}
                      {change.change_kind === 'moved' &&
                        `：${formatPlannedAt(change.old_at)} → ${formatPlannedAt(change.new_at)}`}
                      {change.change_kind === 'moved' &&
                        change.new_tank_no &&
                        change.new_tank_no !== change.tank_no &&
                        `（改到 ${change.new_tank_no}）`}
                    </Text>
                  </Tooltip>{' '}
                  {change.restored ? (
                    <Tag style={{ marginRight: 0 }}>已恢复</Tag>
                  ) : change.dismissed ? (
                    <>
                      <Tag style={{ marginRight: canOperate ? 6 : 0 }}>不用处理</Tag>
                      {canOperate && (
                        <Button
                          type="link"
                          size="small"
                          style={{ padding: 0, height: 'auto' }}
                          loading={busyKey === `restore-change:${change.id}`}
                          onClick={() => void restoreDismissed(change)}
                        >
                          撤销
                        </Button>
                      )}
                    </>
                  ) : change.explained ? (
                    <Tag color="success" style={{ marginRight: 0 }}>
                      已说明
                    </Tag>
                  ) : (
                    <Tag color="warning" style={{ marginRight: 0 }}>
                      未补录原因
                    </Tag>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <Text type="secondary">—</Text>
          ),
      },
      {
        title: '异常登记',
        dataIndex: 'anomalies',
        key: 'anomalies',
        render: (anomalies: ScheduleDailyDay['anomalies']) =>
          anomalies.length ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {anomalies.map((anomaly) => (
                <div key={anomaly.id}>
                  <Tag style={{ marginRight: 6 }}>{anomaly.anomaly_type_label}</Tag>
                  <Text>
                    {anomaly.stage_label ? `${anomaly.stage_label} ` : ''}
                    {anomaly.batch_no ? `${anomaly.batch_no}：` : ''}
                    {anomaly.reason}
                  </Text>
                  <Text type="secondary">（{anomaly.created_by_name || '—'}）</Text>
                </div>
              ))}
            </div>
          ) : (
            <Text type="secondary">—</Text>
          ),
      },
    ]
    if (canOperate) {
      columns.push({
        title: '操作',
        key: 'actions',
        width: 104,
        fixed: 'right',
        render: (_: unknown, row) =>
          row.status === 'pending' ? (
            <Button type="link" size="small" onClick={() => registerTarget(row)}>
              补录原因
            </Button>
          ) : (
            '—'
          ),
      })
    }
    return columns
  }, [canOperate, registerTarget, restoreDismissed, busyKey])

  const rows = useMemo<DayRow[]>(
    () =>
      (data?.days ?? [])
        .filter((day) => {
          if (onlyPending && day.status !== 'pending') return false
          if (hideBlank && day.status === 'blank') return false
          return true
        })
        .map((day) => ({ ...day, key: day.date })),
    [data, onlyPending, hideBlank],
  )

  // 导出与汇总同口径；相对路径经前端代理下载（带会话 Cookie）
  const exportUrl = () => {
    const params = new URLSearchParams()
    params.set('product', productCode)
    params.set('date_from', range[0].format('YYYY-MM-DD'))
    params.set('date_to', range[1].format('YYYY-MM-DD'))
    return `/api/v1/production/schedule-anomalies/daily/export?${params.toString()}`
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <ScheduleTodoPanel
        drafts={todos?.drafts ?? []}
        changes={todos?.changes ?? []}
        missing={todos?.missing ?? []}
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

      <Space wrap size={8}>
        <DatePicker.RangePicker
          value={range}
          allowClear={false}
          onChange={(next) => {
            if (next && next[0] && next[1]) setRange([next[0], next[1]])
          }}
        />
        <Button onClick={handleQuery}>查询</Button>
        <Button onClick={handleReset}>重置</Button>
        <Checkbox
          checked={onlyPending}
          onChange={(event) => setOnlyPending(event.target.checked)}
        >
          只看待补录
        </Checkbox>
        <Checkbox
          checked={hideBlank}
          onChange={(event) => setHideBlank(event.target.checked)}
        >
          隐藏无安排的日子
        </Checkbox>
        {canExport && (
          <Button
            icon={<DownloadOutlined />}
            href={exportUrl()}
            data-testid="daily-export"
          >
            导出 Excel
          </Button>
        )}
      </Space>

      <Space wrap size={16}>
        <Text>
          待补录 <Text strong>{data?.summary.pending_days ?? 0}</Text> 天
        </Text>
        <Text>
          排产变动 <Text strong>{data?.summary.change_count ?? 0}</Text> 处
        </Text>
        <Text>
          异常登记 <Text strong>{data?.summary.anomaly_count ?? 0}</Text> 条
        </Text>
        {data?.plan_uploaded_at && (
          <Text type="secondary">
            当前排产换表于 {formatClock(data.plan_uploaded_at)}
          </Text>
        )}
      </Space>

      <Table
        size="middle"
        loading={loading}
        rowKey="key"
        dataSource={rows}
        columns={tableColumns}
        scroll={{ x: 'max-content' }}
        pagination={false}
        locale={{
          emptyText: loadError
            ? loadError
            : loaded
              ? '所选日期范围内没有符合条件的记录'
              : '加载中…',
        }}
      />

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
          await refreshAll(productCode, range)
        }}
      />
    </div>
  )
}
