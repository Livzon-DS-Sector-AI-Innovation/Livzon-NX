'use client'

import type { ReactNode } from 'react'
import { Button, Card, Collapse, Popconfirm, Space, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import type {
  ScheduleAnomalyStage,
  ScheduleAnomalyType,
  ScheduleTodoChange,
  ScheduleTodoDraft,
  ScheduleTodoMissing,
} from '@/types/production'

const { Text } = Typography

/** 点"登记异常 / 补录原因"时带给登记窗口的预填信息；读不出来的留空，由登记人补 */
export interface AnomalyRegisterTarget {
  /** 发生日期（YYYY-MM-DD） */
  date: string | null
  batchNo: string | null
  stage: ScheduleAnomalyStage | null
  tankNo: string | null
  type: ScheduleAnomalyType | null
  reason: string | null
  /** 来源备注标识：登记后这条备注不再提示 */
  noteKey: string | null
}

interface Props {
  drafts: ScheduleTodoDraft[]
  changes: ScheduleTodoChange[]
  missing: ScheduleTodoMissing[]
  /** 是否可登记 / 忽略 / 标记；无权限时只列事项，不显示操作 */
  canOperate: boolean
  /** 正在提交的那一个操作（按钮转圈）；没有进行中的操作时为空 */
  busyKey?: string | null
  onRegister: (target: AnomalyRegisterTarget) => void
  onDismissNote: (draft: ScheduleTodoDraft) => void
  onRestoreNote: (draft: ScheduleTodoDraft) => void
  onDismissChange: (change: ScheduleTodoChange) => void
}

function formatClock(value?: string | null): string {
  return value ? dayjs(value).format('MM-DD HH:mm') : ''
}

/** 一条待处理事项：日期、标签、说明、来源、操作各占一列 */
function TodoRow({
  date,
  tags,
  children,
  source,
  actions,
}: {
  /** 读不出日期时为空 */
  date: string | null
  tags: ReactNode
  children: ReactNode
  source?: ReactNode
  actions?: ReactNode
}) {
  return (
    <div
      data-testid="todo-row"
      style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 28 }}
    >
      <Text
        type={date ? undefined : 'warning'}
        style={{ width: 88, flex: 'none', whiteSpace: 'nowrap' }}
      >
        {date ? dayjs(date).format('YYYY-MM-DD') : '日期待定'}
      </Text>
      <Space size={4} style={{ flex: 'none' }}>
        {tags}
      </Space>
      <div style={{ flex: 1, minWidth: 0 }}>{children}</div>
      {source && (
        <Text type="secondary" style={{ flex: 'none', whiteSpace: 'nowrap' }}>
          {source}
        </Text>
      )}
      {actions && (
        <Space size={12} style={{ flex: 'none' }}>
          {actions}
        </Space>
      )}
    </div>
  )
}

function Section({
  title,
  count,
  children,
}: {
  title: string
  count: number
  children: ReactNode
}) {
  if (count === 0) return null
  return (
    <div style={{ marginTop: 12 }}>
      <Space size={6}>
        <Text strong>{title}</Text>
        <Text type="secondary">{count}</Text>
      </Space>
      <div style={{ marginTop: 2 }}>{children}</div>
    </div>
  )
}

/**
 * 排产待处理事项：把要人处理的事集中列出来，处理完就不再出现。
 *
 * - 待确认的备注：排产表「备注」行里读出的减批草稿，登记成异常或忽略后消失；
 * - 待处理的变动：换表后还没补录原因的变动，登记原因或标记不用处理后消失；
 * - 待补录的进罐：日子过完却没有进罐记录也没登记原因的批次。
 *
 * 只负责展示和回调，拉取与提交由父组件（按日期汇总）统一处理。
 */
export default function ScheduleTodoPanel({
  drafts,
  changes,
  missing,
  canOperate,
  busyKey = null,
  onRegister,
  onDismissNote,
  onRestoreNote,
  onDismissChange,
}: Props) {
  const pendingDrafts = drafts.filter((draft) => draft.status === 'pending')
  const dismissedDrafts = drafts.filter((draft) => draft.status === 'dismissed')
  // 同一句备注写了几天时会拆成几条：提醒登记人分别登记
  const datesOfNote = new Map<string, number>()
  pendingDrafts.forEach((draft) => {
    datesOfNote.set(draft.note_key, (datesOfNote.get(draft.note_key) ?? 0) + 1)
  })

  if (!pendingDrafts.length && !changes.length && !missing.length && !dismissedDrafts.length) {
    return null
  }

  return (
    <Card
      size="small"
      title="待处理事项"
      data-testid="schedule-todo-panel"
      styles={{ body: { paddingTop: 0, paddingBottom: 8 } }}
    >
      <Section title="待确认的备注" count={pendingDrafts.length}>
        {pendingDrafts.map((draft) => (
          <TodoRow
            key={draft.note_key + (draft.event_date ?? '')}
            date={draft.event_date}
            tags={
              <>
                <Tag color="warning" style={{ marginRight: 0 }}>
                  {draft.cut_count ? `减 ${draft.cut_count} 批` : '减批'}
                </Tag>
                {draft.tank_no && <Tag style={{ marginRight: 0 }}>{draft.tank_no}</Tag>}
                {draft.stage_label && <Tag style={{ marginRight: 0 }}>{draft.stage_label}</Tag>}
              </>
            }
            actions={
              canOperate && (
                <>
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0 }}
                    onClick={() =>
                      onRegister({
                        date: draft.event_date,
                        batchNo: null,
                        stage: draft.stage,
                        tankNo: draft.tank_no,
                        type: 'reduced',
                        reason: draft.text,
                        noteKey: draft.note_key,
                      })
                    }
                  >
                    登记异常
                  </Button>
                  <Popconfirm
                    title="忽略这条备注？"
                    description="同一条备注以后换表不再提示，可在「已忽略的备注」里恢复"
                    okText="忽略"
                    cancelText="取消"
                    onConfirm={() => onDismissNote(draft)}
                  >
                    <Button
                      type="link"
                      size="small"
                      style={{ padding: 0 }}
                      loading={busyKey === `dismiss-note:${draft.note_key}`}
                    >
                      忽略
                    </Button>
                  </Popconfirm>
                </>
              )
            }
          >
            <div style={{ minWidth: 0 }}>
              <Text ellipsis={{ tooltip: draft.text }} style={{ maxWidth: '100%' }}>
                {draft.text}
              </Text>
              {(datesOfNote.get(draft.note_key) ?? 0) > 1 && (
                <div>
                  <Text type="secondary">
                    这条备注涉及 {datesOfNote.get(draft.note_key)} 天，请分别登记
                  </Text>
                </div>
              )}
            </div>
          </TodoRow>
        ))}
      </Section>

      <Section title="待处理的变动" count={changes.length}>
        {changes.map((change) => (
          <TodoRow
            key={change.id}
            date={change.event_date}
            tags={
              <>
                <Tag style={{ marginRight: 0 }}>{change.change_label}</Tag>
                <Tag style={{ marginRight: 0 }}>{change.stage_label}</Tag>
              </>
            }
            source={`${change.source_label} ${formatClock(change.recorded_at)}`.trim()}
            actions={
              canOperate && (
                <>
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0 }}
                    onClick={() =>
                      onRegister({
                        date: change.event_date,
                        batchNo: change.batch_no,
                        stage: toAnomalyStage(change.stage),
                        tankNo: change.new_tank_no || change.tank_no || null,
                        type: change.change_label === '减批' ? 'reduced' : null,
                        reason: null,
                        noteKey: null,
                      })
                    }
                  >
                    补录原因
                  </Button>
                  <Popconfirm
                    title="这处变动不用处理？"
                    description="标记后不再提示补录原因；变动记录照常保留，可在按日期汇总里撤销"
                    okText="不用处理"
                    cancelText="取消"
                    onConfirm={() => onDismissChange(change)}
                  >
                    <Button
                      type="link"
                      size="small"
                      style={{ padding: 0 }}
                      loading={busyKey === `dismiss-change:${change.id}`}
                    >
                      不用处理
                    </Button>
                  </Popconfirm>
                </>
              )
            }
          >
            <Text strong>{change.batch_no}</Text>
            {change.tank_no && <Text type="secondary"> · {change.tank_no}</Text>}
            {change.change_kind === 'moved' && (
              <Text type="secondary">
                　{formatPlannedAt(change.old_at)} → {formatPlannedAt(change.new_at)}
                {change.new_tank_no && change.new_tank_no !== change.tank_no && (
                  <>（改到 {change.new_tank_no}）</>
                )}
              </Text>
            )}
            {change.repeat > 1 && <Text type="secondary">　共 {change.repeat} 处</Text>}
          </TodoRow>
        ))}
      </Section>

      <Section title="待补录的进罐" count={missing.length}>
        {missing.map((item) => (
          <TodoRow
            key={`${item.event_date}-${item.batch_no}`}
            date={item.event_date}
            tags={
              <>
                <Tag color="warning" style={{ marginRight: 0 }}>
                  漏录
                </Tag>
                <Tag style={{ marginRight: 0 }}>{item.tank_no ?? '罐号未定'}</Tag>
              </>
            }
            actions={
              canOperate && (
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0 }}
                  onClick={() =>
                    onRegister({
                      date: item.event_date,
                      batchNo: item.batch_no,
                      stage: 'ferment',
                      tankNo: item.tank_no,
                      type: null,
                      reason: null,
                      noteKey: null,
                    })
                  }
                >
                  补录原因
                </Button>
              )
            }
          >
            <Text strong>{item.batch_no}</Text>
            <Text type="secondary">
              {' '}
              安排{item.planned_time ? ` ${item.planned_time} ` : ''}
              进罐，没有进罐记录，也没登记原因
            </Text>
          </TodoRow>
        ))}
      </Section>

      {dismissedDrafts.length > 0 && (
        <Collapse
          ghost
          size="small"
          style={{ marginTop: 8 }}
          items={[
            {
              key: 'dismissed',
              label: (
                <Space size={6}>
                  <Text type="secondary">已忽略的备注</Text>
                  <Text type="secondary">{dismissedDrafts.length}</Text>
                </Space>
              ),
              children: dismissedDrafts.map((draft) => (
                <TodoRow
                  key={draft.note_key + (draft.event_date ?? '')}
                  date={draft.event_date}
                  tags={
                    <Text type="secondary" style={{ whiteSpace: 'nowrap' }}>
                      {draft.tank_no ?? '—'}
                    </Text>
                  }
                  actions={
                    canOperate && (
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: 0 }}
                        loading={busyKey === `restore-note:${draft.note_key}`}
                        onClick={() => onRestoreNote(draft)}
                      >
                        恢复
                      </Button>
                    )
                  }
                >
                  <Text
                    type="secondary"
                    ellipsis={{ tooltip: draft.text }}
                    style={{ maxWidth: '100%' }}
                  >
                    {draft.text}
                  </Text>
                </TodoRow>
              )),
            },
          ]}
        />
      )}
    </Card>
  )
}

/** 安排阶段 → 异常登记阶段（二级种子归到种子） */
function toAnomalyStage(stage: ScheduleTodoChange['stage']): ScheduleAnomalyStage {
  return stage === 'seed2' ? 'seed' : stage
}

/** 排产表上的安排时刻：有时刻显示到分，只有日期的只显示月日 */
function formatPlannedAt(value?: string | null): string {
  if (!value) return '—'
  const moment = dayjs(value)
  return moment.hour() === 0 && moment.minute() === 0
    ? moment.format('MM-DD')
    : moment.format('MM-DD HH:mm')
}
