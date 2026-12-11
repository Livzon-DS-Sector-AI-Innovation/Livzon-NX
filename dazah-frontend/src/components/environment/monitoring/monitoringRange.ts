import type { Dayjs } from 'dayjs'

export type MonitoringGranularity = 'realtime' | 'minute' | 'hour' | 'day'

const LIMIT_SECONDS = {
  minute: 24 * 60 * 60,
  hour: 31 * 24 * 60 * 60,
  day: 366 * 24 * 60 * 60,
} as const

export function historyRangeMessage(
  granularity: MonitoringGranularity,
  begin: Dayjs,
  end: Dayjs,
): string | undefined {
  if (granularity === 'realtime') return undefined
  if (end.isBefore(begin)) return '结束时间不能早于开始时间'
  const seconds = end.diff(begin, 'second')
  if (granularity === 'minute' && seconds > LIMIT_SECONDS.minute) return '分钟数据最多查询 1 天'
  if (granularity === 'hour' && seconds > LIMIT_SECONDS.hour) return '小时数据最多查询 31 天'
  if (granularity === 'day' && seconds > LIMIT_SECONDS.day) return '日均值最多查询 366 天'
  return undefined
}
