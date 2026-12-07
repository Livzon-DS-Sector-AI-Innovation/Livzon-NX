import { useRef, useState } from 'react'
import { Button, Drawer, Radio, Select, TimePicker, Typography } from 'antd'
import dayjs from 'dayjs'
import type { EntryCardSchedule, EntryCardSettings } from '@/lib/api/energy-ledger'
import { workbookColumnLetter } from './workbook-view'
import styles from './EnergySettingsClient.module.css'

type Option = { value: string; label: string }
type AssignmentDraft = { key: number; recipient: string | undefined; fields: string[] }

export function EnergyEntryCardAssignments({ schedule, fields, people, onApply, onClose }: {
  schedule: EntryCardSchedule
  fields: NonNullable<EntryCardSettings['field_options']>[string]
  people: Option[]
  onApply: (schedule: EntryCardSchedule) => void
  onClose: () => void
}) {
  const [mode, setMode] = useState(schedule.assignments?.length ? 'fields' : 'whole')
  const [recipient, setRecipient] = useState(schedule.recipient_id ?? undefined)
  const [time, setTime] = useState(schedule.send_time ?? null)
  const [previousDay, setPreviousDay] = useState(Boolean(schedule.previous_day))
  const [groups, setGroups] = useState<AssignmentDraft[]>(() => schedule.assignments?.length
    ? schedule.assignments.map((item, key) => ({ key, recipient: item.recipient_id, fields: item.point_ids }))
    : [{ key: 0, recipient: schedule.recipient_id ?? undefined, fields: [] }])
  const nextKey = useRef(groups.length)
  const [showErrors, setShowErrors] = useState(false)
  const fieldOptions = fields.map(field => ({
    value: field.point_id, label: field.name, column: field.column,
  }))
  const fieldIds = new Set(fieldOptions.map(field => field.value))
  const assigned = new Set(groups.flatMap(group => group.fields).filter(value => fieldIds.has(value)))
  const wholeRecipientError = showErrors && Boolean(recipient && !people.some(option => option.value === recipient))
  const recipientValid = (group: AssignmentDraft) => people.some(option => option.value === group.recipient)
  const fieldsValid = (group: AssignmentDraft) => group.fields.length > 0 && group.fields.every(value => fieldIds.has(value))

  function update(key: number, changes: Partial<AssignmentDraft>) {
    setGroups(current => current.map(group => group.key === key ? { ...group, ...changes } : group))
  }

  function apply() {
    const timing = { dataset: schedule.dataset, send_time: time, previous_day: previousDay }
    if (mode === 'whole') {
      if (recipient && !people.some(option => option.value === recipient)) {
        setShowErrors(true)
        return
      }
      onApply({ ...timing, recipient_id: recipient ?? null, ...(schedule.assignments?.length ? { assignments: [] } : {}) })
      return
    }
    const assignments = groups.flatMap(group => group.recipient && recipientValid(group) && fieldsValid(group)
      ? [{ recipient_id: group.recipient, point_ids: group.fields }]
      : [])
    if (!assignments.length || assignments.length !== groups.length) {
      setShowErrors(true)
      return
    }
    onApply({ ...timing, assignments, recipient_id: null })
  }

  return <Drawer
    open
    title={`配置${schedule.dataset}填报计划`}
    size="min(100%, 520px)"
    onClose={onClose}
    footer={<div className={styles.drawerActions}>
      <Button onClick={onClose}>取消</Button>
      <Button type="primary" disabled={mode === 'fields' && !groups.length} onClick={apply}>应用配置</Button>
    </div>}
  >
    <div className={styles.planForm}>
      <fieldset className={styles.planFields}>
        <legend>收件方式</legend>
        <Radio.Group aria-label="收件方式" value={mode} onChange={event => {
          setMode(event.target.value === 'fields' ? 'fields' : 'whole')
          setShowErrors(false)
        }} options={[
          { label: '整表分配', value: 'whole' },
          { label: fields.length ? '按字段分配' : '按字段分配（暂无可填字段）', value: 'fields', disabled: !fields.length },
        ]} />
      </fieldset>
      {mode === 'whole' ? <div className={styles.planField}>
        <label htmlFor="energy-plan-recipient">整表收件人</label>
        <Select<string>
          id="energy-plan-recipient"
          aria-describedby={wholeRecipientError ? 'energy-plan-recipient-error' : undefined}
          status={wholeRecipientError ? 'error' : undefined}
          value={recipient}
          placeholder="选择飞书收件人"
          notFoundContent="无已绑定飞书用户 ID 的人员"
          allowClear
          showSearch={{ optionFilterProp: 'label' }}
          options={people}
          labelRender={({ label }) => label ?? '收件人已不可用'}
          onChange={setRecipient}
        />
        {wholeRecipientError && <Typography.Text id="energy-plan-recipient-error" type="danger" aria-live="polite">请选择可用的飞书收件人</Typography.Text>}
      </div> : <div className={styles.assignmentList}>
        <Typography.Text type="secondary">已分配 {assigned.size}/{fields.length} 个字段</Typography.Text>
        {groups.map((group, index) => {
          const others = groups.filter(item => item.key !== group.key)
          const usedFields = new Set(others.flatMap(item => item.fields))
          const usedPeople = new Set(others.map(item => item.recipient))
          const recipientId = `energy-assignment-recipient-${group.key}`
          const fieldsId = `energy-assignment-fields-${group.key}`
          const recipientError = showErrors && !recipientValid(group)
          const fieldsError = showErrors && !fieldsValid(group)
          return <div key={group.key} className={styles.assignmentGroup}>
            <div className={styles.assignmentHeader}>
              <Typography.Text strong>收件人 {index + 1}</Typography.Text>
              <Button size="small" type="text" aria-label={`移除收件人 ${index + 1}`} onClick={() => {
                setGroups(current => current.filter(item => item.key !== group.key))
              }}>移除</Button>
            </div>
            <label htmlFor={recipientId}>飞书收件人</label>
            <Select<string>
              id={recipientId}
              aria-label={`第 ${index + 1} 组飞书收件人`}
              aria-describedby={recipientError ? `${recipientId}-error` : undefined}
              status={recipientError ? 'error' : undefined}
              value={group.recipient}
              className={styles.scheduleControl}
              placeholder="选择飞书收件人"
              showSearch={{ optionFilterProp: 'label' }}
              options={people.map(option => ({ ...option, disabled: usedPeople.has(option.value) }))}
              labelRender={({ label }) => label ?? '收件人已不可用'}
              onChange={recipient => update(group.key, { recipient })}
            />
            {recipientError && <Typography.Text id={`${recipientId}-error`} type="danger" aria-live="polite">请选择可用的飞书收件人</Typography.Text>}
            <label htmlFor={fieldsId}>负责字段</label>
            <Select<string[]>
              id={fieldsId}
              aria-label={`第 ${index + 1} 组负责字段`}
              aria-describedby={fieldsError ? `${fieldsId}-error` : undefined}
              status={fieldsError ? 'error' : undefined}
              mode="multiple"
              value={group.fields}
              className={styles.scheduleControl}
              placeholder="选择一个或多个字段"
              showSearch={{ optionFilterProp: 'label' }}
              options={fieldOptions.map(option => ({ ...option, disabled: usedFields.has(option.value) }))}
              optionRender={({ data }) => <span className={styles.assignmentHeader}>
                {data.label}
                {data.column && fieldOptions.some(field => field.value !== data.value && field.label === data.label) &&
                  <Typography.Text type="secondary">{workbookColumnLetter(data.column)} 列</Typography.Text>}
              </span>}
              labelRender={({ label }) => label ?? '字段已不可用'}
              onChange={fields => update(group.key, { fields })}
            />
            {fieldsError && <Typography.Text id={`${fieldsId}-error`} type="danger" aria-live="polite">请选择负责字段，并移除已不可用的字段</Typography.Text>}
          </div>
        })}
        <Button className={styles.addAssignment} disabled={groups.length >= Math.min(people.length, fields.length)} onClick={() => {
          const key = nextKey.current++
          setGroups(current => [...current, { key, recipient: undefined, fields: [] }])
        }}>添加收件人</Button>
      </div>}
      <fieldset className={styles.planTiming}>
        <legend>定时发送（北京时间）</legend>
        <div className={styles.planField}>
          <label htmlFor="energy-plan-time">每日发送时间</label>
          <TimePicker id="energy-plan-time" format="HH:mm" placeholder="不定时发送"
            value={time ? dayjs(`2000-01-01T${time}:00`) : null}
            onChange={value => setTime(value?.format('HH:mm') ?? null)} />
        </div>
        <div className={styles.planField}>
          <label htmlFor="energy-plan-date">定时填报日期</label>
          <Select id="energy-plan-date" disabled={!time} value={previousDay ? 'yesterday' : 'today'}
            options={[{ label: '发送当天', value: 'today' }, { label: '发送前一天', value: 'yesterday' }]}
            onChange={value => setPreviousDay(value === 'yesterday')} />
        </div>
      </fieldset>
    </div>
  </Drawer>
}
