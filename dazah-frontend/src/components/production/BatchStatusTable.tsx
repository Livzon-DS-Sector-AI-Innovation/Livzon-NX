'use client'

import { Button, Space, Table, Tag, Tooltip, Typography } from 'antd'
import type { ButtonProps } from 'antd'
import type { ColumnType, ColumnsType } from 'antd/es/table'
import { CheckCircleOutlined, ToolOutlined, UndoOutlined } from '@ant-design/icons'
import { ActualTimeMark, fmtShort } from './board-time'
import Link from 'next/link'
import type { BoardBatch, BoardBatchStage, BoardBatchStep } from '@/types/production'

const { Text } = Typography

const STAGE_TEXT: Record<BoardBatchStage, string> = {
  seed: '种子',
  seed2: '二级种子',
  ferment: '发酵',
  turn: '倒罐',
  dump: '放罐',
}

export interface BatchStatusTableProps {
  batches: BoardBatch[]
  /** 只有当前扎帐月能操作；历史周期只读 */
  isCurrent: boolean
  canOperate: boolean
  canDelete: boolean
  batchHref?: (batchNo: string) => string
  onConfirmInoculation: (batch: BoardBatch) => void
  onMarkMaintenance: (batch: BoardBatch) => void
  onReleaseMaintenance: (batch: BoardBatch) => void
}

/** 合并列的内容签名：同组相邻行签名相同才合并（如其中一批弃种时各自显示） */
function mergedSignature(row: BoardBatch): string {
  // 只比较合并列里看得见的内容：移种、放罐两列只显示时刻——同组的批各自在自己罐里
  // 放罐时罐号不同，但倒罐前的发酵罐、放罐罐号都不在合并列里
  return JSON.stringify([
    row.stage,
    row.abandoned,
    row.abandon_reason,
    row.anomalies,
    row.seed,
    row.seed2,
    row.ferment?.actual_at,
    row.ferment?.plan_at,
    row.turn,
    row.cycle_hours,
    row.cultured_hours,
    row.dump?.actual_at,
    row.dump?.plan_at,
    row.maintenance,
  ])
}

/**
 * 每一行在合并列上的 rowSpan：两批一组（美伐他汀、霉酚酸的复合批号）的相邻行共用
 * 一格并居中；批号、倒罐前的发酵罐、操作各自一行。
 */
function rowSpansFor(batches: BoardBatch[]): number[] {
  const signatures = new Map<string, string>()
  const mergeable = batches.map((row) => {
    if (!row.group_id) return false
    const signature = mergedSignature(row)
    const known = signatures.get(row.group_id)
    if (known === undefined) signatures.set(row.group_id, signature)
    return known === undefined || known === signature
  })
  return batches.map((row, index) => {
    if (!mergeable[index]) return 1
    if (index > 0 && mergeable[index - 1] && batches[index - 1].group_id === row.group_id) {
      return 0
    }
    let count = 1
    while (
      index + count < batches.length &&
      mergeable[index + count] &&
      batches[index + count].group_id === row.group_id
    ) {
      count += 1
    }
    return count
  })
}

function stageLabel(stage: BoardBatchStage, steps: BoardBatchStage[]): string {
  // 三级发酵的产品有二级种子，一级种子写全称以示区分
  if (stage === 'seed' && steps.includes('seed2')) return '一级种子'
  return STAGE_TEXT[stage]
}

/** 当前阶段：走到哪一步哪一步加粗变蓝，走完的标绿，还没开始的标黄 */
function StageSteps({ row }: { row: BoardBatch }) {
  if (row.abandoned) {
    return (
      <Space size={4}>
        <Tag color="error" style={{ marginRight: 0 }}>
          弃种
        </Tag>
        <Text type="danger">{row.abandon_reason}</Text>
      </Space>
    )
  }
  const currentIndex = row.stage ? row.steps.indexOf(row.stage) : -1
  return (
    <span data-testid="batch-stage-steps">
      {row.steps.map((step, index) => {
        const isCurrent = index === currentIndex
        const isNext = currentIndex === -1 && index === 0
        const isDone = currentIndex !== -1 && index < currentIndex
        return (
          <span key={step}>
            {index > 0 && <Text type="secondary"> › </Text>}
            <Text
              strong={isCurrent}
              style={{
                color: isCurrent
                  ? 'var(--color-primary)'
                  : isDone
                    ? 'var(--color-success)'
                    : isNext
                      ? 'var(--color-warning)'
                      : undefined,
              }}
            >
              {stageLabel(step, row.steps)}
            </Text>
          </span>
        )
      })}
      {currentIndex === -1 && (
        <Text type="secondary" style={{ marginInlineStart: 6 }}>
          （待接种）
        </Text>
      )}
    </span>
  )
}

/** 时刻格：排产值；已有实际值的显示实际值并加「实」角标（悬停看计划与偏差） */
function StepTime({ step }: { step?: BoardBatchStep | null }) {
  if (!step?.plan_at && !step?.actual_at) {
    return <Text type="secondary">—</Text>
  }
  return (
    <>
      {fmtShort(step.actual_at ?? step.plan_at)}
      {step.actual_at ? (
        <ActualTimeMark actual={step.actual_at} plan={step.plan_at} />
      ) : null}
    </>
  )
}

function TankCell({ step }: { step?: BoardBatchStep | null }) {
  return step?.tank_no ? <span>{step.tank_no}</span> : <Text type="secondary">—</Text>
}

/** 行尾小图标按钮：不带文字，功能名放在悬浮提示和无障碍标签里 */
function ActionButton({ label, ...buttonProps }: { label: string } & ButtonProps) {
  const button = (
    <Button
      type="text"
      size="small"
      aria-label={label}
      // 24px 的方块（主题的小按钮是 36px 高，会把行撑高）；上下负 margin 让它
      // 只占一行文字的高度，行高仍由文字决定
      style={{ height: 24, width: 24, marginBlock: -4 }}
      {...buttonProps}
    />
  )
  // 禁用的按钮不响应鼠标事件：提示挂在外层，悬浮时仍能说明为什么不可用
  return (
    <Tooltip title={label}>
      {buttonProps.disabled ? <span className="inline-flex">{button}</span> : button}
    </Tooltip>
  )
}

/** 后端判定当前阶段不适用时的原因（权限和历史周期另行说明） */
function disabledReason(batch: BoardBatch, action: 'confirm' | 'maintenance'): string {
  if (batch.abandoned) return '弃种批次'
  if (action === 'confirm') {
    if (!batch.ferment) return '没有进罐安排'
    if (!batch.ferment.tank_no) return '没有对应的罐'
    return '进罐当天可用'
  }
  return batch.action_tank_no ? '当前不可用' : '没有对应的罐'
}

export default function BatchStatusTable({
  batches,
  isCurrent,
  canOperate,
  canDelete,
  batchHref,
  onConfirmInoculation,
  onMarkMaintenance,
  onReleaseMaintenance,
}: BatchStatusTableProps) {
  const rowSpans = rowSpansFor(batches)
  // 合并列只在跨行的格子里保留最上面一行
  const onMergedCell = (_row: BoardBatch, index?: number) => ({
    rowSpan: rowSpans[index ?? 0] ?? 1,
  })
  const hasSeed2 = batches.some((row) => row.seed2)
  const hasTurn = batches.some((row) => row.turn)
  const maxSteps = Math.max(1, ...batches.map((row) => row.steps.length))

  // 种子罐 / 种子时刻两类列结构相同，只是取的字段和渲染不同
  const stepColumn = (
    key: string,
    title: string,
    width: number,
    stepOf: (row: BoardBatch) => BoardBatchStep | null,
    kind: 'tank' | 'time',
  ): ColumnType<BoardBatch> => ({
    title,
    key,
    width,
    onCell: onMergedCell,
    render: (_: unknown, row: BoardBatch) =>
      kind === 'tank' ? <TankCell step={stepOf(row)} /> : <StepTime step={stepOf(row)} />,
  })

  const seedColumns: ColumnsType<BoardBatch> = hasSeed2
    ? [
        stepColumn('seed', '一级种子罐', 100, (row) => row.seed, 'tank'),
        stepColumn('seed_time', '接种时间', 104, (row) => row.seed, 'time'),
        stepColumn('seed2', '二级种子罐', 100, (row) => row.seed2, 'tank'),
        stepColumn('seed2_time', '进罐时间', 104, (row) => row.seed2, 'time'),
      ]
    : [
        stepColumn('seed', '种子罐', 90, (row) => row.seed, 'tank'),
        stepColumn('seed_time', '接种时间', 104, (row) => row.seed, 'time'),
      ]

  const columns: ColumnsType<BoardBatch> = [
    {
      title: '批号',
      dataIndex: 'batch_no',
      key: 'batch_no',
      width: 132,
      // 弃种：批号划掉标红，原因写在当前阶段一栏
      render: (value: string, row) => {
        const label = row.abandoned ? (
          <Text type="danger" delete>
            {value}
          </Text>
        ) : (
          <Text strong>{value}</Text>
        )
        return batchHref ? <Link href={batchHref(value)}>{label}</Link> : label
      },
    },
    {
      title: '当前阶段',
      key: 'stage',
      width: 70 + maxSteps * 58,
      onCell: onMergedCell,
      render: (_: unknown, row) => <StageSteps row={row} />,
    },
    ...seedColumns,
    {
      title: hasTurn ? '发酵罐（倒罐前）' : '发酵罐',
      key: 'ferment',
      width: hasTurn ? 130 : 90,
      render: (_: unknown, row) => <TankCell step={row.ferment} />,
    },
    {
      title: '移种时间',
      key: 'transfer',
      width: 124,
      onCell: onMergedCell,
      render: (_: unknown, row) => <StepTime step={row.ferment} />,
    },
    ...(hasTurn
      ? [
          {
            title: '倒罐后',
            key: 'turn',
            width: 150,
            onCell: onMergedCell,
            render: (_: unknown, row: BoardBatch) =>
              row.turn?.tank_no || row.turn?.plan_at ? (
                <span>
                  {row.turn.tank_no ? `${row.turn.tank_no} ` : ''}
                  {fmtShort(row.turn.plan_at)}
                </span>
              ) : (
                <Text type="secondary">—</Text>
              ),
          },
        ]
      : []),
    {
      title: '已培养',
      key: 'cultured',
      width: 80,
      onCell: onMergedCell,
      render: (_: unknown, row) =>
        row.cultured_hours == null ? (
          <Text type="secondary">—</Text>
        ) : (
          `${Math.max(0, Math.floor(row.cultured_hours))}h`
        ),
    },
    {
      title: '计划总周期',
      key: 'cycle',
      width: 96,
      onCell: onMergedCell,
      render: (_: unknown, row) =>
        row.cycle_hours == null ? (
          <Text type="secondary">—</Text>
        ) : (
          `${Math.round(row.cycle_hours)}h`
        ),
    },
    {
      title: '预估放罐',
      key: 'dump',
      width: 124,
      onCell: onMergedCell,
      render: (_: unknown, row) => <StepTime step={row.dump} />,
    },
    {
      title: '备注',
      key: 'note',
      ellipsis: true,
      onCell: onMergedCell,
      render: (_: unknown, row) => {
        if (!row.maintenance && !row.anomalies.length) {
          return <Text type="secondary">—</Text>
        }
        return (
          <Space size={4} wrap>
            {row.maintenance && <Tag color="warning">{row.maintenance.note}</Tag>}
            {row.anomalies.map((item) => (
              <Tag key={`${item.anomaly_type}-${item.reason}`} color="warning">
                {item.type_label}：{item.reason}
              </Tag>
            ))}
          </Space>
        )
      },
    },
    {
      title: '操作',
      key: 'actions',
      width: 76,
      render: (_: unknown, row) => {
        const tank = row.action_tank_no ? `：${row.action_tank_no}` : ''
        const release = row.actions.release_maintenance
        const confirmLabel = row.ferment?.actual_at ? '改移种时间' : '确认移种'
        const maintenanceLabel = release ? `解除检修${tank}` : `标记检修${tank}`
        // 可用 = 当前周期 × 权限 × 后端按阶段判定；不可用时悬浮说明原因
        const why = (
          allowed: boolean,
          permitted: boolean,
          permission: string,
          reason: string,
        ): string | null =>
          !isCurrent
            ? '历史周期只读'
            : !permitted
              ? permission
              : allowed
                ? null
                : reason
        const confirmWhy = why(
          row.actions.confirm_inoculation,
          canOperate,
          '需要操作权限',
          disabledReason(row, 'confirm'),
        )
        const maintenanceWhy = release
          ? why(true, canDelete, '需要删除权限', '')
          : why(
              row.actions.mark_maintenance,
              canOperate,
              '需要操作权限',
              disabledReason(row, 'maintenance'),
            )
        const labelOf = (label: string, reason: string | null) =>
          reason === null ? label : `${label}（${reason}）`
        // 用块级 flex 排两个按钮：行内排布会把按钮的基线算进行高，行高就不由文字决定
        return (
          <div style={{ display: 'flex', alignItems: 'center' }}>
            <ActionButton
              label={labelOf(confirmLabel, confirmWhy)}
              data-testid="batch-confirm-inoculation"
              disabled={confirmWhy !== null}
              icon={<CheckCircleOutlined />}
              onClick={() => onConfirmInoculation(row)}
            />
            <ActionButton
              label={labelOf(maintenanceLabel, maintenanceWhy)}
              data-testid="batch-maintenance"
              danger={release}
              disabled={maintenanceWhy !== null}
              icon={release ? <UndoOutlined /> : <ToolOutlined />}
              onClick={() =>
                release ? onReleaseMaintenance(row) : onMarkMaintenance(row)
              }
            />
          </div>
        )
      },
    },
  ]

  return (
    <div data-testid="batch-status-table" className="batch-status-table">
      <style>{`
        /* 在途批次多时（霉酚酸最多 14 批）也要一屏放得下：行高压到约 22px */
        .batch-status-table .ant-table-thead > tr > th,
        .batch-status-table .ant-table-tbody > tr > td {
          padding-top: 2px !important;
          padding-bottom: 2px !important;
        }
        /* 表格里的文字跟随单元格字号（Typography 默认 14px，会把行高撑到 26px） */
        .batch-status-table .ant-table-tbody .ant-typography {
          font-size: inherit;
          line-height: inherit;
        }
      `}</style>
      <Table
        rowKey="batch_no"
        size="small"
        columns={columns}
        dataSource={batches}
        pagination={false}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '当前没有在途批次' }}
      />
    </div>
  )
}
