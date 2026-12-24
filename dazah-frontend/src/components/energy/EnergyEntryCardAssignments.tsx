import { useEffect, useRef, useState } from 'react'
import { Button, DatePicker, Drawer, Input, Radio, Select, TimePicker, Typography } from 'antd'
import dayjs from 'dayjs'
import PlatformNotice from '@/components/shared/PlatformNotice'
import type { EntryCardSchedule, EntryCardSend, EntryCardSettings } from '@/lib/api/energy-ledger'
import { formatSendDates, type TemplateDraft } from './EnergyEntryCalendar'
import { workbookColumnLetter } from './workbook-view'
import { shanghaiDate, useEntryCardFields } from './useEntryCardFields'
import styles from './EnergySettingsClient.module.css'

type Option = { value: string; label: string }
type AssignmentDraft = { key: number; recipient: string | undefined; fields: string[] }

export function EnergyEntryCardAssignments({
  schedule, fields: planFields, people, botEnabled, saving, saveError, onDirtyChange,
  open, sendDates, template, source, initialOnce, onApply, onClear, onPreview, onClose, onClosed,
}: {
  sendDates?: string[]
  template?: TemplateDraft
  source?: string
  open: boolean
  initialOnce: boolean
  onClosed: () => void
  onPreview: (payload: EntryCardSend) => void
  schedule: EntryCardSchedule
  fields: NonNullable<EntryCardSettings['field_options']>[string]
  people: Option[]
  botEnabled: boolean
  saving: boolean
  saveError: string
  onDirtyChange: (dirty: boolean) => void
  onApply: (schedule: EntryCardSchedule, name?: string) => void
  onClear: () => void
  onClose: () => void
}) {
  const [name, setName] = useState(template?.name ?? '')
  const fixedTiming = Boolean(template || sendDates)
  const [mode, setMode] = useState(schedule.assignments?.length ? 'fields' : 'whole')
  const [recipient, setRecipient] = useState(schedule.recipient_id ?? undefined)
  const [time, setTime] = useState(schedule.send_time ?? null)
  const [scheduled, setScheduled] = useState(Boolean(fixedTiming || schedule.send_time))
  const [previousDay, setPreviousDay] = useState(Boolean(schedule.previous_day))
  const today = dayjs(shanghaiDate.format(new Date()))
  const [once, setOnce] = useState(initialOnce)
  const [readingDate, setReadingDate] = useState(today)
  const planDate = (sendDates ? dayjs(sendDates[0]) : today).subtract(Number(scheduled && previousDay), 'day')
  const savedDate = today.subtract(Number(Boolean(schedule.previous_day)), 'day')
  const reload = fixedTiming || once || !planDate.isSame(savedDate, 'month')
  const catalog = useEntryCardFields(template?.month ?? (reload ? (once ? readingDate : planDate).format('YYYY-MM-DD') : undefined))
  const lastDate = sendDates && dayjs(sendDates[sendDates.length - 1]).subtract(Number(previousDay), 'day')
  const spansMonths = lastDate && !lastDate.isSame(planDate, 'month')
  const otherMonth = useEntryCardFields(spansMonths ? lastDate.format('YYYY-MM-DD') : undefined)
  const otherIds = new Set(otherMonth.data?.[schedule.dataset]?.map(field => field.point_id))
  const options = reload ? catalog.data?.[schedule.dataset] ?? [] : planFields
  const fields = spansMonths ? options.filter(field => otherIds.has(field.point_id)) : options
  const loading = catalog.isFetching || (spansMonths && otherMonth.isFetching)
  const failed = catalog.isError || (spansMonths && otherMonth.isError)
  const date = readingDate.format('YYYY-MM-DD')
  const [groups, setGroups] = useState<AssignmentDraft[]>(() => schedule.assignments?.length
    ? schedule.assignments.map((item, key) => ({ key, recipient: item.recipient_id, fields: item.point_ids }))
    : [{ key: 0, recipient: schedule.recipient_id ?? undefined, fields: [] }])
  const [undo, setUndo] = useState<{ groups: AssignmentDraft[]; key: number; label: string }>()
  const [targetKey, setTargetKey] = useState(0)
  const target = groups.find(group => group.key === targetKey) ?? groups[0]
  const targetName = people.find(person => person.value === target?.recipient)?.label
  const nextKey = useRef(groups.length)
  const [showErrors, setShowErrors] = useState(false)
  const fieldOptions = fields.map(field => ({
    value: field.point_id,
    label: field.column && fields.some(other => other.point_id !== field.point_id && other.name === field.name)
      ? `${field.name}（${workbookColumnLetter(field.column)} 列）` : field.name,
  }))
  const fieldIds = new Set(fieldOptions.map(field => field.value))
  const assigned = new Set(groups.flatMap(group => group.fields).filter(value => fieldIds.has(value)))
  const remaining = fieldOptions.filter(field => !assigned.has(field.value))
  const ready = !reload || (!loading && !failed && catalog.isSuccess)
  const hasSavedPlan = Boolean(schedule.recipient_id || schedule.assignments?.length || schedule.send_time)
  const canClear = !template && !once && (hasSavedPlan || Boolean(sendDates))
  const removedLastGroup = mode === 'fields' && !groups.length
  const removedWhole = mode === 'whole' && !recipient && Boolean(schedule.recipient_id)
  const recipientRequired = Boolean(template || once || (sendDates && !schedule.recipient_id) || (!scheduled && !hasSavedPlan))
  const invalidRecipient = recipient ? !people.some(option => option.value === recipient) : recipientRequired
  const wholeRecipientError = showErrors && invalidRecipient
  const recipientValid = (group: AssignmentDraft) => people.some(option => option.value === group.recipient)
  const fieldsValid = (group: AssignmentDraft) => group.fields.length > 0 && group.fields.every(value => fieldIds.has(value))

  // Keep one-off routing edits separate from the daily draft.
  const [otherRouting, setOtherRouting] = useState({ mode, recipient, groups })
  const daily = once ? otherRouting : { mode, recipient, groups }
  const dirty = name !== (template?.name ?? '') || scheduled !== Boolean(schedule.send_time) ||
    (scheduled && (time !== schedule.send_time || previousDay !== Boolean(schedule.previous_day))) ||
    (daily.mode === 'whole'
      ? Boolean(schedule.assignments?.length) || daily.recipient !== (schedule.recipient_id ?? undefined)
      : daily.groups.length !== schedule.assignments?.length || daily.groups.some((group, index) => {
        const original = schedule.assignments?.[index]
        return group.recipient !== original?.recipient_id || JSON.stringify(group.fields) !== JSON.stringify(original?.point_ids)
      }))
  useEffect(() => {
    onDirtyChange(dirty)
    return () => onDirtyChange(false)
  }, [dirty, onDirtyChange])

  function switchTiming(single: boolean) {
    const other = otherRouting
    setOtherRouting({ mode, recipient, groups })
    setMode(other.mode)
    setRecipient(other.recipient)
    setUndo(undefined)
    setTargetKey(other.groups[0]?.key ?? 0)
    setGroups(other.groups)
    setOnce(single)
    setShowErrors(false)
  }

  function update(key: number, changes: Partial<AssignmentDraft>) {
    setUndo(undefined)
    setGroups(current => current.map(group => group.key === key ? { ...group, ...changes } : group))
  }

  function assignRemaining(values: string[]) {
    if (!target || !targetName || !ready) return
    setUndo({ groups, key: target.key, label: values.length > 1 ? '撤销批量分配' : '撤销分配' })
    setGroups(current => {
      const used = new Set(current.flatMap(group => group.fields))
      const additions = values.filter(value => fieldIds.has(value) && !used.has(value))
      return current.map(group => group.key === target.key
        ? { ...group, fields: [...group.fields, ...additions] }
        : group)
    })
  }

  function apply() {
    if (sendDates && canClear && (removedLastGroup || removedWhole)) {
      onClear()
      return
    }
    if ((template && !name.trim()) || (!once && scheduled && !time)) {
      setShowErrors(true)
      return
    }
    const timing = { dataset: schedule.dataset, send_time: scheduled ? time : null, previous_day: scheduled && previousDay }
    if (mode === 'whole') {
      if (invalidRecipient) {
        setShowErrors(true)
        return
      }
      if (once) onPreview({ dataset: schedule.dataset, reading_date: date, recipient_id: recipient })
      else onApply({ ...timing, recipient_id: recipient ?? null, ...(schedule.assignments?.length ? { assignments: [] } : {}) }, name.trim())
      return
    }
    const assignments = groups.flatMap(group => group.recipient && recipientValid(group) && fieldsValid(group)
      ? [{ recipient_id: group.recipient, point_ids: group.fields }]
      : [])
    if ((!assignments.length && !canClear) || assignments.length !== groups.length) {
      setShowErrors(true)
      return
    }
    if (once) onPreview({ dataset: schedule.dataset, reading_date: date, assignments })
    else onApply({ ...timing, assignments, recipient_id: null }, name.trim())
  }

  const disabled = removedLastGroup ? !canClear : reload && (once || mode === 'fields') &&
    (loading || failed || !fields.length)

  return <Drawer
    open={open}
    afterOpenChange={visible => { if (!visible) onClosed() }}
    title={template ? `${template.name ? '编辑' : '新建'}${schedule.dataset}排班模板` : `配置${schedule.dataset}填报计划`}
    size="min(100%, 980px)"
    closable={!saving}
    onClose={() => { if (!saving) onClose() }}
    footer={<div className={styles.planField}>
      {!once && saveError && <PlatformNotice type="error" title={saveError} showRulesLink={false} />}
      <div className={styles.drawerActions}>
        {once && <Typography.Text type="secondary" className={styles.drawerStatus}>仅发送一次，不更改日常计划</Typography.Text>}
        {canClear && <Button danger disabled={!open || saving} onClick={onClear}>清空填报计划</Button>}
        <Button disabled={saving} onClick={onClose}>取消</Button>
        <Button type="primary" loading={saving} disabled={!open || disabled || (once && !botEnabled)}
          onClick={apply}>{template ? '保存模板' : once ? '预览发送' : '保存填报计划'}</Button>
      </div>
    </div>}
  >
    <div className={styles.assignmentForm} inert={saving}>
      {template ? <div className={styles.planField}>
        <label htmlFor="energy-template-name">模板名称（必填） · 字段月份 {template.month.slice(0, 7)}</label>
        <Input id="energy-template-name" value={name} maxLength={40} placeholder="例如：早班" disabled={Boolean(template.name)}
          aria-describedby={showErrors && !name.trim() ? 'energy-template-name-error' : undefined}
          status={showErrors && !name.trim() ? 'error' : undefined} onChange={event => setName(event.target.value)} />
        {showErrors && !name.trim() && <Typography.Text type="danger" id="energy-template-name-error" role="status">请填写模板名称</Typography.Text>}
        <Typography.Text type="secondary">保存模板不会更改日常计划或已排日期。返回日历后，选好模板和日期，再点击“应用模板”。</Typography.Text>
      </div> : sendDates ? <div className={styles.actions}>
        <Typography.Text strong>发送日期 · {formatSendDates(sendDates)}</Typography.Text>
        {source && <Typography.Text type="secondary">{source}</Typography.Text>}
      </div> : <fieldset className={styles.planFields}>
        <legend>填报方式</legend>
        <Radio.Group optionType="button" buttonStyle="solid" className={styles.modeSwitch} value={once} onChange={event => switchTiming(event.target.value === true)} options={[{ label: '日常计划', value: false }, { label: '指定日期', value: true }]} />
      </fieldset>}
      {once && <div className={styles.planField}>
        <label htmlFor="energy-plan-reading-date">填报日期</label>
        <DatePicker id="energy-plan-reading-date" format="YYYY年MM月DD日" allowClear={false}
          minDate={dayjs('2000-01-01')} maxDate={today} value={readingDate}
          onChange={day => { if (day) { setUndo(undefined); setReadingDate(day) } }} />
      </div>}
      {once && !botEnabled && <Typography.Text type="secondary">启用飞书机器人后可发送</Typography.Text>}
      {!people.length && <Typography.Text type="secondary">暂无已绑定飞书账号的收件人</Typography.Text>}
      {!once && <div className={styles.planTiming}>
        {!fixedTiming && <fieldset className={styles.planFields}>
          <legend>发送频率</legend>
          <Radio.Group value={scheduled} onChange={event => setScheduled(event.target.value === true)}
            options={[{ label: '仅手动发送', value: false }, { label: '每日定时发送', value: true }]} />
        </fieldset>}
        {scheduled && <div className={styles.planPair}>
          <div className={styles.planField}>
            <label htmlFor="energy-plan-time">发送时间（北京时间）</label>
            <TimePicker id="energy-plan-time" format="HH:mm" placeholder="选择时间" needConfirm={false}
              aria-describedby={showErrors && !time ? 'energy-plan-time-error' : undefined}
              status={showErrors && !time ? 'error' : undefined}
              value={time ? dayjs(`2000-01-01T${time}:00`) : null}
              onChange={value => setTime(value?.format('HH:mm') ?? null)} />
            {showErrors && !time && <Typography.Text type="danger" id="energy-plan-time-error" role="status">{fixedTiming ? '请选择发送时间' : '请选择每日发送时间'}</Typography.Text>}
          </div>
          <div className={styles.planField}>
            <label htmlFor="energy-plan-date">填报哪一天的数据</label>
            <Select id="energy-plan-date" value={previousDay ? 'yesterday' : 'today'}
              options={[{ label: '发送当天', value: 'today' }, { label: '发送前一天', value: 'yesterday' }]}
              onChange={value => { setUndo(undefined); setPreviousDay(value === 'yesterday') }} />
          </div>
        </div>}
        {scheduled && mode === 'whole' && !recipient && <Typography.Text type="warning">设置收件人后才会定时发送</Typography.Text>}
      </div>}
      <div className={styles.routingRow}>
        <Typography.Text strong>收件方式</Typography.Text>
        <Radio.Group aria-label="收件方式" value={mode} onChange={event => {
          setMode(event.target.value === 'fields' ? 'fields' : 'whole')
          setShowErrors(false)
        }} options={[
          { label: '整表分配', value: 'whole' },
          { label: fields.length || (reload && (loading || failed)) ? '按字段分配' : '按字段分配（当月无可填字段）', value: 'fields', disabled: !fields.length },
        ]} />
        {mode === 'fields' && <>
          {ready && <Typography.Text type="secondary" aria-live="polite">已分配 {assigned.size}/{fields.length} 个字段</Typography.Text>}
          {undo && <Button size="small" type="link" onClick={() => {
            setGroups(undo.groups)
            setTargetKey(undo.key)
            setUndo(undefined)
          }}>{undo.label}</Button>}
          <Button className={styles.addAssignment} disabled={groups.length >= Math.min(people.length, fields.length)} onClick={() => {
            const key = nextKey.current++
            setUndo(undefined)
            setTargetKey(key)
            setGroups(current => [...current, { key, recipient: undefined, fields: [] }])
          }}>添加收件人</Button>
        </>}
      </div>
      {reload && loading && <Typography.Text role="status">正在加载当月字段</Typography.Text>}
      {reload && failed && <Button onClick={() => void (catalog.isError ? catalog : otherMonth).refetch()}>字段加载失败，点击重试</Button>}
      {!fields.length && (!reload || (catalog.isSuccess && !loading && !failed)) && <Typography.Text type="secondary">
        {spansMonths ? '所选日期跨月，没有共同的可填字段，请分开设置' : '请在该月能源报表中检查原始读数列或启用飞书填报字段'}
      </Typography.Text>}
      {mode === 'whole' ? <div className={styles.planField}>
        <label htmlFor="energy-plan-recipient">整表收件人</label>
        <Select<string>
          id="energy-plan-recipient"
          aria-describedby={wholeRecipientError ? 'energy-plan-recipient-error' : undefined}
          status={wholeRecipientError ? 'error' : undefined}
          aria-required={recipientRequired}
          value={recipient}
          placeholder={recipientRequired ? '请选择飞书收件人（必填）' : '选择飞书收件人'}
          notFoundContent="无已绑定飞书用户 ID 的人员"
          allowClear
          showSearch={{ optionFilterProp: 'label' }}
          options={people}
          labelRender={({ label }) => label ?? '收件人已不可用'}
          onChange={setRecipient}
        />
        {wholeRecipientError && <Typography.Text id="energy-plan-recipient-error" type="danger" aria-live="polite">请选择可用的飞书收件人</Typography.Text>}
      </div> : <div className={styles.assignmentList}>
        <div className={styles.assignmentTitles}><span>分配给</span><span>飞书收件人（必填）</span><span>负责字段（必填）</span></div>
        {groups.map((group, index) => {
          const others = groups.filter(item => item.key !== group.key)
          const usedFields = new Set(others.flatMap(item => item.fields))
          const usedPeople = new Set(others.map(item => item.recipient))
          const recipientId = `energy-assignment-recipient-${group.key}`
          const fieldsId = `energy-assignment-fields-${group.key}`
          const recipientError = showErrors && !recipientValid(group)
          const fieldsError = showErrors && !fieldsValid(group)
          const count = group.fields.filter(id => fieldIds.has(id)).length
          const active = target?.key === group.key
          return <div key={group.key} className={styles.assignmentGroup} data-active={active}
            onFocusCapture={() => setTargetKey(group.key)}>
            <Radio checked={active} onChange={() => setTargetKey(group.key)}
              aria-label={`分配给${people.find(person => person.value === group.recipient)?.label ?? `收件人 ${index + 1}`}`}>
              {ready ? `${count} 项` : '…'}
            </Radio>
            <div className={styles.planField}>
              <label className={styles.mobileLabel} htmlFor={recipientId}>收件人 {index + 1}（必填）</label>
              <Select<string>
                aria-required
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
                onChange={recipient => { setTargetKey(group.key); update(group.key, { recipient }) }}
              />
              {recipientError && <Typography.Text id={`${recipientId}-error`} type="danger" aria-live="polite">请选择可用的飞书收件人</Typography.Text>}
            </div>
            <div className={styles.planField}>
              <label className={styles.mobileLabel} htmlFor={fieldsId}>负责字段（必填）</label>
              <Select<string[]>
                aria-required
                id={fieldsId}
                aria-label={`第 ${index + 1} 组负责字段`}
                aria-describedby={fieldsError ? `${fieldsId}-error` : undefined}
                status={fieldsError ? 'error' : undefined}
                mode="multiple"
                virtual={false}
                placement="bottomRight"
                popupMatchSelectWidth={820}
                listHeight={384}
                classNames={{ popup: { root: styles.fieldPopup, listItem: styles.fieldOption } }}
                value={group.fields}
                className={styles.scheduleControl}
                placeholder="选择一个或多个字段"
                showSearch={{ optionFilterProp: 'label' }}
                options={fieldOptions.map(option => ({ ...option, disabled: usedFields.has(option.value) }))}
                labelRender={({ label }) => label ?? '字段已不可用'}
                onChange={fields => { setTargetKey(group.key); update(group.key, { fields }) }}
              />
              {fieldsError && <Typography.Text id={`${fieldsId}-error`} type="danger" aria-live="polite">请选择负责字段，并移除已不可用的字段</Typography.Text>}
            </div>
            <Button size="small" type="text" aria-label={`移除收件人 ${index + 1}`} onClick={() => {
              setUndo({ groups, key: group.key, label: '撤销移除' })
              setTargetKey(groups.find(item => item.key !== group.key)?.key ?? 0)
              setGroups(current => current.filter(item => item.key !== group.key))
            }}>移除</Button>
          </div>
        })}
        {ready && fields.length > 0 && <section className={styles.remainingFields} aria-label="未分配字段">
          <div className={styles.routingRow}>
            <Typography.Text strong>{remaining.length ? `未分配 ${remaining.length} 项` : '全部字段已分配'}</Typography.Text>
            {remaining.length > 0 && <>
              <Typography.Text type="secondary" aria-live="polite">
                {targetName ? `点击字段分配给 ${targetName}` : target ? '请先选择飞书收件人' : '请先添加收件人'}
              </Typography.Text>
              {remaining.length > 1 && <Button size="small" className={styles.addAssignment}
                disabled={!targetName} onClick={() => assignRemaining(remaining.map(field => field.value))}>
                分配全部剩余
              </Button>}
            </>}
          </div>
          {remaining.length > 0 && <div className={styles.fieldChoices}>
            {remaining.map(field => <Button key={field.value} size="small" autoInsertSpace={false} disabled={!targetName}
              onClick={() => assignRemaining([field.value])}>{field.label}</Button>)}
          </div>}
        </section>}
      </div>}
    </div>
  </Drawer>
}
