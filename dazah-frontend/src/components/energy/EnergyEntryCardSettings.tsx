'use client'

import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ClockCircleOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import { App, Button, Grid, Modal, Segmented, Skeleton, Table, theme, Typography } from 'antd'
import { saveEnergyEntryCardSettings, sendEnergyEntryCard } from '@/actions/energy-ledger'
import PlatformNotice from '@/components/shared/PlatformNotice'
import {
  ledgerRequest, type EntryCardSchedule, type EntryCardSend, type EntryCardSettings, type EntryCardSettingsWrite,
} from '@/lib/api/energy-ledger'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { getUserErrorMessage } from '@/lib/user-error'
import { EnergyEntryCalendar, formatSendDates, type TemplateDraft, type TemplatePreview } from './EnergyEntryCalendar'
import { EnergyMonthlyTemplateEditor } from './EnergyMonthlyTemplateEditor'
import { EnergyEntryCardAssignments } from './EnergyEntryCardAssignments'
import { shanghaiDate } from './useEntryCardFields'
import styles from './EnergySettingsClient.module.css'

const datasets = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'] as const satisfies readonly EntryCardSchedule['dataset'][]
const key = ['energy-ledger', 'entry-card-settings']

function rowsFor(settings: EntryCardSettingsWrite): EntryCardSchedule[] {
  return datasets.map(dataset => settings.schedules.find(item => item.dataset === dataset) ?? { dataset, previous_day: false })
}

function hasChanged(row: EntryCardSchedule, original: EntryCardSchedule) {
  return (row.recipient_id ?? null) !== (original.recipient_id ?? null) ||
    (row.send_time ?? null) !== (original.send_time ?? null) ||
    Boolean(row.previous_day) !== Boolean(original.previous_day) ||
    JSON.stringify(row.assignments ?? []) !== JSON.stringify(original.assignments ?? [])
}

function hasRouting(row: EntryCardSchedule) {
  return Boolean(row.recipient_id || row.assignments?.length)
}

function renderTiming(row: EntryCardSchedule) {
  if (!row.send_time) return <Typography.Text type="secondary">{hasRouting(row) ? '仅手动发送' : '定时未开启'}</Typography.Text>
  return <div className={styles.planSummary}>
    <Typography.Text strong><ClockCircleOutlined /> 每日 {row.send_time}</Typography.Text>
    <Typography.Text type="secondary">填报{row.previous_day ? '发送前一天' : '发送当天'}的数据</Typography.Text>
    {!hasRouting(row) && <Typography.Text type="warning">设置收件人后才会定时发送</Typography.Text>}
  </div>
}

export function EnergyEntryCardSettings({ botEnabled, canConfigure, onDirtyChange }: {
  botEnabled: boolean
  canConfigure: boolean
  onDirtyChange: (dirty: boolean) => void
}) {
  const { message, modal } = App.useApp()
  const { token } = theme.useToken()
  const { sm, md } = Grid.useBreakpoint()
  const client = useQueryClient()
  const query = useQuery({
    queryKey: key, queryFn: () => ledgerRequest<EntryCardSettings>('/entry-card-settings'),
    refetchOnMount: 'always',
  })
  const [preview, setPreview] = useState<TemplatePreview>()
  const [calendar, setCalendar] = useState(true)
  const [saveError, setSaveError] = useState('')
  const [saving, setSaving] = useState(false)
  const [editorKey, setEditorKey] = useState(0)
  const [editing, setEditing] = useState<{ row: EntryCardSchedule; base: EntryCardSettings; once: boolean; dates?: string[]; source?: string; template?: TemplateDraft; open: boolean }>()
  const [send, setSend] = useState<EntryCardSend>()
  const [sendError, setSendError] = useState('')
  const [sending, setSending] = useState(false)
  const heading = <Typography.Title id="energy-entry-card-heading" level={4}>飞书填报计划</Typography.Title>
  if (!query.data) return <section className={styles.section} aria-labelledby="energy-entry-card-heading">
    {heading}
    {query.isPending ? <Skeleton active paragraph={{ rows: 2 }} /> : <PlatformNotice
      type="error"
      title={getUserErrorMessage(query.error?.message)}
      showRulesLink={false}
      action={<Button size="small" loading={query.isFetching} onClick={() => void query.refetch()}>重试加载填报设置</Button>}
    />}
  </section>

  const saved = query.data
  const schedules = rowsFor(saved)
  const fieldOptions = saved.field_options ?? {}
  const people = saved.people.map(person => ({
    value: person.id,
    label: person.department ? `${person.name} · ${person.department}` : person.name,
  }))

  function canSendAssignments(row: EntryCardSchedule, options = fieldOptions) {
    const fields = new Set(options[row.dataset]?.map(field => field.point_id))
    return Boolean(row.assignments?.length && row.assignments.every(item =>
      people.some(person => person.value === item.recipient_id) && item.point_ids.every(point => fields.has(point))))
  }

  const sendPerson = people.find(person => person.value === send?.recipient_id)
  const canSend = Boolean(botEnabled && send && send.reading_date <= shanghaiDate.format(new Date()) &&
    (send.assignments?.length
      ? send.assignments.every(item => people.some(person => person.value === item.recipient_id))
      : sendPerson))

  function openEditor(row: EntryCardSchedule, once: boolean, dates?: string[], source?: string, template?: TemplateDraft) {
    setSaveError('')
    setEditorKey(value => value + 1)
    setEditing({ row, base: saved, once, dates, source, template, open: true })
  }

  function closeEditor() {
    setEditing(current => current && !current.template ? { ...current, open: false } : undefined)
    onDirtyChange(false)
  }

  async function save(schedule: EntryCardSchedule) {
    if (!canConfigure || !editing || saving) return
    const { base, row, dates } = editing
    if (!dates && !hasChanged(schedule, row)) {
      closeEditor()
      return
    }
    await persist(dates ? {
      version: base.version, send_dates: dates, schedules: [schedule],
    } : {
      version: base.version,
      schedules: rowsFor(base).map(item => item.dataset === schedule.dataset ? schedule : item),
    })
  }

  function confirmClear() {
    if (!canConfigure || !editing || editing.template || saving) return
    const { dates, row: { dataset } } = editing
    modal.confirm({
      centered: true,
      title: `清空${dataset}${dates ? '填报计划' : '日常计划'}？`,
      content: dates
        ? `${formatSendDates(dates)} 不发送填报卡片，也不套用日常计划。其他日期不变。`
        : '将移除日常计划的所有收件人和发送时间，已单独安排的日期不变。',
      okButtonProps: { danger: true },
      okText: '确认清空', cancelText: '继续编辑',
      onOk: () => save({ dataset, recipient_id: null, assignments: [], send_time: null, previous_day: false }),
    })
  }

  async function persist(draft: EntryCardSettingsWrite) {
    setSaving(true)
    setSaveError('')
    try {
      const result = unwrapServerActionResult(await saveEnergyEntryCardSettings(draft))
      await client.cancelQueries({ queryKey: key })
      client.setQueryData(key, result)
      if (draft.send_dates?.length || draft.template?.action === 'delete') setPreview(undefined)
      closeEditor()
      if (draft.template) message.success(draft.template.action === 'save' ? '排班模板已保存' : '排班模板已删除')
      else message.success('填报计划已保存')
    } catch (cause) {
      const error = getActionErrorMessage(cause, '保存填报计划')
      if (draft.apply_template || draft.restore_default || draft.template?.action === 'delete') message.error(error)
      else setSaveError(error)
    } finally {
      setSaving(false)
    }
  }

  async function sendNow() {
    if (!canConfigure || !canSend || !send || sending) return
    setSending(true)
    setSendError('')
    try {
      const result = unwrapServerActionResult(await sendEnergyEntryCard(send))
      closeEditor()
      setSend(undefined)
      await client.invalidateQueries({ queryKey: ['energy-ledger', 'notifications'] })
      message.success(result.queued_count > 1
        ? `已为 ${result.queued_count} 位收件人加入发送队列`
        : '填报卡片已加入发送队列')
    } catch (cause) {
      setSendError(getActionErrorMessage(cause, '发送填报卡片'))
    } finally {
      setSending(false)
    }
  }

  return <section className={styles.section} aria-labelledby="energy-entry-card-heading">
    <div className={styles.planHeader}>
      <div className={styles.actions}>
        {heading}
        <Segmented aria-label="填报计划视图" options={['按日排班', '日常计划']} value={calendar ? '按日排班' : '日常计划'}
          onChange={value => { setCalendar(value === '按日排班'); setPreview(undefined) }} />
      </div>
      {canConfigure && !botEnabled && <Typography.Text type="secondary">启用飞书机器人后可发送</Typography.Text>}
    </div>
    {calendar ? <EnergyEntryCalendar preview={preview} onPreview={setPreview} rows={schedules} settings={saved} canConfigure={canConfigure} saving={saving}
      onEdit={(row, dates, source) => openEditor(row, false, dates, source)}
      onTemplate={(row, template) => openEditor(row, false, undefined, undefined, template)}
      onDelete={persist} onApplyTemplate={persist}
      onRestore={(row, dates) => persist({ version: saved.version, schedules: [{ dataset: row.dataset, previous_day: false }], send_dates: dates, restore_default: true })}
    /> : <Table<EntryCardSchedule>
      rowKey="dataset"
      className={styles.planTable}
      size="middle"
      pagination={false}
      tableLayout="fixed"
      dataSource={schedules}
      columns={[
        { title: sm ? '原始数据表' : '数据表', width: sm ? '20%' : 78, render: (_, row) =>
          <Typography.Text strong>{row.dataset}</Typography.Text> },
        { title: sm ? '收件人及填报范围' : '收件与定时', render: (_, row) => {
          const assignments = row.assignments ?? []
          const fields = fieldOptions[row.dataset] ?? []
          const assigned = new Set(assignments.flatMap(item => item.point_ids))
          const assignedCount = fields.filter(field => assigned.has(field.point_id)).length
          const person = people.find(item => item.value === row.recipient_id)
          return <div className={styles.planSummary}>
            {assignments.length ? <>
              <Typography.Text>{assignments.map(item => saved.people.find(person => person.id === item.recipient_id)?.name ?? '已失效').join('、')}</Typography.Text>
              <Typography.Text type="secondary">{assignments.length} 位收件人 · {assignedCount}/{fields.length} 个字段</Typography.Text>
              {!canSendAssignments(row) && <Typography.Text type="danger">有收件人或字段已不可用</Typography.Text>}
            </> : person ? <>
              <Typography.Text>{person.label}</Typography.Text>
              <Typography.Text type="secondary">整表分配</Typography.Text>
            </> : <Typography.Text type={row.recipient_id ? 'danger' : 'secondary'}>{row.recipient_id ? '收件人已不可用' : '待分配'}</Typography.Text>}
            {!sm && renderTiming(row)}
          </div>
        } },
        ...(sm ? [{ title: '定时发送（北京时间）', width: '24%', render: (_: unknown, row: EntryCardSchedule) => renderTiming(row) }] : []),
        ...(canConfigure ? [{ title: '操作', width: md ? 252 : sm ? 146 : 86, render: (_: unknown, row: EntryCardSchedule) => {
          const configured = hasRouting(row)
          return <div className={styles.rowTools}>
            <Button type="link" size="small" disabled={saving}
              icon={sm && (configured ? <EditOutlined /> : <PlusOutlined />)}
              aria-label={`配置${row.dataset}填报计划`} onClick={() => openEditor(row, false)}>
              {configured ? '编辑计划' : sm ? '设置收件人' : '设置'}
            </Button>
            {botEnabled && <Button size="small" type="text" disabled={saving}
              aria-label={`指定日期单次发送${row.dataset}填报卡片`} onClick={() => openEditor(row, true)}>
              <span>指定日期{!sm && <br />}单次发送</span>
            </Button>}
          </div>
        } }] : []),
      ]}
    />}
    {canConfigure && editing?.template && <EnergyMonthlyTemplateEditor
      key={editorKey} template={editing.template}
      schedule={editing.row}
      fields={editing.base.field_options?.[editing.row.dataset] ?? []}
      people={people}
      saving={saving}
      saveError={saveError}
      onDirtyChange={onDirtyChange}
      onClose={closeEditor}
      onSave={(name, month, schedules) => {
        if (!editing.template) return
        const draft: EntryCardSettingsWrite = {
          version: editing.base.version, schedules,
          template: { action: 'save', name, field_month: month },
        }
        if (editing.base.templates?.some(item => item.name === name && item.schedule.dataset === editing.row.dataset)) {
          modal.confirm({
            centered: true,
            title: `覆盖${editing.row.dataset}模板「${name}」？`,
            content: `将替换为 ${month.slice(0, 7)} 的 ${schedules.length} 天排班，已排日期保持不变。`,
            okText: '确认覆盖', cancelText: '继续编辑', onOk: () => persist(draft),
          })
        } else {
          modal.confirm({
            centered: true,
            title: `保存${editing.row.dataset}模板「${name}」？`,
            content: `保存 ${month.slice(0, 7)} 的 ${schedules.length} 天排班，日常计划和已排日期保持不变。`,
            okText: '确认保存', cancelText: '继续编辑', onOk: () => persist(draft),
          })
        }
      }}
    />}
    {canConfigure && editing && !editing.template && <EnergyEntryCardAssignments
      botEnabled={botEnabled}
      key={editorKey}
      open={editing.open}
      initialOnce={editing.once}
      sendDates={editing.dates}
      source={editing.source}
      onClosed={() => setEditing(current => current?.open ? current : undefined)}
      schedule={editing.row}
      fields={editing.base.field_options?.[editing.row.dataset] ?? []}
      people={people}
      saving={saving}
      saveError={saveError}
      onDirtyChange={onDirtyChange}
      onClose={closeEditor}
      onClear={confirmClear}
      onPreview={payload => {
        setSendError('')
        setSend({ ...payload, request_id: crypto.randomUUID() })
      }}
      onApply={schedule => {
        if (editing.dates) {
          const replaced = editing.dates.filter(date => editing.base.dated_schedules?.some(item =>
            item.dataset === schedule.dataset && item.send_date === date))
          const recipients = schedule.assignments?.map(item =>
            `${people.find(person => person.value === item.recipient_id)?.label}（${item.point_ids.length} 项）`)
          modal.confirm({
            centered: true,
            title: `确认设置${schedule.dataset}的 ${editing.dates.length} 天排班？`,
            content: <div className={styles.planSummary}>
              {editing.source && <span>{editing.source}</span>}
              <span>{formatSendDates(editing.dates)} 的安排将被替换，其他日期不变。</span>
              {replaced.length > 0 && <Typography.Text type="warning">
                将覆盖单独安排 · {formatSendDates(replaced)}
              </Typography.Text>}
              <span>{schedule.send_time} 发送 · 填报{schedule.previous_day ? '前一天' : '当天'}数据</span>
              <span>{recipients?.join('、') || people.find(person => person.value === schedule.recipient_id)?.label}</span>
            </div>,
            okText: '确认保存', cancelText: '继续编辑', onOk: () => save(schedule),
          })
          return
        }
        if (hasChanged(schedule, editing.row) && (hasRouting(editing.row) || editing.row.send_time)) {
          const ids = schedule.assignments?.length ? schedule.assignments.map(item => item.recipient_id) : [schedule.recipient_id]
          modal.confirm({
            centered: true,
            title: `替换${schedule.dataset}填报计划？`,
            content: <div className={styles.planSummary}>
              <span>{hasRouting(schedule)
                ? `保存后改由 ${ids.map(id => people.find(person => person.value === id)?.label).join('、')} 填报。`
                : '保存后移除收件人，停止发送。'}</span>
              {renderTiming(schedule)}
            </div>,
            okText: '确认保存',
            cancelText: '继续编辑',
            onOk: () => save(schedule),
          })
          return
        }
        void save(schedule)
      }}
    />}
    <Modal
      title="发送填报卡片"
      zIndex={token.zIndexPopupBase + 200}
      open={canConfigure && Boolean(send)}
      centered
      okText="确认发送"
      cancelText="取消"
      okButtonProps={{ disabled: !canSend }}
      confirmLoading={sending}
      onOk={() => void sendNow()}
      onCancel={() => { if (!sending) setSend(undefined) }}
    >
      {send && <div className={styles.planForm}>
        <Typography.Text strong>{send.reading_date} · {send.dataset} · 仅发送一次</Typography.Text>
        {sendPerson && <Typography.Text>收件人 {sendPerson.label} · 整表待填字段</Typography.Text>}
        {Boolean(send.assignments?.length) && <ul className={styles.sendRecipients} aria-label="收件人及待填字段范围">
          {send.assignments?.map(item => <li key={item.recipient_id}>
            {people.find(person => person.value === item.recipient_id)?.label ?? '收件人已不可用'} · {item.point_ids.length} 个分配字段
          </li>)}
        </ul>}
        {!canSend && <Typography.Text type="danger">请返回核对机器人状态、收件人和填报日期</Typography.Text>}
        {sendError && <Typography.Text type="danger" aria-live="polite">{sendError}</Typography.Text>}
      </div>}
    </Modal>
  </section>
}
