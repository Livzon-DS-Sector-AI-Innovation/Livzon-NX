/**
 * 作业票台账前端常量（票种/状态中文映射）。
 *
 * 作业票已迁飞书妙搭：接口直接返回 permitTypeLabel/statusLabel，
 * 这里只作为缺省兜底与筛选下拉选项。
 */

export const PERMIT_TYPE_LABELS: Record<string, string> = {
  DH: '动火作业',
  SX: '受限空间作业',
  MB: '盲板抽堵作业',
  GC: '高处作业',
  DZ: '吊装作业',
  LD: '临时用电作业',
  DT: '动土作业',
  DL: '断路作业',
}

export const PERMIT_TYPE_OPTIONS = Object.entries(PERMIT_TYPE_LABELS).map(
  ([value, label]) => ({ value, label })
)

export const PERMIT_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  signing: '待签字',
  pending: '审批中',
  approved: '已通过',
  rejected: '已驳回',
  completed: '已完工',
  cancelled: '已作废',
}

export const PERMIT_STATUS_OPTIONS = Object.entries(PERMIT_STATUS_LABELS).map(
  ([value, label]) => ({ value, label })
)

/** 详情页审批步骤状态（妙搭 steps[].statusLabel 兜底）。 */
export const STEP_STATUS_LABELS: Record<string, string> = {
  pending: '待审批',
  approved: '已签署',
  rejected: '已驳回',
  skipped: '已跳过',
}

export function permitStatusLabel(status: string): string {
  return PERMIT_STATUS_LABELS[status] ?? status
}

export function permitTypeLabel(type: string): string {
  return PERMIT_TYPE_LABELS[type] ?? type
}

export function stepStatusLabel(status: string): string {
  return STEP_STATUS_LABELS[status] ?? status
}
