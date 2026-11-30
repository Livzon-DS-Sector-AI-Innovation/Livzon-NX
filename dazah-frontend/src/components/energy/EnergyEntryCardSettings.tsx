'use client'

import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Modal, Select, Skeleton, Table, TimePicker, Typography } from 'antd'
import dayjs from 'dayjs'
import { saveEnergyEntryCardSettings, sendEnergyEntryCard } from '@/actions/energy-ledger'
import {
  ledgerRequest, type EntryCardSchedule, type EntryCardSettings, type EntryCardSettingsWrite,
} from '@/lib/api/energy-ledger'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { getUserErrorMessage } from '@/lib/user-error'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { EnergyDatePicker } from './EnergyDatePicker'

const datasets = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'] as const satisfies readonly EntryCardSchedule['dataset'][]
const key = ['energy-ledger', 'entry-card-settings']
const shanghaiDate = new Intl.DateTimeFormat('sv-SE', { dateStyle: 'short', timeZone: 'Asia/Shanghai' })

export function EnergyEntryCardSettings({ botEnabled }: { botEnabled: boolean }) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  const query = useQuery({
    queryKey: key, queryFn: () => ledgerRequest<EntryCardSettings>('/entry-card-settings'),
  })
  const [draft, setDraft] = useState<EntryCardSettingsWrite>()
  const [saveError, setSaveError] = useState('')
  const [saving, setSaving] = useState(false)
  const [send, setSend] = useState<{ dataset: EntryCardSchedule['dataset']; name: string; date: string }>()
  const [sendError, setSendError] = useState('')
  const [sending, setSending] = useState(false)
  const allowNavigation = useRef(false)
  const dirty = Boolean(draft)

  useEffect(() => {
    if (!dirty) return
    function beforeUnload(event: BeforeUnloadEvent) {
      if (!allowNavigation.current) event.preventDefault()
    }
    function confirmNavigation(event: MouseEvent) {
      if (allowNavigation.current || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (!(anchor instanceof HTMLAnchorElement) || anchor.href === window.location.href ||
          (anchor.target && anchor.target !== '_self') || anchor.hasAttribute('download')) return
      event.preventDefault()
      event.stopImmediatePropagation()
      modal.confirm({
        title: '离开飞书填报计划',
        content: '本次修改尚未保存，离开后将丢弃这些修改。',
        okText: '放弃并离开',
        cancelText: '继续编辑',
        onOk: () => {
          allowNavigation.current = true
          setDraft(undefined)
          anchor.click()
        },
      })
    }
    window.addEventListener('beforeunload', beforeUnload)
    document.addEventListener('click', confirmNavigation, true)
    return () => {
      window.removeEventListener('beforeunload', beforeUnload)
      document.removeEventListener('click', confirmNavigation, true)
    }
  }, [dirty, modal])

  if (query.isPending) return <Skeleton active />
  if (!query.data) return <PlatformNotice
    type="error"
    title={getUserErrorMessage(query.error?.message)}
    showRulesLink={false}
    action={<Button type="link" onClick={() => void query.refetch()}>重试加载填报设置</Button>}
  />

  const saved = query.data
  const selected = draft ?? saved
  const schedules: EntryCardSchedule[] = datasets.map(dataset => selected.schedules.find(item => item.dataset === dataset) ?? { dataset, previous_day: false })
  const people = saved.people.map(person => ({
    value: person.id,
    label: person.department ? `${person.name} · ${person.department}` : person.name,
  }))
  const missingRecipient = schedules.some(row => row.send_time && !row.recipient_id)

  function update(dataset: EntryCardSchedule['dataset'], changes: Partial<EntryCardSchedule>) {
    allowNavigation.current = false
    setSaveError('')
    setDraft({
      schedules: schedules.map(row => row.dataset === dataset ? { ...row, ...changes } : row),
      version: selected.version,
    })
  }

  async function save() {
    if (!draft || missingRecipient) return
    setSaving(true)
    setSaveError('')
    try {
      const result = unwrapServerActionResult(await saveEnergyEntryCardSettings(draft))
      client.setQueryData(key, result)
      setDraft(undefined)
      message.success('填报计划已保存')
    } catch (cause) {
      setSaveError(getActionErrorMessage(cause, '保存填报计划'))
    } finally {
      setSaving(false)
    }
  }

  async function sendNow() {
    if (!send?.date) return
    setSending(true)
    setSendError('')
    try {
      unwrapServerActionResult(await sendEnergyEntryCard({ dataset: send.dataset, reading_date: send.date }))
      setSend(undefined)
      await client.invalidateQueries({ queryKey: ['energy-ledger', 'notifications'] })
      message.success('填报卡片已加入发送队列')
    } catch (cause) {
      setSendError(getActionErrorMessage(cause, '发送填报卡片'))
    } finally {
      setSending(false)
    }
  }

  return <section aria-labelledby="energy-entry-card-heading">
    <Typography.Title id="energy-entry-card-heading" level={4}>飞书填报计划</Typography.Title>
    <Table<EntryCardSchedule>
      rowKey="dataset"
      size="small"
      pagination={false}
      scroll={{ x: 760 }}
      dataSource={schedules}
      columns={[
        { title: '原始数据表', dataIndex: 'dataset', width: 110 },
        { title: '收件人', width: 220, render: (_, row) => <Select
          aria-label={`${row.dataset}收件人`}
          value={row.recipient_id}
          status={row.send_time && !row.recipient_id ? 'error' : undefined}
          disabled={saving}
          placeholder="选择飞书收件人"
          notFoundContent="无已绑定飞书用户 ID 的人员"
          allowClear
          showSearch={{ optionFilterProp: 'label' }}
          options={people}
          labelRender={({ label }) => label ?? '收件人已不可用'}
          style={{ width: '100%' }}
          onChange={value => update(row.dataset, { recipient_id: value ?? null })}
        /> },
        { title: '每日发送时间（北京时间）', width: 200, render: (_, row) => <TimePicker
          aria-label={`${row.dataset}每日发送时间`}
          format="HH:mm"
          placeholder="不定时发送"
          disabled={saving}
          value={row.send_time ? dayjs(`2000-01-01T${row.send_time}:00`) : null}
          onChange={time => update(row.dataset, { send_time: time?.format('HH:mm') ?? null })}
        /> },
        { title: '定时填报日期', width: 140, render: (_, row) => <Select
          aria-label={`${row.dataset}定时填报日期`}
          disabled={saving || !row.send_time}
          style={{ width: '100%' }}
          value={row.previous_day ? 'yesterday' : 'today'}
          options={[{ label: '发送当天', value: 'today' }, { label: '发送前一天', value: 'yesterday' }]}
          onChange={value => update(row.dataset, { previous_day: value === 'yesterday' })}
        /> },
        { title: '操作', width: 100, render: (_, row) => {
          const storedRecipient = saved.schedules.find(item => item.dataset === row.dataset)?.recipient_id
          const person = people.find(item => item.value === storedRecipient)
          return <Button
            aria-label={`发送${row.dataset}填报卡片`}
            disabled={!botEnabled || saving || !person || row.recipient_id !== storedRecipient}
            onClick={() => {
              if (!person) return
              setSendError('')
              setSend({ dataset: row.dataset, name: person.label, date: shanghaiDate.format(new Date()) })
            }}
          >立即发送</Button>
        } },
      ]}
    />
    {missingRecipient && <PlatformNotice type="error" title="请为设置了发送时间的表选择收件人。" showRulesLink={false} />}
    {saveError && <PlatformNotice
      type="error"
      title={saveError}
      showRulesLink={false}
      action={<Button type="link" disabled={saving} onClick={() => {
        setDraft(undefined)
        setSaveError('')
        void query.refetch()
      }}>重新载入已保存计划</Button>}
    />}
    <Button disabled={!draft || missingRecipient} loading={saving} onClick={() => void save()}>保存填报计划</Button>
    <Modal
      title={send ? `发送${send.dataset}填报卡片` : '发送填报卡片'}
      open={Boolean(send)}
      okText="确认发送"
      cancelText="取消"
      okButtonProps={{ disabled: !send?.date }}
      confirmLoading={sending}
      onOk={() => void sendNow()}
      onCancel={() => { if (!sending) setSend(undefined) }}
    >
      <p>收件人 {send?.name}</p>
      <label htmlFor="energy-entry-card-date">填报日期</label>
      <EnergyDatePicker
        id="energy-entry-card-date"
        label="填报日期"
        value={send?.date ?? ''}
        disabled={sending}
        onChange={date => {
          if (send) setSend({ ...send, date })
          setSendError('')
        }}
      />
      {sendError && <PlatformNotice type="error" title={sendError} showRulesLink={false} />}
    </Modal>
  </section>
}
