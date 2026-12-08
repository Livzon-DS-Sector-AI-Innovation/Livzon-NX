import { Tooltip } from 'antd'

// 看板时刻的展示与解析：概览页的罐状态表和「批次实时状态」表共用。
// 排产表的时刻是不带时区的北京时间；纯日期（排产日粒度）不能交给 Date 解析，
// 否则按 UTC 解释会产生时区偏移。

/** 看板时刻短格式：MM-DD HH:mm；纯日期只显示 MM-DD */
export function fmtShort(value?: string | null): string {
  if (!value) return '-'
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (dateOnly) return `${dateOnly[2]}-${dateOnly[3]}`
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '-'
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

/** 看板时刻解析：date-only（排产日粒度）按本地零点，避免 UTC 偏移 */
export function parseBoardTime(value?: string | null): Date | null {
  if (!value) return null
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (dateOnly) {
    return new Date(
      Number(dateOnly[1]),
      Number(dateOnly[2]) - 1,
      Number(dateOnly[3]),
    )
  }
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d
}

/** 实际与计划时刻的偏差文案：早/晚 N h M m（分钟精度） */
export function fmtDeviation(
  actual?: string | null,
  plan?: string | null,
): string | null {
  const a = parseBoardTime(actual)
  const p = parseBoardTime(plan)
  if (!a || !p) return null
  const diffMin = Math.round((a.getTime() - p.getTime()) / 60000)
  if (diffMin === 0) return '准点'
  const abs = Math.abs(diffMin)
  const h = Math.floor(abs / 60)
  const m = abs % 60
  const span = h ? (m ? `${h}h${m}m` : `${h}h`) : `${m}m`
  return diffMin > 0 ? `晚 ${span}` : `早 ${span}`
}

/** 实际时刻来源角标：悬停展示计划值、实际值与偏差（计划/实际分离标记） */
export function ActualTimeMark({
  actual,
  plan,
}: {
  actual?: string | null
  plan?: string | null
}) {
  const lines = [
    plan ? `计划：${fmtShort(plan)}` : null,
    `实际：${fmtShort(actual)}`,
    `偏差：${fmtDeviation(actual, plan) ?? '无计划值对照'}`,
  ].filter(Boolean)
  return (
    <Tooltip
      title={<div style={{ whiteSpace: 'pre-line' }}>{lines.join('\n')}</div>}
    >
      <sup
        data-testid="actual-time-mark"
        style={{
          color: 'var(--color-primary)',
          cursor: 'help',
          fontSize: 12,
          marginInlineStart: 2,
        }}
      >
        实
      </sup>
    </Tooltip>
  )
}
