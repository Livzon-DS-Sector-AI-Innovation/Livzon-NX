'use client'

import { useViewFields, useSaveField, view } from '@/components/shared/PageViewState'
import { Suspense, useEffect, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import Link from 'next/link'
import dayjs from 'dayjs'
import { App, Button, Card, DatePicker, Empty, Input, Modal, Select, Space, Spin, Table, Tabs, Tag, Typography } from 'antd'
import { archiveDailyReport, getDailyReport } from '@/actions/production'
import { hasProductionAnomalyProduct, PRODUCTION_PAGE_KEYS, useProductionPermissions } from '@/components/production/useProductionPermissions'
import { getOverviewProductStages } from '@/lib/production-workbench'
import { PRODUCTION_SCHEDULING_SECTIONS } from '@/lib/production-overview-sections'
import { useAuthStore } from '@/stores/auth'
import type { components } from '@/types/generated/schema'

type Report = components['schemas']['DailyReport']
const workshops: Record<string, string> = { MC: '101-2', LN: '101-2', DR: '102-1', LV: '103', MV: '103', FA: '103', TY: '未分配' }
const kg = (value: number | null) => value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: 10 })
const time = (value?: string | null) => value?.replace('T', ' ').slice(0, 16) || '—'
const stamp = (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm')
const batchLink = (product: string, batch: string | null) => (
  <Link href={'/production/anomalies?' + new URLSearchParams({ product, batch: batch ?? '', ...(batch ? { archive: '1' } : {}) })}>{batch || '查看历史'}</Link>
)

function Contents({ report }: { report: Report }) {
  const { items, day } = report.content
  const batches = items.flatMap(i => i.batches.map(b => ({ ...b, product: i.product, name: i.name })))
  const changes = items.flatMap(i => i.changes.map(c => ({ ...c, product: i.product, name: i.name })))
  const anomalies = items.flatMap(i => i.anomalies.map(a => ({ ...a, product: i.product, name: i.name })))
  const pending = items.flatMap(i => i.pending.map(text => ({ name: i.name, text })))
  const table = { size: 'small', scroll: { x: 'max-content' }, pagination: { pageSize: 12, hideOnSinglePage: true } } as const
  const sum = (key: 'output' | 'month_output') => items.some(i => i[key] != null)
    ? kg(items.reduce((total, i) => total + (i[key] ?? 0), 0)) : '—'
  return <>
    <Table {...table} rowKey="product" dataSource={items} pagination={false} columns={[
      { title: '车间', dataIndex: 'workshop' }, { title: '产品', dataIndex: 'name' },
      { title: '计划放罐（批）', dataIndex: 'planned', align: 'right' },
      { title: '实际放罐（批）', dataIndex: 'actual', align: 'right' },
      { title: '当日产量（kg）', dataIndex: 'output', align: 'right', render: kg },
      { title: '月累计（kg）', dataIndex: 'month_output', align: 'right', render: kg },
      { title: '待核对', align: 'right', render: (_, item) => item.pending.length },
    ]} summary={() => items.length > 1 && <Table.Summary.Row>
      {['合计', '', items.reduce((n, i) => n + i.planned, 0), items.reduce((n, i) => n + i.actual, 0), sum('output'), sum('month_output'), pending.length]
        .map((value, index) => <Table.Summary.Cell key={index} index={index} align={index ? 'right' : 'left'}><strong>{value}</strong></Table.Summary.Cell>)}
    </Table.Summary.Row>} />
    <Typography.Text type="secondary">产量按实际放罐日统计，缺失值显示为 —，合录产量只计一次。批号链接打开实时历史记录。</Typography.Text>
    <Tabs items={[
      { key: 'batches', label: '相关批次 ' + batches.length, children:
        <Table {...table} rowKey={b => b.product + b.batch_no} dataSource={batches} columns={[
          { title: '产品', dataIndex: 'name' }, { title: '批号', render: (_, b) => batchLink(b.product, b.batch_no) },
          { title: '发酵罐', render: (_, b) => {
            const tank = b.actual_tanks?.join('、') || b.events.filter(e => e.stage === 'ferment').map(e => e.tank_no).join('、')
            if (b.product !== 'FA' || !tank) return tank || '—'
            return tank + (b.actual_tanks?.length ? '（飞书）' : '（排产）')
          } },
          { title: '实际进罐', dataIndex: 'inoculated_at', render: time },
          { title: '实际放罐', dataIndex: 'dumped_at', render: time },
          { title: '当日产量（kg）', align: 'right', render: (_, b) => kg(b.dumped_at?.startsWith(day) ? b.yield_kg : null) },
          { title: '产量来源', render: (_, b) => b.yield_source || '—' },
          { title: '数据状态', render: (_, b) => b.review_reason || b.data_status || '—' },
        ]} /> },
      { key: 'pending', label: '待核对 ' + pending.length, children: pending.length
        ? pending.map((p, i) => <Typography.Paragraph key={i}><Tag color="warning">{p.name}</Tag>{p.text}</Typography.Paragraph>)
        : <Empty description="没有待核对事项" /> },
      { key: 'changes', label: '排产变动 ' + changes.length, children:
        <Table {...table} dataSource={changes} rowKey="id" columns={[
          { title: '产品', dataIndex: 'name' }, { title: '批号', render: (_, c) => batchLink(c.product, c.batch_no) },
          { title: '阶段', dataIndex: 'stage_label' }, { title: '变动', dataIndex: 'change_label' },
          { title: '原安排', dataIndex: 'old_at', render: time }, { title: '新安排', dataIndex: 'new_at', render: time },
          { title: '处理状态', render: (_, c) => c.restored ? '已恢复' : c.explained ? '已说明' : c.dismissed ? '不用处理' : '待处理' },
        ]} /> },
      { key: 'anomalies', label: '异常登记 ' + anomalies.length, children:
        <Table {...table} dataSource={anomalies} rowKey="id" columns={[
          { title: '产品', dataIndex: 'name' }, { title: '批号', render: (_, a) => batchLink(a.product, a.batch_no) },
          { title: '罐号', dataIndex: 'tank_no' }, { title: '阶段', dataIndex: 'stage_label' },
          { title: '类型', dataIndex: 'anomaly_type_label' }, { title: '原因', dataIndex: 'reason', width: 360 }, { title: '备注', dataIndex: 'remark' },
        ]} /> },
    ]} />
  </>
}

function ReportView({ day, products }: { day: string; products: string }) {
  const { canOperate, canExport } = useProductionPermissions(PRODUCTION_PAGE_KEYS.anomalies)
  const { message } = App.useApp()
  const [report, setReport] = useState<Report>()
  const [version, setVersion] = useState(0)
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [reason, setReason] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let active = true
    getDailyReport(day, products, version).then(res => {
      if (!active) return
      if (res.code === 200 && res.data) setReport(res.data)
      else setError(res.message || '日报读取失败')
    }).catch(() => { if (active) setError('日报读取失败') })
    return () => { active = false }
  }, [day, products, version, revision])
  function load(next: number) {
    setReport(undefined)
    setError('')
    setVersion(next)
    setRevision(n => n + 1)
  }
  if (error) return <Empty description={error}><Button onClick={() => load(0)}>重新加载</Button></Empty>
  if (!report) return <Spin />
  const latest = report.versions[0]
  const same = latest?.digest === report.digest
  const selected = report.versions.find(v => v.version === version)
  const query = new URLSearchParams({ day, products })
  if (version) query.set('version', String(version))
  async function save() {
    if (!report || saving) return
    setSaving(true)
    try {
      const res = await archiveDailyReport({ day, products, digest: report.digest, expected_version: latest?.version ?? 0, reason: reason.trim() })
      if (res.code !== 200 || !res.data) {
        message.error(res.message || '归档失败，请刷新后重试')
        return
      }
      message.success('已归档 V' + res.data.version)
      setConfirm(false)
      load(res.data.version ?? 0)
    } catch { message.error('归档结果未知，请刷新核对') }
    finally { setSaving(false) }
  }
  return <Space orientation="vertical" size={16} style={{ width: '100%', display: 'flex' }}>
    <Space wrap>
      <Select aria-label="日报版本" value={version} style={{ width: 245 }} onChange={load} options={[
        { value: 0, label: '实时数据' },
        ...report.versions.map(v => ({ value: v.version, label: 'V' + v.version + ' · ' + v.author + ' · ' + stamp(v.created_at) })),
      ]} />
      {selected ? <Tag color="success">归档 V{version} · {selected.reason}</Tag> :
        <Tag color={same ? 'success' : 'processing'}>{same ? '已归档 V' + latest.version : latest ? '较 V' + latest.version + ' 有变化' : '未归档'}</Tag>}
      <Button onClick={() => load(version)}>刷新</Button>
      {canOperate && !version && <Button type="primary" disabled={same || dayjs(day).isAfter(dayjs(), 'day')}
        onClick={() => { setReason(''); setConfirm(true) }}>{latest ? '修订归档' : '确认归档'}</Button>}
      {canExport && ['xlsx', 'pdf'].map(format => <Button key={format}
        href={'/api/v1/production/daily-reports/export?' + query + '&format=' + format}>导出 {format === 'xlsx' ? 'Excel' : 'PDF'}</Button>)}
    </Space>
    <Contents report={report} />
    <Modal title={latest ? '修订归档' : '确认归档'} open={confirm} confirmLoading={saving}
      onCancel={() => { if (!saving) setConfirm(false) }} onOk={save} okText="确认归档"
      okButtonProps={{ disabled: !!latest && !reason.trim() }}>
      <Typography.Paragraph>{day} · {report.content.items.map(i => i.name).join('、')} · 保存为 V{(latest?.version ?? 0) + 1}</Typography.Paragraph>
      <Typography.Paragraph>待核对 {report.content.items.reduce((sum, i) => sum + i.pending.length, 0)} 项。归档后保留当前内容和操作人，后续修改另存版本。</Typography.Paragraph>
      <Input.TextArea value={reason} placeholder={latest ? '修订原因（必填）' : '归档备注（选填）'} maxLength={255}
        onChange={e => setReason(e.target.value)} />
    </Modal>
  </Space>
}

export default function ProductionDailyReportPage() {
  return <Suspense fallback={<Spin />}><ReportRoute /></Suspense>
}

function ReportRoute() {
  const target = useSearchParams()
  const day = target.get('day') ?? ''
  const product = target.get('product') ?? ''
  return <DailyPage initialDay={day} initialProduct={product} />
}

function DailyPage({ initialDay, initialProduct }: { initialDay: string; initialProduct: string }) {
  const user = useAuthStore(s => s.user)
  const { canQuery } = useProductionPermissions(PRODUCTION_PAGE_KEYS.anomalies)
  const fields = useViewFields()
  const [day, setDay] = useState(() => view.date.read(fields?.get('day') ?? initialDay) ?? dayjs().format('YYYY-MM-DD'))
  const [selectedWorkshop, setWorkshop] = useState(fields?.get('workshop') ?? '')
  const [selection, setProduct] = useState(fields?.get('product') ?? initialProduct)
  const allowed = PRODUCTION_SCHEDULING_SECTIONS.filter(p => hasProductionAnomalyProduct(user, p.key) && getOverviewProductStages(user, p.key).fermentation)
  const workshop = allowed.some(p => workshops[p.key] === selectedWorkshop) ? selectedWorkshop : ''
  const choices = allowed.filter(p => !workshop || workshops[p.key] === workshop)
  const product = choices.some(p => p.key === selection) ? selection : ''
  useSaveField('day', day)
  useSaveField('workshop', workshop || undefined)
  useSaveField('product', product || undefined)
  const products = choices.filter(p => !product || p.key === product).map(p => p.key).sort().join(',')
  if (!canQuery || !allowed.length) return <Empty description="暂无可查看的生产日报，请核对历史记录及产品发酵权限" />
  return <div className="p-6"><Card title="生产日报">
    <Space wrap style={{ marginBottom: 16 }}>
      <Button onClick={() => setDay(dayjs(day).subtract(1, 'day').format('YYYY-MM-DD'))}>前一天</Button>
      <DatePicker allowClear={false} value={dayjs(day)} onChange={d => d && setDay(d.format('YYYY-MM-DD'))} />
      <Button onClick={() => setDay(dayjs(day).add(1, 'day').format('YYYY-MM-DD'))}>后一天</Button>
      <Button onClick={() => setDay(dayjs().format('YYYY-MM-DD'))}>今天</Button>
      <Select aria-label="车间" style={{ width: 135 }} value={workshop} onChange={v => { setWorkshop(v); setProduct('') }}
        options={[{ value: '', label: '全部车间' }, ...Array.from(new Set(allowed.map(p => workshops[p.key]))).sort().map(value => ({ value, label: value }))]} />
      <Select aria-label="产品" style={{ width: 155 }} value={product} onChange={setProduct}
        options={[{ value: '', label: '全部产品' }, ...choices.map(p => ({ value: p.key, label: p.label }))]} />
    </Space>
    {products && <ReportView key={day + products} day={day} products={products} />}
  </Card></div>
}
