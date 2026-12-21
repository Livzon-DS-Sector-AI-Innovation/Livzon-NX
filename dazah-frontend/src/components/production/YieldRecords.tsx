'use client'

import { useRef, useState } from 'react'
import { App, Button, DatePicker, Drawer, Flex, Input, Modal, Radio, Select, Space, Table, Tabs, Tag, Tooltip, Typography } from 'antd'
import { getYieldRecords, runYieldCommand } from '@/actions/production-yield-cards'
import { PRODUCTION_SCHEDULING_SECTIONS } from '@/lib/production-overview-sections'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'
import { yieldRequestId } from './yieldRequestId'

type Records = components['schemas']['YieldRecords']
type Row = components['schemas']['YieldRow']
type Action = 'resend' | 'remind' | 'cancel'
const labels = { resend: '补发', remind: '提醒', cancel: '撤销' }
const scopes = [
  { label: '全部批次', value: 'all' },
  { label: '仅看未填报', value: 'unreported' },
  { label: '仅看可补发', value: 'resend' },
]
const display = (value?: string | null) => value ? value.replace('T', ' ').slice(0, 16) : '—'
export const yieldProducts = PRODUCTION_SCHEDULING_SECTIONS.filter(({ key }) => key !== 'LN')

export default function YieldRecords({ product, products }: { product: string; products?: string[] }) {
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [code, setCode] = useState(product)
  const [data, setData] = useState<Records>()
  const [query, setQuery] = useState('')
  const [dates, setDates] = useState<string[]>([])
  const [status, setStatus] = useState<string>()
  const [scope, setScope] = useState('all')
  const [tab, setTab] = useState('batches')
  const [history, setHistory] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [sending, setSending] = useState(false)
  const [reason, setReason] = useState('')
  const [pending, setPending] = useState<{ action: Action; row: Row; id: string }>()
  const loadId = useRef(0)
  const options = yieldProducts.filter(item => !products || products.includes(item.key))
  const name = options.find(item => item.key === code)?.label
  async function load(next: string, batch = '') {
    const id = ++loadId.current
    setLoading(true)
    setError('')
    setHistory(batch)
    try {
      const res = unwrapServerActionResult(await getYieldRecords(next, batch))
      if (id === loadId.current) setData(res)
    } catch (err) {
      if (id === loadId.current) {
        setData(undefined)
        setError(getActionErrorMessage(err, '加载填报记录'))
      }
    } finally {
      if (id === loadId.current) setLoading(false)
    }
  }
  function start(next: string) {
    setOpen(true)
    setCode(next)
    setData(undefined)
    setQuery('')
    setScope('all')
    setStatus(undefined)
    setDates([])
    setTab('batches')
    void load(next)
  }
  function choose(action: Action, row: Row) {
    setReason('')
    setPending({ action, row, id: yieldRequestId() })
  }
  async function confirm() {
    if (!pending || !data?.revision || sending) return
    const { action, row, id } = pending
    setSending(true)
    try {
      const result = await runYieldCommand(code, {
        action, batch: row.batch, revision: data.revision, request_id: id,
        expected_key: row.key, planned_at: row.planned_at, reason: reason.trim(),
      })
      message.success(unwrapServerActionResult(result))
    } catch (err) {
      message.error(getActionErrorMessage(err, '产量填报'))
    } finally {
      setSending(false)
      setPending(undefined)
      await load(code)
    }
  }
  if (!options.some(item => item.key === product)) return null
  const rows = (data?.rows ?? []).filter(row => {
    if (scope === 'unreported' && row.reported) return false
    if (scope === 'resend' && !row.can_send) return false
    const day = row.planned_at?.slice(0, 10)
    return (!status || row.status === status) && row.batch.toLowerCase().includes(query.trim().toLowerCase())
      && (!dates.length || (day && day >= dates[0] && day <= dates[1]))
  })
  return <>
    <Button size="small" onClick={() => start(product)}>产量填报管理</Button>
    <Drawer title={name + ' · 产量填报管理'} size="min(1240px, 100vw)" open={open} destroyOnHidden
      onClose={() => { ++loadId.current; setOpen(false) }}
      extra={<Space>
        {products && <Select aria-label="选择产品" value={code} style={{ width: 150 }} onChange={start}
          options={options.map(item => ({ label: item.label, value: item.key }))} />}
        <Button onClick={() => void load(code, history)} loading={loading}>刷新</Button>
      </Space>}>
      {error && <Typography.Text type="danger" role="status">{error}</Typography.Text>}
      {data && <Flex gap="small" align="center" wrap>
        <Tag color={data.allowed && data.connected ? 'success' : 'default'}>
          {data.development ? '开发测试' : '正式环境'} · {!data.group_suffix ? '未绑定' : !data.allowed ? '已隔离' : data.connected ? '已连接' : '未连接'}
        </Tag>
        {data.group_suffix && <Typography.Text>群尾号 {data.group_suffix}</Typography.Text>}
        <Typography.Text type="secondary">{data.auto_send && data.allowed ? '自动推送已开启' : '自动推送未运行'}</Typography.Text>
        <Typography.Text type="secondary">北京时间 · 24 / 72 小时提醒，以卡片截止时间为准</Typography.Text>
      </Flex>}
      <Tabs activeKey={tab} onChange={key => { setTab(key); if (history) void load(code) }}
        items={[{ key: 'batches', label: '批次填报' }, { key: 'events', label: '操作记录' }]} />
      {tab === 'batches' ? <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <Flex gap="small" align="center" wrap>
          <Radio.Group aria-label="批次快捷筛选" optionType="button" buttonStyle="solid" value={scope}
            options={scopes} onChange={e => setScope(e.target.value)} />
          <Input allowClear placeholder="批号" value={query} onChange={e => setQuery(e.target.value)} style={{ width: 160 }} />
          <Select placeholder="全部状态" value={status} allowClear style={{ width: 175 }} onChange={setStatus}
            options={Array.from(new Set(data?.rows.map(row => row.status)), value => ({ label: value, value }))} />
          <DatePicker.RangePicker key={code} onChange={(range, values) => setDates(range ? values : [])}
            placeholder={['计划放罐开始', '计划放罐结束']} />
        </Flex>
        <Table<Row> rowKey="batch" size="small" dataSource={rows} loading={loading}
          locale={{ emptyText: error ? '加载失败，请刷新重试' : data?.rows.length ? '暂无匹配批次' :
            data && !data.group_suffix ? '尚未绑定产量填报群' : '暂无填报批次' }}
          pagination={{ pageSize: 12, hideOnSinglePage: true }}
          scroll={{ x: 1100 }} columns={[
            { title: '批号 / 发酵罐', width: 120, render: (_, row) => <div>
              <Button type="link" size="small" onClick={() => { setTab('events'); void load(code, row.batch) }}>{row.batch}</Button>
              <div>{row.tank || '—'}</div></div> },
            { title: '计划放罐 / 推送', width: 146, render: (_, row) => <>{display(row.planned_at)}<br />{display(row.push_at)}</> },
            { title: '状态', render: (_, row) => <div>
              <Tag color={row.reported ? 'success' : row.active ? 'processing' : row.reason ? 'warning' : 'default'}>{row.status}</Tag>
              {row.retry_at && <div>重试 {display(row.retry_at)}</div>}
            </div>, width: 122 },
            { title: '原因说明', width: 194, render: (_, row) =>
              row.reason || (!row.reported && row.resend_block_reason) || '—' },
            { title: '发卡 / 截止', width: 146, render: (_, row) => <>{display(row.sent_at)}<br />{display(row.expires_at)}</> },
            { title: '产量 (kg) / 提交人', render: (_, row) => <>{row.quantity?.toLocaleString('zh-CN', { minimumFractionDigits: 2 }) ?? '—'}<br />{row.submitter || '—'} {row.submitted_at && display(row.submitted_at)}</> },
            { title: '操作', width: 196, fixed: 'end', render: (_, row) => <div>
              {row.can_send
                ? <Button type="link" size="small" onClick={() => choose('resend', row)}>单批补发</Button>
                : <Tooltip title={row.resend_block_reason} trigger={['hover', 'focus', 'click']}>
                  <span tabIndex={0} aria-label={'无法单批补发，' + row.resend_block_reason} style={{ display: 'inline-block' }}>
                    <Button type="link" size="small" disabled style={{ pointerEvents: 'none' }}>单批补发</Button>
                  </span>
                </Tooltip>}
              {row.active && <>
                <Button type="link" size="small" onClick={() => choose('remind', row)}>提醒</Button>
                <Button type="link" size="small" danger onClick={() => choose('cancel', row)}>撤销</Button>
              </>}
              {row.last_reminder && <div>已提醒 {display(row.last_reminder)}</div>}
            </div> },
          ]} />
        <Typography.Text type="secondary">按最新排产列出近 90 天和未来 7 天的批次。点击批号查看操作记录。</Typography.Text>
      </Space> : <>
        <Space>
          <Input.Search key={history} defaultValue={history} placeholder="完整批号" allowClear maxLength={64}
            onSearch={value => void load(code, value.trim())} />
          {data?.more && <Typography.Text type="secondary">显示最近 100 条</Typography.Text>}
        </Space>
        <Table size="small" loading={loading} rowKey="index" pagination={{ pageSize: 12, hideOnSinglePage: true }}
          dataSource={data?.events.map((event, index) => ({ ...event, index }))} scroll={{ x: 700 }} columns={[
            { title: '操作时间', dataIndex: 'occurred_at', render: display },
            { title: '批号', dataIndex: 'batch' }, { title: '发酵罐', dataIndex: 'tank' },
            { title: '操作', dataIndex: 'kind' }, { title: '操作人', dataIndex: 'actor' },
            { title: '说明', dataIndex: 'note' },
          ]} />
      </>}
    </Drawer>
    {pending && <Modal open title={(pending.action === 'resend' ? '单批补发' : labels[pending.action]) + ' · ' + pending.row.batch}
      onCancel={() => setPending(undefined)} onOk={() => void confirm()} confirmLoading={sending}
      okText={'确认' + labels[pending.action]} cancelText="取消" closable={!sending} mask={{ closable: false }}
      cancelButtonProps={{ disabled: sending }}
      okButtonProps={{ danger: pending.action === 'cancel', disabled: pending.action === 'cancel' && !reason.trim() }}>
      <p>{name} · 群尾号 {data?.group_suffix} · 计划放罐 {display(pending.row.planned_at)}</p>
      <p>{pending.action === 'resend' ? '仅补发本批，新卡有效期 7 天。发送成功后原卡失效。' :
        pending.action === 'remind' ? '在原卡下回复提醒，十分钟内不重复提醒。' : '原卡将无法再提交，同一计划不会再次自动发卡。'}</p>
      {pending.action !== 'remind' && <Input.TextArea maxLength={200} value={reason}
        placeholder={pending.action === 'cancel' ? '撤销原因（必填）' : '补发原因（选填）'} onChange={e => setReason(e.target.value)} />}
    </Modal>}
  </>
}
