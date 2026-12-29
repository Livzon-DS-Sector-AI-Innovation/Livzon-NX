import { useMemo } from 'react'
import type { Designer, Flow, Step } from './reportingConfig'
import css from './workflowMap.module.css'

// Use the dispatch key, not the stage prefix. Card titles are editable independently.
const points = [
  { key: '01.01', label: '上报卡片', actor: '发起上报的员工' },
  { key: '01.02', label: '上报提醒', actor: '提醒人' },
  { key: '01.06', label: '初次核查', actor: '车间核查人' },
  { key: '01.07', label: '核查分工异常', actor: '异常接收人' },
  { key: '02.06', label: '车间派单', actor: '整改负责人' },
  { key: '02.08', label: '派单分工异常', actor: '异常接收人' },
  { key: '03.06', label: '整改任务', actor: '本单派单名单' },
  { key: '04.09', label: '整改复核', actor: '原核查人' },
  { key: '04.11', label: '待复核通知', actor: '本单整改人员' },
  { key: '05.07', label: '退回补充', actor: '原整改人员' },
  { key: '05.11', label: '重新整改', actor: '原整改人员' },
  { key: '05.16', label: '一般隐患核奖', actor: '一般核定人' },
  { key: '05.21', label: '重大隐患核奖', actor: '重大核定人' },
  { key: '06.06', label: '一般隐患结果通知', actor: '原上报人' },
  { key: '06.12', label: '重大隐患结果通知', actor: '原上报人' },
] as const

type Point = (typeof points)[number]

export function businessPoint(key: string) {
  return points.find(point => point.key === key)
}

function configuredRecipients(key: Point['key'], flow: Flow) {
  switch (key) {
    case '01.02': return flow.alerts
    case '01.07':
    case '02.08': return flow.exceptions
    case '05.16': return flow.general
    case '05.21': return flow.major
    case '01.06': return flow.workshops.flatMap(w => w.checkers)
    case '02.06': return flow.workshops.flatMap(w => w.leaders)
  }
}

function recipient(point: Point, flow: Flow, names: Map<string, string>) {
  const configured = configuredRecipients(point.key, flow)
  if (!configured) return { text: point.actor, warning: '' }
  const role = point.key === '01.06' ? 'checkers' : point.key === '02.06' ? 'leaders' : null
  // Even test cards route to the exception branch if the workshop has no assignee.
  if (role && !configured.length) return { text: point.actor, warning: '待配置' }
  const vacancies = role ? flow.workshops.filter(w => !w[role].length).length : 0
  const testing = flow.mode === '测试'
  const ids = [...new Set(testing ? flow.testers : configured)]
  const people = ids.map(id => names.get(id)).filter(Boolean)
  const warning = !ids.length ? '待配置'
    : people.length !== ids.length ? '人员已失效'
    : vacancies ? vacancies + ' 个车间待配置' : ''
  const label = testing ? '测试人员' : point.actor
  const text = people.length ? label + ' · ' + people.join('、') : label
  return { text, warning }
}

type MapProps = {
  flow: Flow
  nodes: Step[]
  people: Designer['people']
  unavailable?: boolean
  selected: string
  onSelect: (key: string) => void
}

export function WorkflowMap({ flow, nodes, people, selected, unavailable, onSelect }: MapProps) {
  const names = useMemo(() => new Map(people.map(person => [person.id, person.name])), [people])
  const available = new Set(nodes.map(node => node.key))

  function point(key: Point['key'], trigger?: string, tone?: 'notice' | 'exception' | 'return') {
    const item = businessPoint(key)
    if (!item || !available.has(key)) return null
    const { text, warning } = recipient(item, flow, names)
    const feedback = key === '01.06' && (flow.notify_on_rejection ? '未通过反馈上报人' : '反馈已关')
    return <button type="button" className={css.point} data-tone={tone} data-point={key}
      aria-pressed={selected === key} onClick={() => onSelect(key)}>
      <span className={css.heading}>
        <strong>{item.label}</strong>
        {trigger && <small>{trigger}</small>}
        {feedback && <small>{feedback}</small>}
      </span>
      <span className={css.recipient}>
        <span title={text}>{text}</span>
        {warning && <em>{unavailable && warning === '人员已失效' ? '待核对' : warning}</em>}
      </span>
    </button>
  }

  return <div className={css.diagram} role="group" aria-label="隐患上报流程图">
    <ol className={css.timeline}>
      <li className={css.stage}>
        <div className={css.pair}>
          {point('01.01')}
          {point('01.02', '提交后', 'notice')}
        </div>
      </li>
      <li className={css.stage}>
        <div className={css.pair}>
          {point('01.06')}
          {point('01.07', '缺核查人时', 'exception')}
        </div>
      </li>
      <li className={css.stage}>
        <div className={css.pair}>
          {point('02.06', '初核通过后')}
          {point('02.08', '缺负责人时', 'exception')}
        </div>
      </li>
      <li className={css.stage}>{point('03.06', '派单后')}</li>
      <li className={css.stage}>
        <div className={css.pair}>
          {point('04.09', '整改提交后')}
          {point('04.11', '复核卡送达后', 'notice')}
        </div>
        <div className={css.returns} role="group" aria-label="复核退回后重新提交整改">
          {point('05.07', '回到整改', 'return')}
          {point('05.11', '回到整改', 'return')}
        </div>
      </li>
      <li className={css.stage}>
        <div className={css.fork}>复核通过，按隐患等级核奖</div>
        <div className={css.awards}>
          <div className={css.track} role="group" aria-label="一般隐患">
            {point('05.16')}
            {point('06.06', '核定后', 'notice')}
          </div>
          <div className={css.track} role="group" aria-label="重大隐患">
            {point('05.21')}
            {point('06.12', '核定后', 'notice')}
          </div>
        </div>
      </li>
    </ol>
  </div>
}
