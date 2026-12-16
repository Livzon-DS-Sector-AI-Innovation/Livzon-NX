'use client'

import { useState } from 'react'
import Link from 'next/link'
import { fa450BatchHref } from '@/lib/fa450-source'
import { isStatinProduct, statinBatchHref } from '@/lib/statin-batches'
import { Button, Drawer, Empty, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import type {
  ScheduleAnomalyStage,
  ScheduleDailyChange,
  ScheduleDailyDay,
  ScheduleTrackingBatch,
} from '@/types/production'
import type { AnomalyRegisterTarget } from './ScheduleTodoPanel'
import styles from './ScheduleTrackingViews.module.css'

type Batch = ScheduleTrackingBatch
type Change = Batch['changes'][number] | ScheduleDailyChange
type Register = (target: AnomalyRegisterTarget) => void
type SharedProps = { product: string; onRegister?: Register; onRestore?: (id: string) => void }
const { Text } = Typography

export function registerTarget(
  batchNo: string | null,
  date: string | null,
  stage?: string | null,
  tankNo?: string | null,
): AnomalyRegisterTarget {
  return {
    batchNo,
    date,
    stage: stage === 'seed2' ? 'seed' : ((stage ?? null) as ScheduleAnomalyStage | null),
    tankNo: tankNo ?? null,
    type: null,
    reason: null,
    noteKey: null,
  }
}

function momentText(value?: string | null) {
  if (!value) return '—'
  return dayjs(value).format(value.length === 10 ? 'MM-DD' : 'MM-DD HH:mm')
}

function openChange(change: Change) {
  return !change.explained && !change.restored && !change.dismissed
}

function ChangeLine({ item, onRegister, onRestore }: { item: Change } & Omit<SharedProps, 'product'>) {
  return (
    <div className={styles.record}>
      <div>
        <strong>
          {item.change_label} · {item.stage_label}
        </strong>
        <span>
          {' '}
          {item.batch_no} {item.tank_no}
        </span>
        {item.change_kind === 'moved' && (
          <span>
            　{momentText(item.old_at)} → {momentText(item.new_at)} {item.new_tank_no}
          </span>
        )}
      </div>
      <Space wrap size={8}>
        <Text type="secondary">
          {item.event_date} · {item.recorded_by_name || '自动同步'}
          {item.recorded_at && ' · 换表 ' + momentText(item.recorded_at)}
        </Text>
        <Tag color={openChange(item) ? 'warning' : 'default'}>
          {item.restored
            ? '已恢复'
            : item.dismissed
              ? '不用处理'
              : item.explained
                ? '已说明'
                : '未补录原因'}
        </Tag>
        {openChange(item) && onRegister && (
          <Button
            type="link"
            size="small"
            onClick={() =>
              onRegister(registerTarget(item.batch_no, item.event_date, item.stage, item.tank_no))
            }
          >
            补录原因
          </Button>
        )}
        {item.dismissed && onRestore && (
          <Button type="link" size="small" onClick={() => onRestore(item.id)}>
            撤销
          </Button>
        )}
      </Space>
    </div>
  )
}

function StageCell({ row, stage }: { row: Batch; stage: string }) {
  const plans = row.events.filter(
    (e) => e.stage === stage || (stage === 'seed' && e.stage === 'seed2'),
  )
  const actual = stage === 'ferment' ? row.inoculated_at : stage === 'dump' ? row.dumped_at : null
  const hasYield = stage === 'dump' && row.yield_kg != null
  const removed = row.changes.filter(
    (c) => c.stage === stage && c.change_kind === 'removed' && !c.restored && !plans.length,
  )
  const tanks = stage === 'ferment' && row.actual_tanks?.join('、')
  if (!plans.length && !actual && !hasYield && !removed.length && !tanks)
    return <Text type="secondary">—</Text>
  return (
    <div className={styles.stage}>
      {plans.map((e) => (
        <div key={[e.batch_no, e.stage, e.date, e.planned_time, e.tank_no].join('|')}>
          <span className={styles.caption}>{e.stage === 'seed2' ? '二级种子' : '计划'}</span>
          {e.date.slice(5)} {e.planned_time} {e.tank_no && <strong>{e.tank_no}</strong>}
          {row.members.length > 1 && <small> {e.batch_no}</small>}
        </div>
      ))}
      {removed.map((c) => (
        <Text key={c.id} delete type="secondary">
          已取消 {momentText(c.old_at)} {c.tank_no}
        </Text>
      ))}
      {tanks && <div>实绩罐号 {tanks}</div>}
      {actual && (
        <div>
          <span className={styles.caption}>实际</span>
          {momentText(actual)}
        </div>
      )}
      {stage === 'ferment' && row.missing.length > 0 && <Text type="warning">实际进罐未录入</Text>}
      {hasYield && (
        <strong className={styles.amount}>
          {row.members.length > 1 ? '合计产量 ' : '产量 '}
          {row.yield_kg!.toLocaleString('zh-CN', { maximumFractionDigits: 10 })} kg
        </strong>
      )}
      {hasYield && row.yield_source && <Text type="secondary">{row.yield_source}</Text>}
      {stage === 'dump' && row.dumped_at && !hasYield && <Text type="secondary">产量未录入</Text>}
    </div>
  )
}

function BatchStatus({ row }: { row: Batch }) {
  const pending = row.changes.filter(openChange).length
  return (
    <Space wrap size={4}>
      {pending > 0 && <Tag color="warning">变动待补录 {pending}</Tag>}
      {row.missing.length > 0 && <Tag color="warning">进罐待补录</Tag>}
      {row.anomalies.length > 0 && <Tag color="processing">已登记 {row.anomalies.length}</Tag>}
      {row.changes.length > 0 && !pending && <Text type="secondary">变动已处理</Text>}
      {!row.changes.length && !row.missing.length && !row.anomalies.length && (
        <Text type="secondary">无排产变动</Text>
      )}
    </Space>
  )
}

const stageColumns = (hasTurn: boolean) => [
  ['seed', '种子'],
  ['ferment', '发酵'],
  ...(hasTurn ? [['turn', '倒罐']] : []),
  ['dump', '放罐及产量'],
]

function BatchDetail({
  product,
  active,
  hasTurn,
  onClose,
  onRegister,
  onRestore,
}: {
  active?: Batch
  hasTurn: boolean
  onClose: () => void
} & SharedProps) {
  const stages = stageColumns(hasTurn)
  return (
    <Drawer
      open={!!active}
      title={active ? active.batch_no + ' · 批次详情' : '批次详情'}
      size="large"
      onClose={onClose}
      destroyOnHidden
    >
      {active && (
        <div className={styles.detail}>
          <BatchStatus row={active} />
          <Link href={'/production/anomalies?' + new URLSearchParams({
            product, batch: active.batch_no, archive: '1',
          })}>批次档案</Link>
          {active.dumped_at && <Link href={'/production/daily-report?' + new URLSearchParams({
            day: active.dumped_at.slice(0, 10),
            product,
          })}>查看放罐当日日报</Link>}
          {active.review_reason && <Text type="warning">{active.review_reason} · 飞书放罐 {active.source_date || '—'} · 飞书产量 {active.source_kg ?? '—'} kg</Text>}
          {product === 'FA' && active.data_status && (active.dumped_at || active.inoculated_at || active.yield_kg != null) && (
            <Link href={fa450BatchHref(active.batch_no)}>查看批次生产数据</Link>
          )}
          {isStatinProduct(product) && active.data_status && (
            <Link href={statinBatchHref(product, active.batch_no)}>查看批次生产数据</Link>
          )}
          <section>
            <h3>排产与实际</h3>
            {stages.map(([stage, label]) => (
              <div key={stage} className={styles.detailStep}>
                <strong>{label}</strong>
                <StageCell row={active} stage={stage} />
              </div>
            ))}
          </section>
          <section>
            <h3>排产变动</h3>
            {active.changes.length ? (
              active.changes.map((c) => (
                <ChangeLine key={c.id} item={c} onRegister={onRegister} onRestore={onRestore} />
              ))
            ) : (
              <Text type="secondary">所选日期内无变动</Text>
            )}
          </section>
          {active.missing.map((m) => (
            <div key={m.event_date + m.batch_no}>
              进罐待补录　{m.event_date}　{m.tank_no}{' '}
              {onRegister && (
                <Button
                  onClick={() =>
                    onRegister(registerTarget(m.batch_no, m.event_date, 'ferment', m.tank_no))
                  }
                >
                  补录原因
                </Button>
              )}
            </div>
          ))}
          <section>
            <h3>异常登记</h3>
            {active.anomalies.map((a) => (
              <div key={a.id} className={styles.record}>
                {a.event_date}　{a.anomaly_type_label}　{a.reason}
              </div>
            ))}
            {!active.anomalies.length && <Text type="secondary">所选日期内无登记</Text>}
          </section>
          {onRegister && (
            <Button onClick={() => onRegister(registerTarget(active.batch_no, null))}>
              登记异常
            </Button>
          )}
        </div>
      )}
    </Drawer>
  )
}

export function BatchTracking({
  product,
  rows,
  hasTurn,
  onRegister,
  onRestore,
}: { rows: Batch[]; hasTurn: boolean } & SharedProps) {
  const [selected, setSelected] = useState<string | null>(null)
  const active = rows.find((r) => r.batch_no === selected)
  const stages = stageColumns(hasTurn)
  function target(row: Batch) {
    const change = row.changes.find(openChange)
    if (change)
      return registerTarget(change.batch_no, change.event_date, change.stage, change.tank_no)
    const missing = row.missing[0]
    if (missing)
      return registerTarget(missing.batch_no, missing.event_date, 'ferment', missing.tank_no)
    return registerTarget(row.batch_no, null)
  }
  const columns: ColumnsType<Batch> = [
    {
      title: '批号 / 罐号',
      key: 'batch',
      width: 155,
      fixed: 'left',
      render: (_, r) => {
        const tanks = [
          ...new Set(
            r.events
              .filter((e) => e.stage === 'ferment')
              .map((e) => e.tank_no)
              .filter(Boolean),
          ),
        ]
        return (
          <div>
            <Button
              type="link"
              className={styles.batchLink}
              onClick={() => setSelected(r.batch_no)}
            >
              {r.batch_no}
            </Button>
            {r.data_status && <div><Tag color={r.review_reason || r.data_status === '产量缺失' ? 'warning' : 'default'}>{r.data_status}</Tag></div>}
            <div className={styles.caption}>
              {tanks.join(' / ')}
              {r.members.length > 1 && ' · 合录'}
            </div>
          </div>
        )
      },
    },
    ...stages.map(([stage, title]) => ({
      title,
      key: stage,
      render: (_: unknown, row: Batch) => <StageCell row={row} stage={stage} />,
    })),
    {
      title: '异常处理状态',
      key: 'status',
      width: 160,
      render: (_, row) => <BatchStatus row={row} />,
    },
    ...(onRegister
      ? [
          {
            title: '操作',
            key: 'action',
            width: 105,
            render: (_: unknown, row: Batch) => {
              const pending = row.changes.some(openChange) || row.missing.length > 0
              return (
                <Button
                  type="link"
                  size="small"
                  onClick={() => {
                    if (row.changes.filter(openChange).length + row.missing.length > 1)
                      setSelected(row.batch_no)
                    else onRegister(target(row))
                  }}
                >
                  {pending ? '补录原因' : '登记异常'}
                </Button>
              )
            },
          },
        ]
      : []),
  ]
  return (
    <>
      <Table
        rowKey="batch_no"
        size="middle"
        columns={columns}
        dataSource={rows}
        rowClassName={(r) => (r.changes.some(openChange) || r.missing.length ? styles.pending : '')}
        scroll={{ x: hasTurn ? 1160 : 1020 }}
        pagination={{
          defaultPageSize: 20,
          showSizeChanger: true,
          showTotal: (total) => '共 ' + total + ' 批',
        }}
        locale={{ emptyText: '所选范围内没有符合条件的批次' }}
      />
      <BatchDetail product={product}
        active={active}
        hasTurn={hasTurn}
        onClose={() => setSelected(null)}
        onRegister={onRegister}
        onRestore={onRestore}
      />
    </>
  )
}

export function DailyTracking({
  product,
  days,
  rows,
  hasTurn,
  onRegister,
  onRestore,
}: { days: ScheduleDailyDay[]; rows: Batch[]; hasTurn: boolean } & SharedProps) {
  const [selected, setSelected] = useState<string | null>(null)
  const [batch, setBatch] = useState<string | null>(null)
  const day =
    days.find((d) => d.date === selected) ??
    days.find((d) => d.date === dayjs().format('YYYY-MM-DD')) ??
    days.find((d) => d.status === 'pending') ??
    days[0]
  if (!day) return <Empty description="所选日期范围内没有符合条件的记录" />
  const start = Math.floor(days.indexOf(day) / 7) * 7
  const byMember = new Map(
    rows.flatMap((r) => [r.batch_no, ...r.members].map((n) => [n, r] as const)),
  )
  const group = (number?: string | null) =>
    number ? (byMember.get(number)?.batch_no ?? number) : ''
  const numbers = Array.from(
    new Set(
      [...day.events, ...day.actuals, ...day.changes, ...day.anomalies, ...day.missing].map((i) =>
        group(i.batch_no),
      ),
    ),
  )
  return (
    <div className={styles.daily}>
      <nav className={styles.dates} aria-label="选择日期">
        <div className={styles.dateTitle}>
          日期 <span>{days.length} 天</span>
        </div>
        {start > 0 && (
          <button type="button" onClick={() => setSelected(days[start - 1].date)}>
            上一组日期
          </button>
        )}
        {days.slice(start, start + 7).map((d) => (
          <button
            key={d.date}
            type="button"
            aria-current={d.date === day.date ? 'date' : undefined}
            onClick={() => setSelected(d.date)}
          >
            <strong>{d.date.slice(5)}</strong>
            <span>
              {['周日', '周一', '周二', '周三', '周四', '周五', '周六'][dayjs(d.date).day()]}
            </span>
            <span className={d.status === 'pending' || d.missing.length ? styles.attention : ''}>
              {d.missing.length ? '进罐待补录' : d.status_label}
            </span>
          </button>
        ))}
        {start + 7 < days.length && (
          <button type="button" onClick={() => setSelected(days[start + 7].date)}>
            下一组日期
          </button>
        )}
      </nav>
      <section className={styles.dayBody}>
        <div className={styles.heading}>
          <h3>{day.date}</h3>
          {onRegister && (
            <Button onClick={() => onRegister(registerTarget(null, day.date))}>当天登记</Button>
          )}
        </div>
        {numbers.map((n) => (
          <article key={n} className={styles.group}>
            <h4>
              {n && byMember.has(n) ? (
                <Button type="link" className={styles.batchLink} onClick={() => setBatch(n)}>
                  {n}
                </Button>
              ) : (
                n || '未关联批号的登记'
              )}
            </h4>
            {day.events
              .filter((e) => group(e.batch_no) === n)
              .map((e, i) => (
                <div key={i} className={styles.line}>
                  <Text type="secondary">计划</Text>　{e.stage_label}　
                  {e.batch_no !== n && e.batch_no + '　'}
                  {e.tank_no}　{e.planned_time}
                  {e.change_label && (
                    <Tag>{e.change_kind === 'removed' ? '已取消' : e.change_label}</Tag>
                  )}
                  {e.moved_from && '从 ' + e.moved_from + ' 挪来'}
                  {e.actual_missing && <Text type="secondary">　进罐时间未录入</Text>}
                </div>
              ))}
            {day.actuals
              .filter((a) => group(a.batch_no) === n)
              .map((a) => (
                <div className={styles.line} key={a.stage}>
                  <Text type="secondary">实际</Text>　{a.stage === 'dump' ? '放罐' : '进罐'}　
                  {momentText(a.at)}
                  {a.stage === 'dump' && (
                    <strong className={styles.amount}>
                      　{a.yield_kg == null ? '产量未录入' : a.yield_kg + ' kg'}
                    </strong>
                  )}
                </div>
              ))}
            {day.changes
              .filter((c) => group(c.batch_no) === n)
              .map((c) => (
                <ChangeLine key={c.id} item={c} onRegister={onRegister} onRestore={onRestore} />
              ))}
            {day.missing
              .filter((m) => group(m.batch_no) === n)
              .map((m) => (
                <div key={m.batch_no + m.tank_no}>
                  <Tag color="warning">进罐待补录</Tag>
                  {onRegister && (
                    <Button
                      type="link"
                      onClick={() =>
                        onRegister(registerTarget(m.batch_no, day.date, 'ferment', m.tank_no))
                      }
                    >
                      补录原因
                    </Button>
                  )}
                </div>
              ))}
            {day.anomalies
              .filter((a) => group(a.batch_no) === n)
              .map((a) => (
                <div className={styles.record} key={a.id}>
                  <Tag>{a.anomaly_type_label}</Tag>
                  {a.stage_label} {a.tank_no}　{a.reason}　
                  <Text type="secondary">{a.created_by_name}</Text>
                </div>
              ))}
          </article>
        ))}
        {!numbers.length && <Empty description="当天没有安排或登记" />}
      </section>
      <BatchDetail product={product}
        active={batch ? byMember.get(batch) : undefined}
        hasTurn={hasTurn}
        onClose={() => setBatch(null)}
        onRegister={onRegister}
        onRestore={onRestore}
      />
    </div>
  )
}
