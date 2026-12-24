'use client'

import { useEffect, useEffectEvent, useState } from 'react'
import { App, Button, Flex, Modal, Select, Space, Spin, Switch, TimePicker, Typography } from 'antd'
import dayjs from 'dayjs'
import { updateSource } from '@/actions/feishu-sync'
import { intervalName, periods, readSources, type Change, type Source } from '@/lib/feishu-sync-dashboard'

const channelName = 'feishu-sync-settings'

export function announceSyncChange(page: string) {
  if (typeof BroadcastChannel === 'undefined') return
  const channel = new BroadcastChannel(channelName)
  channel.postMessage(page)
  channel.close()
}

export function useSyncChanges(onChange: (page: string) => void) {
  const receive = useEffectEvent(onChange)
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return
    const channel = new BroadcastChannel(channelName)
    channel.onmessage = event => receive(event.data)
    return () => channel.close()
  }, [])
}

export function Frequency({ row, disabled, onChange }: {
  row?: Source; disabled?: boolean; onChange: (value: Change) => void
}) {
  const [at, setAt] = useState<string>()
  if (row?.event_only) return <Typography.Text type="secondary">{row.cadence}</Typography.Text>
  const options = [...periods.map(value => ({ value: String(value), label: intervalName(value) })),
    { value: 'daily', label: row?.daily_at ? '每天 ' + row.daily_at : '每天定时' }]
  return <>
    <Select aria-label={row ? row.name + '同步频率' : '批量修改频率'} style={{ width: 120 }}
      disabled={disabled} placeholder="批量修改频率" options={options}
      value={row?.daily_at ? 'daily' : row?.minutes ? String(row.minutes) : null}
      onSelect={value => {
        if (value === 'daily') setAt(row?.daily_at ?? '08:00')
        else {
          const minutes = periods.find(n => String(n) === value)
          if (minutes) onChange({ minutes })
        }
      }} />
    {at && <Modal title="每天定时同步（北京时间）" open width={360}
      onCancel={() => setAt(undefined)}
      onOk={() => { setAt(undefined); onChange({ daily_at: at }) }}>
      <TimePicker format="HH:mm" needConfirm={false} allowClear={false}
        value={dayjs('2000-01-01 ' + at)} onChange={value => value && setAt(value.format('HH:mm'))} />
    </Modal>}
  </>
}

export default function SourceSchedule({ page, code, name, disabled, changed }: {
  page: string; code?: string; name?: string; disabled?: boolean; changed?: () => void
}) {
  const { message } = App.useApp()
  const [row, setRow] = useState<Source>()
  const [saving, setSaving] = useState(false)
  const [attempt, refresh] = useState(0)
  const [error, setError] = useState(false)
  useSyncChanges(key => { if (key === page) refresh(v => v + 1) })
  useEffect(() => {
    const request = new AbortController()
    readSources(page, request.signal).then(rows => {
      if (request.signal.aborted) return
      const found = rows.find(r => code ? r.code === code : r.name === name)
      setRow(found)
      setError(!found)
    }).catch(() => { if (!request.signal.aborted) setError(true) })
    return () => request.abort()
  }, [page, code, name, attempt])
  if (error) return <Button type="link" onClick={() => refresh(v => v + 1)}>重新读取同步方式</Button>
  if (!row || row.page !== page || (code ? row.code !== code : row.name !== name)) return <Spin size="small" />
  const blocked = disabled || saving || ['missing', 'disabled'].includes(row.state)
  async function save(source: Source, change: Change) {
    setSaving(true)
    try {
      const result = await updateSource(page, source.code, change)
      if (result.ok) {
        message.success(result.message)
        announceSyncChange(page)
        changed?.()
      } else message.error(result.message)
    } catch {
      message.error('未确认保存结果，请刷新核对')
    } finally {
      setSaving(false)
      refresh(v => v + 1)
    }
  }
  return <Flex vertical gap={4} className="mb-4">
    <Space wrap>
      <Typography.Text strong>自动同步</Typography.Text>
      <Switch aria-label={row.name + '自动同步'} disabled={blocked} loading={saving} checked={row.automatic}
        onChange={enabled => void save(row, { enabled })} />
      <Frequency disabled={blocked} row={row} onChange={change => void save(row, change)} />
    </Space>
    <Typography.Text type="secondary">
      {row.state === 'missing' ? '请先保存数据源' : row.state === 'disabled' ? '数据源已停用'
        : page === 'production:plan:scheduling' ? '开关和频率立即生效。首次同步或排产内容变化时才生成存档。'
          : '同步方式修改后立即生效'}
    </Typography.Text>
  </Flex>
}
