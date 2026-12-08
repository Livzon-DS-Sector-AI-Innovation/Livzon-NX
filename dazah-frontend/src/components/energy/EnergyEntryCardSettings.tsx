'use client'

import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Grid, Modal, Radio, Select, Skeleton, Table, Typography } from 'antd'
import { saveEnergyEntryCardSettings, sendEnergyEntryCard } from '@/actions/energy-ledger'
import PlatformNotice from '@/components/shared/PlatformNotice'
import {
  ledgerRequest, reportQuery, type EntryCardSchedule, type EntryCardSend, type EntryCardSettings, type EntryCardSettingsWrite, type WorkbookDataset,
} from '@/lib/api/energy-ledger'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { getUserErrorMessage } from '@/lib/user-error'
import { EnergyDatePicker } from './EnergyDatePicker'
import { EnergyEntryCardAssignments } from './EnergyEntryCardAssignments'
import styles from './EnergySettingsClient.module.css'

const datasets = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'] as const satisfies readonly EntryCardSchedule['dataset'][]
const key = ['energy-ledger', 'entry-card-settings']
const shanghaiDate = new Intl.DateTimeFormat('sv-SE', { dateStyle: 'short', timeZone: 'Asia/Shanghai' })

type SendDraft = { mode: 'plan' | 'report'; readingDate: string; dataset?: string; recipientId?: string }

function rowsFor(settings: EntryCardSettingsWrite): EntryCardSchedule[] {
  return datasets.map(dataset => settings.schedules.find(item => item.dataset === dataset) ?? { dataset, previous_day: false })
}

function renderTiming(row: EntryCardSchedule) {
  if (!row.send_time) return <Typography.Text type="secondary">不定时发送</Typography.Text>
  return <div className={styles.planSummary}>
    <Typography.Text>每日 {row.send_time}</Typography.Text>
    <Typography.Text type="secondary">{row.previous_day ? '发送前一天' : '发送当天'}</Typography.Text>
    {!row.recipient_id && !row.assignments?.length && <Typography.Text type="secondary">设置收件人后才会定时发送</Typography.Text>}
  </div>
}

export function EnergyEntryCardSettings({ botEnabled, canConfigure, onDirtyChange }: {
  botEnabled: boolean
  canConfigure: boolean
  onDirtyChange: (dirty: boolean) => void
}) {
  const { message, modal } = App.useApp()
  const { sm } = Grid.useBreakpoint()
  const client = useQueryClient()
  const query = useQuery({
    queryKey: key, queryFn: () => ledgerRequest<EntryCardSettings>('/entry-card-settings'),
    refetchOnMount: 'always',
  })
  const [draft, setDraft] = useState<EntryCardSettingsWrite>()
  const [saveError, setSaveError] = useState('')
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState<EntryCardSchedule['dataset']>()
  const [send, setSend] = useState<SendDraft>()
  const [sendError, setSendError] = useState('')
  const [sending, setSending] = useState(false)
  const reportPeriod = reportQuery({ year: Number(send?.readingDate.slice(0, 4)), month: Number(send?.readingDate.slice(5, 7)) })
  const reports = useQuery({ queryKey: ['energy-ledger', 'datasets', reportPeriod], enabled: Boolean(send?.mode === 'report' && send.readingDate),
    queryFn: () => ledgerRequest<WorkbookDataset[]>(`/reporting/datasets?${reportPeriod}`),
  })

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
  const selected = draft ?? saved
  const savedRows = rowsFor(saved)
  const schedules = draft?.schedules ?? savedRows
  const fieldOptions = saved.field_options ?? {}
  const editingRow = schedules.find(row => row.dataset === editing)
  const people = saved.people.map(person => ({
    value: person.id,
    label: person.department ? `${person.name} · ${person.department}` : person.name,
  }))

  function canSendAssignments(row: EntryCardSchedule) {
    const fields = new Set(fieldOptions[row.dataset]?.map(field => field.point_id))
    return Boolean(row.assignments?.length && row.assignments.every(item =>
      people.some(person => person.value === item.recipient_id) && item.point_ids.every(point => fields.has(point))))
  }

  const planOptions = schedules.map(row => ({
    value: row.dataset,
    label: row.dataset,
    disabled: !people.some(person => person.value === row.recipient_id) && !canSendAssignments(row),
  }))
  const reportOptions = reports.data?.filter(report => report.feishu_configured).map(report => ({ value: report.name, label: report.name }))
  const sendPlan = send?.mode === 'plan' ? schedules.find(row => row.dataset === send.dataset) : undefined
  const sendAssignments = sendPlan && canSendAssignments(sendPlan) ? sendPlan.assignments : undefined
  const sendPerson = people.find(person => person.value === (send?.mode === 'report' ? send.recipientId : sendPlan?.recipient_id))
  const sendDataset = send?.mode === 'plan' ? sendPlan?.dataset : reportOptions?.find(option => option.value === send?.dataset)?.value
  const canSend = Boolean(botEnabled && send?.readingDate && sendDataset && (sendPerson || sendAssignments?.length))

  function editSend(changes: Partial<SendDraft>) {
    setSend(current => current ? { ...current, ...changes } : current)
    setSendError('')
  }

  function update(schedule: EntryCardSchedule) {
    setSaveError('')
    const updated = schedules.map(row => row.dataset === schedule.dataset ? schedule : row)
    const changed = updated.some((row, index) => {
      const original = savedRows[index]
      return (row.recipient_id ?? null) !== (original.recipient_id ?? null) ||
        (row.send_time ?? null) !== (original.send_time ?? null) ||
        Boolean(row.previous_day) !== Boolean(original.previous_day) ||
        JSON.stringify(row.assignments ?? []) !== JSON.stringify(original.assignments ?? [])
    })
    setDraft(changed ? { schedules: updated, version: selected.version } : undefined)
    onDirtyChange(changed)
  }

  async function save() {
    if (!canConfigure || !draft || saving) return
    setSaving(true)
    setSaveError('')
    try {
      const result = unwrapServerActionResult(await saveEnergyEntryCardSettings(draft))
      await client.cancelQueries({ queryKey: key })
      client.setQueryData(key, result)
      setDraft(undefined)
      onDirtyChange(false)
      message.success('填报计划已保存')
    } catch (cause) {
      setSaveError(getActionErrorMessage(cause, '保存填报计划'))
    } finally {
      setSaving(false)
    }
  }

  async function sendNow() {
    if (!canConfigure || !canSend || !send || !sendDataset || sending) return
    setSending(true)
    setSendError('')
    try {
      const payload: EntryCardSend = {
        dataset: sendDataset,
        reading_date: send.readingDate,
        ...(sendAssignments?.length ? { assignments: sendAssignments } : { recipient_id: sendPerson?.value }),
      }
      const result = unwrapServerActionResult(await sendEnergyEntryCard(payload))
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
      {heading}
      {canConfigure && <Button disabled={!botEnabled || saving} onClick={() => {
        setSendError('')
        setSend({ mode: 'plan', readingDate: shanghaiDate.format(new Date()) })
      }}>发送填报卡片</Button>}
    </div>
    <Table<EntryCardSchedule>
      rowKey="dataset"
      size="small"
      pagination={false}
      tableLayout="fixed"
      dataSource={schedules}
      columns={[
        { title: '原始数据表', dataIndex: 'dataset', width: 104 },
        { title: sm ? '收件安排' : '收件与定时', render: (_, row) => {
          const assignments = row.assignments ?? []
          const fields = fieldOptions[row.dataset] ?? []
          const assignedCount = assignments.reduce((count, item) => count + item.point_ids.length, 0)
          const person = people.find(item => item.value === row.recipient_id)
          return <div className={styles.planSummary}>
            {assignments.length ? <>
              <Typography.Text>按字段分配</Typography.Text>
              <Typography.Text type="secondary">{assignments.length} 位收件人 · {assignedCount}/{fields.length} 个字段</Typography.Text>
              {!canSendAssignments(row) && <Typography.Text type="danger">有收件人或字段已不可用</Typography.Text>}
            </> : person ? <>
              <Typography.Text>整表分配</Typography.Text>
              <Typography.Text type="secondary">{person.label}</Typography.Text>
            </> : <Typography.Text type={row.recipient_id ? 'danger' : 'secondary'}>{row.recipient_id ? '收件人已不可用' : '未设置收件人'}</Typography.Text>}
            {!sm && renderTiming(row)}
          </div>
        } },
        ...(sm ? [{ title: '定时发送（北京时间）', width: 148, render: (_: unknown, row: EntryCardSchedule) => renderTiming(row) }] : []),
        ...(canConfigure ? [{ title: '操作', width: 72, render: (_: unknown, row: EntryCardSchedule) => <Button size="small" disabled={saving}
          aria-label={`配置${row.dataset}填报计划`} onClick={() => setEditing(row.dataset)}>配置</Button> }] : []),
      ]}
    />
    {canConfigure && <div className={`${styles.actions} ${styles.planActions}`}>
      {saveError && <Typography.Text type="danger" aria-live="polite">{saveError}</Typography.Text>}
      <div className={styles.buttons}>
        <Button type="primary" disabled={!draft || saving} loading={saving} onClick={() => modal.confirm({
          title: '保存能源填报计划？',
          content: '后续飞书卡片将按更新后的收件人和发送时间投递。',
          okText: '确认保存',
          cancelText: '取消',
          onOk: save,
        })}>保存填报计划</Button>
      </div>
    </div>}
    {canConfigure && editingRow && <EnergyEntryCardAssignments
      schedule={editingRow}
      fields={fieldOptions[editingRow.dataset] ?? []}
      people={people}
      onClose={() => setEditing(undefined)}
      onApply={schedule => {
        update(schedule)
        setEditing(undefined)
      }}
    />}
    <Modal
      title="发送填报卡片"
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
        <fieldset className={styles.planFields}>
          <legend>发送方式</legend>
          <Radio.Group aria-label="发送方式" value={send.mode} disabled={sending}
            options={[{ label: '按填报计划', value: 'plan' }, { label: '指定报表和收件人', value: 'report' }]}
            onChange={event => editSend({ mode: event.target.value === 'report' ? 'report' : 'plan', dataset: undefined, recipientId: undefined })} />
        </fieldset>
        <div className={styles.planField}>
          <label htmlFor="energy-entry-card-date">填报日期</label>
          <EnergyDatePicker id="energy-entry-card-date" label="填报日期" value={send.readingDate} disabled={sending}
            onChange={date => editSend({ readingDate: date, dataset: send.mode === 'report' && send.readingDate.slice(0, 7) !== date.slice(0, 7) ? undefined : send.dataset })} />
        </div>
        <div className={styles.planField}>
          <label htmlFor="energy-entry-card-report">填报报表</label>
          <Select<string> id="energy-entry-card-report"
            placeholder={send.mode === 'plan' ? '选择已配置收件人的数据表' : '选择已配置飞书字段的报表'}
            value={send.dataset} disabled={sending || !send.readingDate} loading={send.mode === 'report' && reports.isFetching}
            notFoundContent={reports.isError ? '报表加载失败' : '当月暂无已配置飞书字段的报表'}
            options={send.mode === 'plan' ? planOptions : reportOptions}
            onChange={dataset => editSend({ dataset })} />
          {send.mode === 'report' && reports.isError && <Button size="small" onClick={() => void reports.refetch()}>重试加载报表</Button>}
        </div>
        {send.mode === 'report' && <div className={styles.planField}>
          <label htmlFor="energy-entry-card-recipient">收件人</label>
          <Select<string> id="energy-entry-card-recipient" placeholder="选择飞书收件人"
            notFoundContent="无已绑定飞书用户 ID 的人员" value={send.recipientId} disabled={sending || !send.dataset}
            options={people} showSearch={{ optionFilterProp: 'label' }} onChange={recipientId => editSend({ recipientId })} />
        </div>}
        {send.mode === 'plan' && sendPerson && <Typography.Text>收件人 {sendPerson.label} · 整表待填字段</Typography.Text>}
        {Boolean(sendAssignments?.length) && <ul className={styles.sendRecipients} aria-label="收件人及待填字段范围">
          {sendAssignments?.map(item => <li key={item.recipient_id}>
            {people.find(person => person.value === item.recipient_id)?.label} · {item.point_ids.length} 个分配字段
          </li>)}
        </ul>}
        {sendError && <Typography.Text type="danger" aria-live="polite">{sendError}</Typography.Text>}
      </div>}
    </Modal>
  </section>
}
