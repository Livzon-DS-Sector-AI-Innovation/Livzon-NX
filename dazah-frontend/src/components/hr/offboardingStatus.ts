import dayjs from 'dayjs'
import type { OffboardingRecord } from '@/types/hr'

const feishuSyncStates = {
  unlinked: { label: '未关联', color: 'default' },
  linked: { label: '已关联', color: 'default' },
  synced: { label: '已同步', color: 'success' },
  pending: { label: '待同步', color: 'processing' },
  review_required: { label: '待核对', color: 'warning' },
  deleting: { label: '待确认删除', color: 'warning' },
} satisfies Record<NonNullable<OffboardingRecord['feishu_sync_state']>, { label: string; color: string }>

const feishuSyncReasons = {
  legacy_intent: '旧任务缺少待写字段',
  missing_baseline: '缺少原值核对依据',
  field_changed: '飞书字段已修改',
  target_missing: '飞书原记录已不存在',
} satisfies Record<NonNullable<OffboardingRecord['feishu_sync_reason']>, string>

export function getOffboardingFeishuStatus(record: OffboardingRecord) {
  const state = record.feishu_sync_state && feishuSyncStates[record.feishu_sync_state]
  return state && {
    ...state,
    reason: record.feishu_sync_reason && feishuSyncReasons[record.feishu_sync_reason],
  }
}

/** 最后工作日当天仍在职；缺少有效日期时不推断状态。 */
export function getOffboardingEmploymentStatus(
  lastWorkingDay: string | undefined,
  today = dayjs().format('YYYY-MM-DD'),
): '在职' | '离职' | null {
  if (!lastWorkingDay || !/^\d{4}-\d{2}-\d{2}$/.test(lastWorkingDay)) return null
  const date = dayjs(lastWorkingDay)
  if (!date.isValid() || date.format('YYYY-MM-DD') !== lastWorkingDay) return null
  return today > lastWorkingDay ? '离职' : '在职'
}
