import type { components, operations } from '@/types/generated/schema'

type Api = components['schemas']
export type Flow = Api['HazardFlowConfig']
export type FlowUpdate = Api['HazardFlowUpdate']
export type Designer = Api['HazardDesigner']
export type Directory = Api['HazardDirectory']
export type DirectoryImport = Api['HazardDirectoryImport']
export type Step = Api['HazardNode']
export type Insertion = Api['HazardInsertion']
export type Ledger = Api['HazardPage']
export type Detail = Api['HazardDetail']
export type Row = Api['HazardSummary']
type ListQuery = NonNullable<operations['reports_api_v1_safety_hazard_reporting_get']['parameters']['query']>
export type Sheet = NonNullable<ListQuery['sheet']>

export const sheets = [
  { key: 'reports', label: '隐患上报台账' },
  { key: 'rectifications', label: '隐患整改表' },
  { key: 'rewards', label: '隐患奖励评定表' },
  { key: 'dispatch', label: '车间派单回执' },
  { key: 'submissions', label: '整改填报回执' },
  { key: 'reviews', label: '整改复核回执' },
  { key: 'awards', label: '奖励核定回执' },
] as const satisfies readonly { key: Sheet, label: string }[]

export function ledgerSheet(key: string | null) {
  return sheets.find(sheet => sheet.key === key) ?? sheets[0]
}
export const base = '/safety/hazard-reporting'
export const pageKey = 'safety:risk-hazard:hazard-inspection:hazard-reporting'

export const roles = {
  '提醒人': 'alerts', '异常接收人': 'exceptions', '一般核定人': 'general', '重大核定人': 'major',
} as const

export function roleFor(step: Step) {
  return step.target in roles ? roles[step.target as keyof typeof roles] : null
}

export function sendsCard(step: Step) {
  return step.key === '01.01' || step.kind === '通知' || step.kind === '办理'
}

export function sendingPositions(flow: Flow, steps: Step[]) {
  const positions: string[] = []
  for (const step of steps) {
    const title = flow.settings[step.key]?.title || step.title
    if (sendsCard(step)) {
      const label = step.key === '01.01' ? '上报卡片' : title
      const branch = step.key === '06.06' ? '一般 · ' : step.key === '06.12' ? '重大 · ' : ''
      positions.push(branch + label)
    }
    if (step.key === '01.06') positions.push('初核未通过反馈' + (flow.notify_on_rejection ? '' : '（关闭）'))
    if (flow.settings[step.key]?.copy_to.length) positions.push(title + ' · 知会')
    for (const a of flow.additions) if (a.after === step.key) positions.push(a.title)
  }
  return positions
}

export function configIssue(flow: Flow) {
  if (flow.mode === '测试' && !flow.testers.length) return '请选择测试接收人'
  if (flow.mode !== '停用' && !flow.workshops.length) return '请在车间分工中选择隐患所在车间'
  if (flow.workshops.some(w => !w.name.trim())) return '请填写发生车间，或移除空白分工'
  if (new Set(flow.workshops.map(w => w.name.trim())).size !== flow.workshops.length) return '同一车间只能配置一次'
  if (flow.mode === '正式') {
    for (const [name, role] of Object.entries(roles)) {
      if (!flow[role].length) return '请配置' + name
    }
  }
  if (flow.additions.some(a => !a.title.trim() || !a.message.trim() || !a.copy_to.length)) return '通知需填写名称、接收人和消息内容'
  if (Object.values(flow.settings).some(s => !s.title.trim())) return '请填写消息标题'
  return ''
}
