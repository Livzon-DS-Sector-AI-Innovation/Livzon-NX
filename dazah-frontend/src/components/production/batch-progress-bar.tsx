'use client'

import { useId, useState, type ReactNode } from 'react'
import { CheckCircleOutlined, ClockCircleOutlined, MinusCircleOutlined, SyncOutlined } from '@ant-design/icons'
import { Segmented, theme } from 'antd'
import styles from './batchProgress.module.css'

export interface BatchProgressBarProps {
  title?: ReactNode
  doneCount: number
  pendingCount: number
  runningCount: number
  idleCount: number
  doneYieldKg: number | null
  plannedCapacityKg: number | null
  historical?: boolean
  labels?: Partial<Record<'done' | 'pending' | 'running' | 'idle' | 'noPlan', string>>
  hideZeroLegend?: boolean
}

type Basis = 'batches' | 'capacity'

const kg = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

function percent(value: number) {
  if (value > 0 && value < 0.01) return '<0.01'
  const rounded = Number(value.toFixed(2))
  if (rounded === 100 && value !== 100) return value < 100 ? '<100' : '>100'
  return String(rounded)
}

function CompletionGauge({ label, rate, detail, capacity }: {
  label: string
  rate: number | null
  detail: string
  capacity: boolean
}) {
  const { token } = theme.useToken()
  const gradient = useId()
  const fill = rate == null ? 0 : Math.min(100, Math.max(0, rate))
  const reading = rate == null ? '—' : percent(rate)
  return (
    <div
      className={styles.gauge}
      role={rate == null ? undefined : 'progressbar'}
      aria-label={rate == null ? undefined : label}
      aria-valuemin={rate == null ? undefined : 0}
      aria-valuemax={rate == null ? undefined : 100}
      aria-valuenow={rate == null ? undefined : fill}
      aria-valuetext={rate == null ? undefined : `${reading}% · ${detail}`}
      style={{ color: capacity ? token.colorPrimary : token.colorSuccess }}
    >
      <svg viewBox="0 0 112 112" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id={gradient} x1="0" y1="0" x2="1" y2="1">
            <stop stopColor={capacity ? token.colorPrimary : 'var(--completed)'} />
            <stop offset="1" stopColor={capacity ? 'var(--active)' : 'color-mix(in oklab, var(--completed) 60%, currentColor)'} />
          </linearGradient>
        </defs>
        <circle className={styles.scale} cx="56" cy="56" r="53" strokeWidth="3" pathLength="120" strokeDasharray=".34 2.66" />
        <circle className={styles.track} cx="56" cy="56" r="44" strokeWidth="8" />
        {fill > 0 && (
          <circle
            data-testid="progress-arc"
            className={styles.arc}
            cx="56" cy="56" r="44" strokeWidth="8" pathLength="100"
            transform="rotate(-90 56 56)" stroke={`url(#${gradient})`}
            strokeLinecap={fill > 3 && fill < 97 ? 'round' : 'butt'}
            strokeDasharray={`${fill} 100`}
          />
        )}
      </svg>
      <div className={styles.reading}>
        <div className={styles.percent} style={reading.length > 6 ? { fontSize: 15 } : undefined}>
          {reading}{rate != null && <small>%</small>}
        </div>
        <span className={styles.label}>{label}</span>
      </div>
    </div>
  )
}

export default function BatchProgressBar({
  title = '本月发酵进度', doneCount, pendingCount, runningCount, idleCount,
  doneYieldKg, plannedCapacityKg, historical = false, labels = {}, hideZeroLegend = false,
}: BatchProgressBarProps) {
  const [preference, setPreference] = useState<Basis>()
  const total = doneCount + pendingCount + runningCount + idleCount
  const hasPlan = plannedCapacityKg != null && plannedCapacityKg > 0
  const available = hasPlan && doneYieldKg != null
  const capacity = available && preference !== 'batches'
  const rate = capacity ? doneYieldKg / plannedCapacityKg * 100 : total ? doneCount / total * 100 : null
  const actual = capacity ? kg.format(doneYieldKg) : String(doneCount)
  const plan = capacity ? kg.format(plannedCapacityKg) : String(total)
  const units = capacity ? 'kg' : '批'
  const statuses = [
    { key: 'done', label: labels.done ?? '已完成', count: doneCount, color: 'var(--completed)', Icon: CheckCircleOutlined },
    { key: 'pending', label: labels.pending ?? '待出产量', count: pendingCount, color: 'var(--waiting)', Icon: ClockCircleOutlined },
    { key: 'running', label: labels.running ?? '运行中', count: runningCount, color: 'var(--active)', Icon: SyncOutlined },
    { key: 'idle', label: labels.idle ?? '未开始', count: idleCount, color: 'var(--inactive)', Icon: MinusCircleOutlined },
  ].filter(item => !hideZeroLegend || item.count > 0 || item.key === 'done')

  return (
    <div className={styles.container}>
      <div className={styles.layout}>
        <div className={styles.summary}>
          <CompletionGauge
            label={capacity ? '产量达成率' : '批次完成率'}
            rate={rate}
            detail={`${actual} / ${plan} ${units}`}
            capacity={capacity}
          />
          <div className={styles.detail}>
            <div className={styles.title}>{title}</div>
            <div className={styles.total}>
              {rate == null ? '暂无批次' : <>
                {labels.done ?? '已录产量'} <strong>{actual}</strong> / {plan} {units}
              </>}
            </div>
            {!historical && (
              <div className={styles.options}>
                <Segmented<Basis>
                  size="small"
                  aria-label="进度统计方式"
                  value={capacity ? 'capacity' : 'batches'}
                  onChange={setPreference}
                  options={[
                    { label: '批次数量', value: 'batches' },
                    { label: '产量 (kg)', value: 'capacity', disabled: !available },
                  ]}
                />
                {!available && (
                  <span className={styles.reason}>
                    {hasPlan ? '暂无产量数据' : labels.noPlan ?? '未设置计划产能'}
                  </span>
                )}
              </div>
            )}
          </div>
        </div>
        {/* 只有批数具有完整的状态分布。产量模式只改变左侧达成率。 */}
        <ul className={styles.distribution} aria-label="各状态批次数及占比">
          {statuses.map(({ key, label, count, color, Icon }) => {
            const share = total ? count / total * 100 : 0
            return (
              <li key={key}>
                <div className={styles.status}>
                  <Icon aria-hidden style={{ color }} />{label}
                </div>
                <div className={styles.amount}>
                  <strong>{count}</strong><span className={styles.unit}> 批</span>
                  <span className={styles.share}>{total ? percent(share) + '%' : '—'}</span>
                </div>
                <div className={styles.rail} aria-hidden="true">
                  <div data-testid={`batch-seg-${key}`} style={{ width: share + '%', backgroundColor: color }} />
                </div>
              </li>
            )
          })}
        </ul>
      </div>
    </div>
  )
}
