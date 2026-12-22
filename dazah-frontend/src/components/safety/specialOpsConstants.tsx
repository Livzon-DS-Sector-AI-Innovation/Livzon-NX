// ═══════════════════════════════════════════════════════════════
// Special Operations — shared constants
// Used by: SpecialOpsManagement / SpecialOpsReportPanel / SpecialOpsLedger
// ═══════════════════════════════════════════════════════════════

import {
  FireOutlined,
  AlertOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  AimOutlined,
  DropboxOutlined,
  ExpandOutlined,
  CarryOutOutlined,
} from '@ant-design/icons'

// ── DESIGN.md Token Colors ──
export const T = {
  primary: 'var(--color-primary)', error: '#E03131', warning: 'var(--color-warning)', success: 'var(--color-success)',
  ink: 'var(--color-ink)', charcoal: 'var(--color-charcoal)', slate: 'var(--color-slate)', steel: 'var(--color-steel)',
  muted: 'var(--color-stone)', hairline: 'var(--color-hairline)', surface: 'var(--color-surface-soft)', canvas: 'var(--color-canvas)',
  sky: 'var(--color-info-soft)', lavender: 'var(--color-primary-soft)', peach: 'var(--color-warning-soft)', rose: 'var(--color-error-soft)',
  mint: 'var(--color-success-soft)', yellow: 'var(--color-warning-soft)',
}

// ── Operation type labels, colors & icons ──
export const OP_TYPE_CONFIG: Record<string, { label: string; color: string; bg: string; icon: React.ReactNode }> = {
  hot_work: { label: '动火作业', color: 'var(--color-error)', bg: 'var(--color-error-soft)', icon: <FireOutlined /> },
  confined_space: { label: '受限空间', color: 'var(--color-primary)', bg: 'var(--color-primary-soft)', icon: <DropboxOutlined /> },
  height_work: { label: '高处作业', color: 'var(--color-info)', bg: 'var(--color-info-soft)', icon: <ExpandOutlined /> },
  temporary_electricity: { label: '临时用电', color: 'var(--color-warning)', bg: 'var(--color-warning-soft)', icon: <ThunderboltOutlined /> },
  blind_plate: { label: '盲板抽堵', color: 'var(--color-success)', bg: 'var(--color-success-soft)', icon: <AimOutlined /> },
  excavation: { label: '动土作业', color: 'var(--color-primary)', bg: 'var(--color-primary-soft)', icon: <ToolOutlined /> },
  lifting: { label: '起重吊装', color: 'var(--color-info)', bg: 'var(--color-info-soft)', icon: <CarryOutOutlined /> },
  road_breaking: { label: '断路作业', color: 'var(--color-primary)', bg: 'var(--color-primary-soft)', icon: <AlertOutlined /> },
}

export const OP_LEVEL_LABELS: Record<string, string> = {
  special: '特级', grade1: '一级', grade2: '二级', not_applicable: '不涉及',
}

export const OP_LEVEL_OPTIONS = [
  { value: 'special', label: '特级' },
  { value: 'grade1', label: '一级' },
  { value: 'grade2', label: '二级' },
  { value: 'not_applicable', label: '不涉及' },
]

export const STATUS_CONFIG: Record<string, { color: string; bg: string; label: string }> = {
  draft: { color: 'var(--color-steel)', bg: 'var(--color-surface-soft)', label: '草稿' },
  submitted: { color: 'var(--color-warning)', bg: 'var(--color-warning-soft)', label: '审批中' },
  approved: { color: 'var(--color-success)', bg: 'var(--color-success-soft)', label: '已审批' },
  rejected: { color: 'var(--color-error)', bg: 'var(--color-error-soft)', label: '已驳回' },
}

export const STATUS_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'draft', label: '草稿' },
  { value: 'submitted', label: '审批中' },
  { value: 'approved', label: '已审批' },
  { value: 'rejected', label: '已驳回' },
]

export const RISK_LEVEL_OPTIONS = [
  { value: 'level_1', label: '重大风险' },
  { value: 'level_2', label: '较大风险' },
  { value: 'level_3', label: '一般风险' },
  { value: 'level_4', label: '低风险' },
]

// Ordered operation type keys for stats cards
export const OP_TYPE_KEYS = [
  'hot_work', 'confined_space', 'height_work', 'temporary_electricity',
  'blind_plate', 'excavation', 'lifting', 'road_breaking',
]
