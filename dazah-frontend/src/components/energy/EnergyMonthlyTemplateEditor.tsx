import { useEffect, useState, type ComponentProps } from 'react'
import { App, Button, Input, Modal, Radio, Typography } from 'antd'
import dayjs from 'dayjs'
import type { EntryCardSchedule } from '@/lib/api/energy-ledger'
import { shanghaiDate } from './useEntryCardFields'
import { EnergyEntryCardAssignments } from './EnergyEntryCardAssignments'
import type { TemplateDraft } from './EnergyEntryCalendar'
import styles from './EnergySettingsClient.module.css'

type Props = Pick<ComponentProps<typeof EnergyEntryCardAssignments>,
  'schedule' | 'people' | 'fields' | 'saving' | 'saveError' | 'onClose' | 'onDirtyChange'> & {
  template: TemplateDraft
  onSave: (name: string, month: string, plans: EntryCardSchedule[]) => void
}

const weekdays = Array.from('一二三四五六日')

export function EnergyMonthlyTemplateEditor({
  template, schedule, people, fields, saving, saveError, onClose, onDirtyChange, onSave,
}: Props) {
  const { modal } = App.useApp()
  const [initial] = useState(() => template.days ?? [])
  const year = dayjs(shanghaiDate.format(new Date())).startOf('year')
  const initialMonth = initial.length && dayjs(template.month).daysInMonth() === initial.length
    ? template.month : undefined
  const [month, setMonth] = useState(initialMonth)
  const [name, setName] = useState(template.name)
  const [details, setDetails] = useState<{ name: string; month?: string } | undefined>(
    initialMonth ? undefined : { name: template.name },
  )
  const [errors, setErrors] = useState(false)
  const [plans, setPlans] = useState<(EntryCardSchedule | undefined)[]>(initial)
  const [index, setIndex] = useState(0)
  const [revision, setRevision] = useState(0)
  const [last, setLast] = useState(0)
  const [dayDirty, setDayDirty] = useState(false)
  const start = dayjs(month)
  const count = month ? start.daysInMonth() : 0
  const dates = Array.from({ length: count }, (_, i) => start.date(i + 1))
  const labels = dates.map(date => `${date.format('M月D日')} 周${weekdays[(date.day() + 6) % 7]}`)
  const visible = plans.slice(0, count)
  const complete = visible.filter((item): item is EntryCardSchedule => Boolean(item))
  const remaining = count - complete.length
  const source = visible[last]
  const dirty = dayDirty || name !== template.name || month !== initialMonth || plans !== initial

  useEffect(() => {
    onDirtyChange(dirty || Boolean(details && (details.name !== name || details.month !== month)))
    return () => onDirtyChange(false)
  }, [dirty, details, name, month, onDirtyChange])

  function next() {
    if (!details?.name.trim() || !details.month) {
      setErrors(true)
      return
    }
    const length = dayjs(details.month).daysInMonth()
    if (plans.length < length) {
      const seed = template.name && !initial.length ? schedule : undefined
      setPlans([...plans, ...Array.from({ length: length - plans.length }, () => seed)])
    }
    if (last >= length) setLast(0)
    if (index >= length) setIndex(0)
    setName(details.name.trim())
    setMonth(details.month)
    setDetails(undefined)
    setErrors(false)
  }

  function leave() {
    if (!dirty) return onClose()
    modal.confirm({
      centered: true, title: '退出模板编辑？',
      content: `「${name}」未保存的排班修改将丢失。`,
      okText: '放弃修改', cancelText: '继续编辑', onOk: onClose,
    })
  }

  function selectDay(i: number) {
    if (index === i) return
    if (!dayDirty) return setIndex(i)
    modal.confirm({
      centered: true, title: `切换到${labels[i]}？`,
      content: `${labels[index]}尚未完成的修改将丢失，其他日期不变。`,
      okText: '放弃并切换', cancelText: '继续编辑', onOk: () => setIndex(i),
    })
  }

  function finish(plan: EntryCardSchedule) {
    const updated = plans.map((item, i) => i === index ? plan : item)
    setRevision(value => value + 1)
    setPlans(updated)
    setLast(index)
    const unfilled = updated.slice(0, count).findIndex((item, i) => i > index && !item)
    const nextIndex = unfilled >= 0 ? unfilled : updated.slice(0, count).findIndex(item => !item)
    if (nextIndex >= 0) setIndex(nextIndex)
  }

  function fill(plan: EntryCardSchedule) {
    modal.confirm({
      centered: true, title: `用${labels[last]}的安排填充 ${remaining} 天？`,
      content: '只填充模板中尚未排班的日期，已填写的日期不变。',
      okText: '确认填充', cancelText: '取消',
      onOk: () => setPlans(plans.map((item, i) => i < count ? item ?? plan : item)),
    })
  }

  function describe(plan: EntryCardSchedule) {
    const ids = plan.recipient_id ? [plan.recipient_id] : plan.assignments?.map(group => group.recipient_id) ?? []
    return ids.map(id => people.find(person => person.value === id)?.label ?? '已失效').join('、')
  }

  return <>
    {details && <Modal open centered title={`${template.name ? '编辑' : '新建'}${schedule.dataset}排班模板`}
      okText={month ? '确定' : '下一步'} cancelText="取消" onOk={next}
      onCancel={() => { if (month) { setDetails(undefined); setErrors(false) } else onClose() }}>
      <div className={styles.planForm}>
        <div className={styles.planField}>
          <label htmlFor="energy-template-name">模板名称（必填）</label>
          <Input id="energy-template-name" value={details.name} disabled={Boolean(template.name)} maxLength={40}
            placeholder="例如：动力车间轮班" onChange={event => setDetails({ ...details, name: event.target.value })}
            status={errors && !details.name.trim() ? 'error' : undefined} />
          {errors && !details.name.trim() && <Typography.Text type="danger" role="status">请填写模板名称</Typography.Text>}
        </div>
        <fieldset className={styles.planFields}>
          <legend>{year.year()} 年模板月份（必选）</legend>
          <Radio.Group value={details.month} className={styles.templateMonths} aria-label="模板月份"
            options={Array.from({ length: 12 }, (_, i) => ({
              value: year.month(i).format('YYYY-MM-DD'), label: `${i + 1}月`,
            }))}
            onChange={event => setDetails({ ...details, month: event.target.value })} />
          {errors && !details.month && <Typography.Text type="danger" role="status">请选择模板月份</Typography.Text>}
        </fieldset>
      </div>
    </Modal>}
    {month && <section className={styles.templateWorkspace} aria-label="月排班模板编辑">
      <div className={styles.templateHeader}>
        <div className={styles.actions}>
          <Typography.Title level={4}>{schedule.dataset} · {name}</Typography.Title>
          <Button size="small" disabled={saving || dayDirty} onClick={() => setDetails({ name, month })}>修改模板信息</Button>
        </div>
        <div className={styles.actions}>
          <Button disabled={saving} onClick={leave}>退出编辑</Button>
          <Button type="primary" loading={saving} disabled={remaining > 0 || dayDirty}
            onClick={() => onSave(name, month, complete)}>保存模板</Button>
        </div>
      </div>
      {saveError && <Typography.Text type="danger" role="status">{saveError}</Typography.Text>}
      <div className={styles.templateLayout} inert={saving}>
        <div className={styles.monthPanel}>
          <div className={styles.monthActions}>
            <Typography.Text strong>{start.format('YYYY年M月')}</Typography.Text>
            <Typography.Text type="secondary" aria-live="polite">已填写 {complete.length}/{count} 天</Typography.Text>
            {source && remaining > 0 && <Button size="small" disabled={dayDirty} onClick={() => fill(source)}>用{dates[last].format('M月D日')}填充未排日期</Button>}
          </div>
          <div className={styles.templateDays} role="group" aria-label="每日排班">
            {weekdays.map(day => <Typography.Text key={day} type="secondary">周{day}</Typography.Text>)}
            {visible.map((plan, i) => <Button type="text" key={i} onClick={() => selectDay(i)}
              style={i === 0 ? { gridColumnStart: start.day() || 7 } : undefined}
              aria-pressed={index === i} title={plan ? describe(plan) : labels[i]}
              aria-label={`${labels[i]} · ${plan ? plan.send_time + ' · ' + describe(plan) : '待填写'}`}>
              <strong>{i + 1}{plan && ' ✓'}</strong>
              <span>{plan ? plan.send_time : '待填写'}</span>
              {plan && <span className={styles.dayRecipient}>{describe(plan)}</span>}
            </Button>)}
          </div>
        </div>
        <EnergyEntryCardAssignments key={`${month}-${index}-${Boolean(plans[index])}-${revision}`} open initialOnce={false}
          schedule={plans[index] ?? source ?? schedule} template={{
            date: dates[index].format('YYYY-MM-DD'), label: labels[index], isNew: !plans[index],
          }}
          fields={fields} people={people} saving={saving} saveError="" botEnabled={false}
          onDirtyChange={setDayDirty} onClose={onClose} onClosed={onClose}
          onClear={() => {}} onPreview={() => {}}
          onApply={finish} />
      </div>
    </section>}
  </>
}
