import dayjs from 'dayjs'
import { describe, expect, it } from 'vitest'
import { historyRangeMessage } from './monitoringRange'

describe('historyRangeMessage', () => {
  it('rejects a minute query longer than one day before any request', () => {
    expect(historyRangeMessage(
      'minute',
      dayjs('2026-12-10 00:00:00'),
      dayjs('2026-12-11 00:00:01'),
    )).toBe('分钟数据最多查询 1 天')
  })

  it('accepts a single day of minute data', () => {
    expect(historyRangeMessage(
      'minute',
      dayjs('2026-12-11 00:00:00'),
      dayjs('2026-12-11 23:59:59'),
    )).toBeUndefined()
  })
})
