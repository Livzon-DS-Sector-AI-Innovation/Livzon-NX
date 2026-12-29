'use client'

import { useRef, useState } from 'react'
import { App, Button, Drawer, Input, Popconfirm, Segmented, Space, Switch, Tag, Typography } from 'antd'
import { DeleteOutlined, SaveOutlined, TeamOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { saveFlow } from './actions'
import { base, configIssue, roleFor, sendingPositions, type Designer, type Flow, type Insertion } from './reportingConfig'
import { ReportingApps } from './ReportingApps'
import { People, useReportingPeople, Workshops } from './ReportingPeople'
import { businessPoint, WorkflowMap } from './WorkflowMap'
import css from './reporting.module.css'

export default function WorkflowEditor({ model, onDirty }: { model: Designer, onDirty: (value: boolean) => void }) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  const [flow, setFlow] = useState(model.flow)
  const [secrets, setSecrets] = useState<Record<string, string>>({})
  const [selected, setSelected] = useState('01.06')
  const [drawer, setDrawer] = useState(false)
  const [saving, setSaving] = useState(false)
  const [changed, setChanged] = useState(false)
  const editor = useRef<HTMLDivElement>(null)
  const extra = flow.additions.find(a => a.id === selected)
  const step = model.nodes.find(n => n.key === (extra?.after ?? selected)) ?? model.nodes[0]
  const directory = useReportingPeople(model)
  const { picker } = directory
  const testing = selected === 'testers'
  const point = !extra && !testing ? businessPoint(step.key) : undefined
  const role = point && roleFor(step)
  const isWorkshop = point && ['01.06', '02.06'].includes(point.key)
  const title = extra?.title ?? point?.label ?? step.title
  const setting = extra ?? flow.settings[step.key] ?? {
    title: step.key === '01.01' ? '隐患台账上报' : step.title, message: '', copy_to: [],
  }
  const legacyCopies = model.nodes.filter(n => !businessPoint(n.key) && flow.settings[n.key]?.copy_to.length)
  const feedback = flow.notify_on_rejection ?? false
  const bot = flow.apps?.[0]
  const legacy = !bot && model.flow.version > 0 && model.flow.mode !== '停用'
  const botName = bot?.name ?? (legacy ? '原安全模块应用' : '未配置')
  const status = bot && !secrets[bot.app_id] ? (model.bot_connected ? '已连接' : '未连接') : undefined
  const positions = sendingPositions(flow, model.nodes)
  function edit(patch: Partial<Flow>) {
    setFlow({ ...flow, ...patch })
    setChanged(true); onDirty(true)
  }
  function update(patch: Partial<Insertion>) {
    if (extra) edit({ additions: flow.additions.map(a => a === extra ? { ...a, ...patch } : a) })
    else edit({ settings: { ...flow.settings, [step.key]: { ...setting, ...patch } } })
  }
  function open(key: string) {
    setSelected(key)
    if (window.matchMedia('(max-width: 940px)').matches) setDrawer(true)
    if (editor.current) editor.current.scrollTop = 0
  }
  function save() {
    if (flow.mode !== '停用' && !bot && !legacy) { message.warning('请先配置隐患台账专属自建应用'); return }
    if (flow.mode !== '停用' && bot && !model.flow.apps?.length) {
      message.warning('请先在停用状态保存专属应用，核对飞书人员后再启用')
      return
    }
    if (flow.mode !== '停用' && directory.unavailable) {
      message.warning('请先刷新飞书人员名单')
      return
    }
    const issue = configIssue(flow)
    if (issue) { message.warning(issue); return }
    modal.confirm({
      title: '保存第 ' + (flow.version + 1) + ' 版隐患上报流程？', okText: '确认保存', cancelText: '继续编辑',
      content: flow.mode === '正式' ? '新单将按本版分工向真实员工发送飞书卡片。测试单暂停。'
        : flow.mode === '测试' ? '正式单暂停，仅向选中的测试人发送卡片。' : '将暂停接收上报、办理卡片和发送流程通知。',
      async onOk() {
        setSaving(true)
        try {
          const result = unwrapServerActionResult(await saveFlow(flow, secrets))
          setSecrets({})
          setFlow(result); setChanged(false); onDirty(false)
          client.setQueryData([base, 'config'], { ...model, flow: result, bot_connected: status === '已连接' })
          void client.invalidateQueries({ queryKey: [base, 'config'] })
          void client.invalidateQueries({ queryKey: [base, 'directory'] })
          message.success('流程已保存')
        } catch (error) { message.error(getActionErrorMessage(error, '保存流程')) }
        finally { setSaving(false) }
      },
    })
  }
  const application = (trigger?: string) => <ReportingApps trigger={trigger} flow={flow} usage={positions} secrets={secrets}
    savedIds={model.flow.apps?.map(a => a.app_id) ?? []}
    onChange={(patch, values) => { setSecrets(values); edit(patch) }} />
  const panel = <div className={css.inside} key={selected}>
    <div className={css.between}>
      <strong>{testing ? '测试接收人' : title}</strong>
      {!testing && application(bot || legacy ? botName : '设置发送应用')}
    </div>
    {(testing || role || isWorkshop || !point) && directory.status}
    {testing ? <People label="测试人员" picker={picker} value={flow.testers} onChange={testers => edit({ testers })} />
    : <>
      {role && <People label={step.target + (role === 'exceptions' ? ' · 核查和派单共用' : '')}
        picker={picker} value={flow[role]} onChange={value => edit({ [role]: value })} />}
      {isWorkshop && <Workshops workshops={flow.workshops} departments={directory.departments}
        leaders={step.key === '02.06'} picker={picker} onChange={workshops => edit({ workshops })} />}
      {point && !isWorkshop && !role && <div className={css.between}>
        <span className={css.muted}>自动接收人</span><strong>{point.actor}</strong>
      </div>}
      {point?.key === '01.06' && <div className={css.field}>
        <div className={css.between}>
          <label htmlFor="initial-rejection">初核未通过时反馈上报人</label>
          <Switch id="initial-rejection" aria-label="初核未通过时反馈上报人" checked={feedback}
            onChange={notify_on_rejection => edit({ notify_on_rejection })} />
        </div>
        {feedback && <label className={css.field}><span>未通过时核查人必填原因，自动反馈给上报人</span>
          <Input.TextArea value={flow.rejection_message} maxLength={400} autoSize={{ minRows: 2, maxRows: 5 }}
            aria-label="反馈附言" placeholder="反馈附言（选填）" onChange={e => edit({ rejection_message: e.target.value })} />
        </label>}
      </div>}
      {extra && <div className={css.field}><span>{step.title}后通知 · 适用等级</span>
        <Segmented block value={extra.when} options={['全部','一般','重大']} onChange={(when: Insertion['when']) => update({ when })} />
      </div>}
      <details className={css.dispatch} open={!point || undefined}>
        <summary>{point ? '消息设置' : '知会设置'}{setting.copy_to.length > 0 && ' · 知会 ' + setting.copy_to.length + ' 人'}</summary>
        <div className={css.fields}>
          {point && !isWorkshop && !role && directory.status}
          <People label={extra ? '通知接收人' : '额外知会人员'} picker={picker} value={setting.copy_to}
            onChange={copy_to => update({ copy_to })} />
          <label className={css.field}><span>消息标题</span>
            <Input maxLength={80} value={setting.title} onChange={e => update({ title: e.target.value })} />
          </label>
          <label className={css.field}><span>{extra ? '通知内容' : '飞书卡片附言'}</span>
            <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} value={setting.message} maxLength={400}
              onChange={e => update({ message: e.target.value })} />
          </label>
        </div>
      </details>
      {extra && <Popconfirm title="移除此通知？" description="保存后，新单将不再触发这条通知。" okText="移除" cancelText="取消"
        onConfirm={() => { edit({ additions: flow.additions.filter(a => a !== extra) }); open(businessPoint(extra.after)?.key ?? '01.06') }}>
        <Button danger icon={<DeleteOutlined />}>移除通知</Button></Popconfirm>}
    </>}
  </div>
  return <>
    <div className={css.toolbar}>
      <Space wrap size={5}>{application()}
        {status && <Tag color={model.bot_connected ? 'success' : 'warning'}>{status}</Tag>}
        {bot && !status && <Tag>待保存验证</Tag>}
        <span className={css.muted}>{flow.version ? '第 ' + flow.version + ' 版' : '未发布'}</span>
        {changed && <Typography.Text type="warning">未保存</Typography.Text>}
      </Space>
      <Space wrap>
        <Button size="small" type={testing ? 'primary' : 'text'} icon={<TeamOutlined />}
          onClick={() => open('testers')}>测试人员{flow.testers.length ? ' · ' + flow.testers.length : ''}</Button>
        <Segmented value={flow.mode} options={['停用','测试','正式']} onChange={(mode: Flow['mode']) => {
          edit({ mode })
          if (mode === '测试') open('testers')
          else if (testing) open('01.06')
        }} />
        <Button type="primary" loading={saving} icon={<SaveOutlined />} disabled={!changed} onClick={save}>保存流程</Button>
      </Space>
    </div>
    <div className={css.layout}>
      <section className={css.center} aria-label="隐患上报流程">
        <div className={css.board}>
          <WorkflowMap flow={flow} nodes={model.nodes} people={directory.people} selected={selected}
            unavailable={directory.unavailable} onSelect={open} />
          {(!!flow.additions.length || !!legacyCopies.length) && <div className={css.legacy}>
            {flow.additions.map(a => <Button key={a.id} aria-pressed={a.id === selected} onClick={() => open(a.id)}>{a.title}</Button>)}
            {legacyCopies.map(n => <Button key={n.key} aria-pressed={n.key === selected} onClick={() => open(n.key)}>{n.title} · 知会</Button>)}
          </div>}
        </div>
      </section>
      <aside className={css.editor} ref={editor} aria-label="节点配置">{!drawer && panel}</aside>
      <Drawer open={drawer} title="流程配置" onClose={() => setDrawer(false)} destroyOnHidden>
        {drawer && panel}
      </Drawer>
    </div>
  </>
}
