'use client'

import { authorizePageExport } from '@/actions/page-export'
import { useViewState, view, useSaveField } from '@/components/shared/PageViewState'
import { Suspense, useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { useAuthStore } from '@/stores/auth'
import {
  Table, Button, Space, Input, Select, Modal, Form, InputNumber,
  Tag, Card, Row, Col, Statistic, Typography, DatePicker, App, theme,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  PlusOutlined, SearchOutlined, EditOutlined, DeleteOutlined,
  ExperimentOutlined, PieChartOutlined, BarChartOutlined,
  ClockCircleOutlined, CheckCircleOutlined, SettingOutlined,
  DownloadOutlined,
} from '@ant-design/icons'
import {
  getFermentationRecords, getFa450BatchActuals, getFa450WorkbookSnapshot, createFermentationRecord,
  updateFermentationRecord, deleteFermentationRecord,
} from '@/actions/fermentation'
import type { FermentationRecord, FermentationCreate } from '@/types/fermentation'
import { FERMENTATION_STATUS_OPTIONS } from '@/types/fermentation'
import dayjs from 'dayjs'
import * as XLSX from 'xlsx'
import { hasProductionAnomalyProduct, PRODUCTION_PAGE_KEYS, useProductionPermissions } from '@/components/production/useProductionPermissions'
import BatchProfileButton from '@/components/production/BatchProfileButton'
import FaInsightLink from '@/components/production/FaInsightLink'
import BatchEventsButton from '@/components/production/BatchEventsButton'
import Fa450DataDetails from '@/components/production/Fa450DataDetails'
import Fa450SourceControls from '@/components/production/Fa450SourceControls'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { mergeFa450Batches, type Fa450Batch } from '@/lib/fa-450-details'
import { fa450Review, indexFa450Rows, withFa450SourceBatches, type Fa450Snapshot } from '@/lib/fa450-source'

const { Text, Title } = Typography

const PRODUCT_NAME = 'L-苯丙氨酸'

function getProductionPeriod() {
  const now = new Date()
  const day = now.getDate()
  const year = now.getFullYear()
  const month = now.getMonth()
  let start: Date, end: Date
  if (day >= 27) {
    start = new Date(year, month, 27)
    end = new Date(year, month + 1, 26)
  } else {
    start = new Date(year, month - 1, 27)
    end = new Date(year, month, 26)
  }
  const fmt = (d: Date) => `${d.getMonth() + 1}月${d.getDate()}日`
  const prodMonth = end.getMonth() + 1
  return { start, end, label: `${prodMonth}月计划周期（${fmt(start)}-${fmt(end)}）` }
}

const getStatusColor = (status: string) => {
  const o = FERMENTATION_STATUS_OPTIONS.find(x => x.value === status)
  return o?.color || 'default'
}
const getStatusLabel = (status: string) => {
  const o = FERMENTATION_STATUS_OPTIONS.find(x => x.value === status)
  return o?.label || status
}

export default function PhenylalaninePage() {
  return <Suspense><BatchPage /></Suspense>
}

function BatchPage() {
  const batch = useSearchParams()?.get('batch')?.trim().slice(0, 64) ?? ''
  return <BatchList initialBatch={batch} />
}

function BatchList({ initialBatch }: { initialBatch: string }) {
  const { token } = theme.useToken()
  const canHistory = hasProductionAnomalyProduct(useAuthStore(state => state.user), 'FA')
  const [reviewOnly, setReviewOnly] = useViewState<boolean>('review', false, view.flag)
  const [deepLink, setDeepLink] = useState(initialBatch)
  useSaveField('batch', deepLink || undefined, true)
  const { message, modal } = App.useApp()
  const { canOperate, canDelete, canExport, canSync } = useProductionPermissions(PRODUCTION_PAGE_KEYS.workshop103Phenylalanine)
  const [form] = Form.useForm()
  const [editForm] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [records, setRecords] = useState<FermentationRecord[]>([])
  const [actuals, setActuals] = useState<NonNullable<Fa450Batch['actual']>[]>([])
  const [actualsFailed, setActualsFailed] = useState(false)
  const [detailId, setDetailId] = useState<string>()
  const [snapshot, setSnapshot] = useState<Fa450Snapshot | null>(null)
  const [sourceFailed, setSourceFailed] = useState(false)
  const [modalVisible, setModalVisible] = useState(false)
  const [editing, setEditing] = useState<FermentationRecord | null>(null)
  const [searchText, setSearchText] = useViewState<string>('search', initialBatch, view.text)
  const [statusFilter, setStatusFilter] = useViewState<string | undefined>('status', undefined, view.text)
  const [fermenterFilter, setFermenterFilter] = useViewState<string | undefined>('fermenter', undefined, view.text)
  const [page, setPage] = useViewState<number>('page', 1, view.page)
  const [pageSize, setPageSize] = useViewState<number>('size', 20, view.size)
  const [editingStatusId, setEditingStatusId] = useState<string | null>(null)

  // 月度计划值（页面手动设置，localStorage 持久化）
  const [planTotalBatches, setPlanTotalBatches] = useState<number>(() => {
    if (typeof window === 'undefined') return 0
    return Number(localStorage.getItem('phenylalanine_plan_batches') || 0)
  })
  const [planYield, setPlanYield] = useState<number>(() => {
    if (typeof window === 'undefined') return 0
    return Number(localStorage.getItem('phenylalanine_plan_yield') || 0)
  })
  const [planModalVisible, setPlanModalVisible] = useState(false)
  const [planForm] = Form.useForm()


  const sourceIndex = useMemo(() => indexFa450Rows(snapshot?.rows), [snapshot?.rows])
  const baseBatches = useMemo(() => mergeFa450Batches(records, actuals), [records, actuals])
  const batches = useMemo(() => withFa450SourceBatches(baseBatches, sourceIndex, snapshot?.links ?? {}), [baseBatches, sourceIndex, snapshot?.links])
  const reviews = useMemo(() => new Map(batches.map(row =>
    [row.id, fa450Review(row, sourceIndex.get(row.sourceBatch ?? '') ?? [])],
  )), [batches, sourceIndex])
  const pending = batches.filter(row => reviews.get(row.id)?.issue).length
  const matches = deepLink ? batches.filter(row => row.batch_no === deepLink) : []
  const detailRow = matches.length === 1 ? matches[0] : batches.find(row => row.id === detailId) ?? null
  const period = getProductionPeriod()
  const periodStart = dayjs(period.start).format('YYYY-MM-DD')
  const periodEnd = dayjs(period.end).format('YYYY-MM-DD')
  const inProgress = batches.filter(row => row.status === 'in_progress').length
  const completedBatches = baseBatches.filter(row => row.status === 'completed'
    && row.discharge_date && row.discharge_date >= periodStart && row.discharge_date <= periodEnd)
  const completed = completedBatches.length
  const totalYield = completedBatches.reduce((sum, row) => sum + (row.tank_yield ?? 0), 0)
  const completionRate = planYield > 0 ? Number(((totalYield / planYield) * 100).toFixed(2)) : 0

  const load = async () => {
    setLoading(true)
    const [recordsResult, actualsResult] = await Promise.allSettled([
      getFermentationRecords({ page: 1, page_size: 200, product_name: PRODUCT_NAME }),
      getFa450BatchActuals(),
    ])
    if (recordsResult.status === 'fulfilled' && recordsResult.value.code === 200) {
      setRecords(recordsResult.value.data)
    } else {
      message.error('发酵记录加载失败')
    }
    if (actualsResult.status === 'fulfilled' && actualsResult.value.code === 200) {
      setActuals(actualsResult.value.data)
      setActualsFailed(false)
    } else {
      setActualsFailed(true)
    }
    setLoading(false)
  }

   
   
   
  async function loadSource() {
    try {
      const result = await getFa450WorkbookSnapshot()
      if (result.code === 200 && result.data) {
        setSnapshot(result.data)
        setSourceFailed(false)
        return
      }
    } catch {
      setSourceFailed(true)
      return
    }
    setSourceFailed(true)
  }

  useEffect(() => { load(); void loadSource() }, []) // eslint-disable-line react-hooks/set-state-in-effect, react-hooks/exhaustive-deps

  const FERMENTER_OPTIONS = ['302A', '303A', '304A']
  // 正在运行中的发酵罐（不能被新记录选用）
  const busyFementers = new Set(records.filter(r => r.status === 'in_progress').map(r => r.fermenter))
  const filtered = batches.filter(r => {
    if (reviewOnly && !reviews.get(r.id)?.issue) return false
    if (statusFilter && r.status !== statusFilter) return false
    if (fermenterFilter && r.fermenter !== fermenterFilter && r.actual?.discharge_tank !== fermenterFilter && reviews.get(r.id)?.tank !== fermenterFilter) return false
    if (searchText && ![r.batch_no, r.sourceBatch].some(value => value?.toLowerCase().includes(searchText.trim().toLowerCase()))) return false
    return true
  })
  const paginated = filtered.slice((page - 1) * pageSize, page * pageSize)

  const handleAdd = () => {
    if (!canOperate) return
    setEditing(null); form.resetFields(); setModalVisible(true)
  }
  const handleEdit = (r: FermentationRecord) => {
    if (!canOperate) return
    setEditing(r); editForm.setFieldsValue({ ...r, entry_date: r.entry_date ? dayjs(r.entry_date) : null, discharge_date: r.discharge_date ? dayjs(r.discharge_date) : null }); setModalVisible(true)
  }

  const handleDelete = (id: string) => {
    if (!canDelete) return
    modal.confirm({
      title: '确认删除', content: '确定删除此发酵记录？',
      onOk: async () => {
        const res = await deleteFermentationRecord(id)
        if (res.code === 200) { message.success('已删除'); load() }
        else message.error(res.message || '删除失败')
      },
    })
  }

  const handleSubmit = async () => {
    if (!canOperate) return
    try {
      const values = editing ? await editForm.validateFields() : await form.validateFields()
      // 只取表单字段，避免 ...values 把 id/created_at 等多余字段带进去
      const data = {
        batch_no: values.batch_no,
        fermenter: values.fermenter,
        entry_date: values.entry_date?.format?.('YYYY-MM-DD') || values.entry_date,
        discharge_date: values.discharge_date?.format?.('YYYY-MM-DD') || values.discharge_date || null,
        tank_yield: values.tank_yield ?? null,
        status: values.status || 'in_progress',
        remarks: values.remarks || null,
        attachment: values.attachment || null,
      }
      if (editing) {
        const res = await updateFermentationRecord(editing.id, data)
        if (res.code === 200) { message.success('已更新'); setModalVisible(false); setPage(1); setSearchText(''); setStatusFilter(undefined); setFermenterFilter(undefined); load() }
        else message.error(res.message || '更新失败')
      } else {
        const res = await createFermentationRecord({ ...data, product_name: 'L-苯丙氨酸' } as FermentationCreate)
        if (res.code === 200) { message.success('已创建'); setModalVisible(false); form.resetFields(); setPage(1); setSearchText(''); setStatusFilter(undefined); setFermenterFilter(undefined); load() }
        else message.error(res.message || '创建失败')
      }
    } catch { message.error('请检查表单填写是否完整') }
  }

  const handleStatusChange = async (id: string, status: string) => {
    if (!canOperate) return
    const res = await updateFermentationRecord(id, { status })
    if (res.code === 200) {
      setRecords(prev => prev.map(r => r.id === id ? { ...r, status } : r))
      message.success('状态已更新')
    } else message.error(res.message || '更新失败')
  }

  const handlePlanSave = async () => {
    if (!canOperate) return
    try {
      const values = await planForm.validateFields()
      setPlanTotalBatches(values.batches || 0)
      setPlanYield(values.yield || 0)
      localStorage.setItem('phenylalanine_plan_batches', String(values.batches || 0))
      localStorage.setItem('phenylalanine_plan_yield', String(values.yield || 0))
      setPlanModalVisible(false)
      message.success('月度计划已保存')
    } catch { /* validation */ }
  }

  const columns: ColumnsType<Fa450Batch> = [
    { title: '批号', dataIndex: 'batch_no', key: 'batch_no', width: 100, fixed: 'left', render: (value: string, row) => (
      <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => { setDeepLink(''); setDetailId(row.id) }}>{value}</Button>
    ) },
    { title: '排产放罐', key: 'tank', width: 90, render: (_, row) => row.actual?.discharge_tank || '—' },
    { title: '实绩罐号', key: 'actualTank', width: 120, render: (_, row) => {
      const tank = reviews.get(row.id)?.tank
      return <Space orientation="vertical" size={0}>
        {row.fermenter && <span>{row.fermenter}（台账）</span>}
        {tank ? <span>{tank}（飞书）</span> : !row.fermenter && '—'}
      </Space>
    } },
    { title: '进罐日期', dataIndex: 'entry_date', key: 'entry_date', width: 90, render: (d: string) => d || '-' },
    { title: '放罐日期', dataIndex: 'discharge_date', key: 'discharge_date', width: 90, render: (d: string) => d || '-' },
    { title: '罐产（kg）', dataIndex: 'tank_yield', key: 'tank_yield', width: 102, render: (v: number | null) => v ?? '—' },
    { title: '状态', dataIndex: 'status', key: 'status', width: 80, render: (_: unknown, row) => {
      const record = row.record
      if (!record) return row.status === 'completed' ? <Tag color="success">已放罐</Tag> : '—'
      return editingStatusId === record.id ? (
        <Select
          size="small" autoFocus defaultOpen
          value={record.status}
          style={{ width: '100%' }}
          options={FERMENTATION_STATUS_OPTIONS.map(o => ({ value: o.value, label: o.label }))}
          onChange={(val) => { handleStatusChange(record.id, val); setEditingStatusId(null) }}
          onBlur={() => setEditingStatusId(null)}
        />
      ) : (
        <Tag color={getStatusColor(record.status)} style={{ cursor: canOperate ? 'pointer' : 'default' }}
          onClick={canOperate ? () => setEditingStatusId(record.id) : undefined}>
          {getStatusLabel(record.status)}
        </Tag>
      )
    } },
    { title: '数据核对', key: 'review', width: 140, render: (_, row) => {
      const review = reviews.get(row.id)
      if (review?.issue) return <Text type="warning">待核对 · {review.issue}</Text>
      if (!row.sourceBatch) return <Text type="secondary">{sourceFailed ? '读取失败' : snapshot?.version ? '未关联飞书' : snapshot?.url ? '待同步' : '飞书未配置'}</Text>
      return review?.tank && row.actual ? <Tag color="success">罐号一致</Tag> : '待对照'
    } },
    { title: '备注', dataIndex: 'remarks', key: 'remarks', width: 100, ellipsis: true, render: (v: string|null) => v || '-' },
    { title: '附件', dataIndex: 'attachment', key: 'attachment', width: 60, render: (v: string|null) => v ? <a href={v} target="_blank">查看</a> : '-' },
    {
      title: '操作', key: 'action', width: 150, fixed: 'right',
      render: (_, row) => {
        const r = row.record
        if (!r) return <Text type="secondary">{row.actual ? '看板实绩' : '飞书实绩'}</Text>
        return <Space size="small">
          <BatchEventsButton batchId={r.id} batchLabel={`${r.fermenter}-${r.batch_no}`} status={r.status} /> 
          <BatchProfileButton batchNo={r.batch_no} />
          {canOperate && <Button type="link" size="small" icon={<EditOutlined />} onClick={() => handleEdit(r)}>编辑</Button>}
          {canDelete && <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(r.id)}>删除</Button>}
        </Space>
      },
    },
  ]

  return (
    <div className="p-6">
      <div className="mb-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Title level={4} style={{ margin: 0 }}><ExperimentOutlined className="mr-2" />L-苯丙氨酸发酵批次</Title>
          <Space wrap>
          <FaInsightLink />
          {canHistory && <Link href={'/production/anomalies?' + new URLSearchParams({
            product: 'FA', ...(fermenterFilter ? { tank: fermenterFilter } : { all: '1' }),
          })}>历史记录与产量趋势</Link>}
          <Fa450SourceControls managed snapshot={snapshot} canSync={canSync} onChange={value => {
            setSnapshot(value); setSourceFailed(false); setPage(1)
          }} />
          {canOperate && <Button size="small" icon={<SettingOutlined />} onClick={() => { planForm.setFieldsValue({ batches: planTotalBatches, yield: planYield }); setPlanModalVisible(true) }}>月度计划</Button>}
          </Space>
        </div>
        <Text type="secondary">{period.label}</Text>
      </div>

      <Row gutter={16} className="mb-6">
        <Col xs={12} md={8} xl={4}><Card size="small"><Statistic title="计划总批次（批）" value={planTotalBatches} prefix={<BarChartOutlined />} styles={{ content: { color: token.colorPrimary } }} /></Card></Col>
        <Col xs={12} md={8} xl={5}><Card size="small"><Statistic title="计划产量（kg）" value={planYield} prefix={<PieChartOutlined />} styles={{ content: { color: token.colorInfo } }} /></Card></Col>
        <Col xs={12} md={8} xl={3}><Card size="small"><Statistic title="发酵中（批）" value={inProgress} prefix={<ClockCircleOutlined />} styles={{ content: { color: token.colorWarning } }} /></Card></Col>
        <Col xs={12} md={8} xl={3}><Card size="small"><Statistic title="本期已完成（批）" value={completed} prefix={<CheckCircleOutlined />} styles={{ content: { color: token.colorSuccess } }} /></Card></Col>
        <Col xs={12} md={8} xl={5}><Card size="small"><Statistic title="本期罐产（kg）" value={totalYield.toFixed(2)} precision={2} prefix={<CheckCircleOutlined />} styles={{ content: { color: '#722ed1' } }} /></Card></Col>
        <Col xs={12} md={8} xl={4}><Card size="small"><Statistic title="完成率" value={completionRate} prefix={<BarChartOutlined />} styles={{ content: { color: completed > 0 ? token.colorSuccess : token.colorTextSecondary } }} suffix="%" /></Card></Col>
      </Row>

      <Card
        size="small"
        title="发酵记录列表"
        extra={<Space>{canExport && <Button icon={<DownloadOutlined />} onClick={async () => {
          if (!await authorizePageExport(PRODUCTION_PAGE_KEYS.workshop103Phenylalanine)) return
          const headers = ['批号', '发酵罐', '排产放罐罐号', '飞书实绩罐号', '核对问题', '进罐日期', '放罐日期', '罐产', '状态', '备注']
          const rows = filtered.map(r => [r.batch_no, r.fermenter || '', r.actual?.discharge_tank || '', reviews.get(r.id)?.tank || '', reviews.get(r.id)?.issue || '', r.entry_date || '', r.discharge_date || '', r.tank_yield ?? '', r.status ? getStatusLabel(r.status) : '', r.remarks || ''])
          const sheet = XLSX.utils.aoa_to_sheet([headers, ...rows])
          const wb = XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb, sheet, '发酵记录')
          XLSX.writeFile(wb, `L-苯丙氨酸_发酵记录_${new Date().toISOString().slice(0, 10)}.xlsx`)
          message.success('导出成功')
        }}>导出Excel</Button>}{canOperate && <Button type="primary" icon={<PlusOutlined />} onClick={handleAdd}>新建发酵记录</Button>}</Space>}
      >
        <Space wrap className="mb-4">
          <Button size="small" type={reviewOnly ? 'default' : 'primary'} onClick={() => { setReviewOnly(false); setPage(1) }}>全部批次 {batches.length}</Button>
          <Button size="small" type={reviewOnly ? 'primary' : 'default'} onClick={() => { setReviewOnly(true); setPage(1) }}>待核对 {pending}</Button>
          <Input style={{ width: 190 }} placeholder="搜索批号或飞书罐批" prefix={<SearchOutlined />} value={searchText} onChange={e => { setSearchText(e.target.value); setDeepLink(''); setPage(1) }} allowClear />
          <Select aria-label="批次状态" placeholder="状态" allowClear value={statusFilter} onChange={v => { setStatusFilter(v); setPage(1) }} style={{ width: 126 }} options={FERMENTATION_STATUS_OPTIONS.map(o => ({ value: o.value, label: o.label }))} />
          <Select aria-label="发酵罐" placeholder="罐号" allowClear value={fermenterFilter} onChange={v => { setFermenterFilter(v); setPage(1) }} style={{ width: 115 }} options={FERMENTER_OPTIONS.map(f => ({ value: f, label: f }))} />
        </Space>
        {actualsFailed && <PlatformNotice type="warning" title="生产看板实绩加载失败" showRulesLink={false} action={<Button size="small" onClick={load}>重试</Button>} />}
        {sourceFailed && <PlatformNotice type="warning" title="450 飞书快照加载失败" showRulesLink={false} action={<Button size="small" onClick={loadSource}>重试</Button>} />}
        <Table size="small" columns={columns} dataSource={paginated} rowKey="id" loading={loading} scroll={{ x: 1140 }}
          locale={{ emptyText: batches.length ? '未找到符合条件的批次' : '暂无发酵批次' }}
          pagination={{ current: page, pageSize, total: filtered.length, showSizeChanger: true, showQuickJumper: true, showTotal: (t: number) => `共 ${t} 条`, onChange: (p, ps) => { setPage(p); setPageSize(ps) } }}
        />
      </Card>

      <Fa450DataDetails
        row={detailRow}
        onClose={() => { setDetailId(undefined); setDeepLink('') }}
        snapshot={snapshot}
        rows={detailRow?.sourceBatch ? sourceIndex.get(detailRow.sourceBatch) ?? [] : []}
        sourceBatches={[...sourceIndex.keys()].sort((a, b) => a.localeCompare(b, 'zh-CN', { numeric: true }))}
        canLink={canOperate}
        onSnapshot={setSnapshot}
      />

      <Modal title={editing ? '编辑发酵记录' : '新建发酵记录'} open={modalVisible && canOperate} onOk={canOperate ? handleSubmit : undefined} onCancel={() => setModalVisible(false)} width={720} okText="确认" cancelText="取消">
        <Form form={editing ? editForm : form} layout="vertical">
          <Row gutter={16}>
            <Col span={8}><Form.Item name="batch_no" label="批号" rules={[{ required: true }]}><Input placeholder="批号" /></Form.Item></Col>
            <Col span={8}><Form.Item name="fermenter" label="发酵罐" rules={[{ required: true, message: '请选择发酵罐' }]}><Select placeholder="选择发酵罐" options={FERMENTER_OPTIONS.map(f => ({ value: f, label: f, disabled: !editing && busyFementers.has(f) }))} /></Form.Item></Col>
            <Col span={8}><Form.Item name="status" label="状态" initialValue="in_progress"><Select options={FERMENTATION_STATUS_OPTIONS.map(o => ({ value: o.value, label: o.label }))} /></Form.Item></Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="entry_date" label="进罐日期" rules={[{ required: true }]}><DatePicker style={{ width: '100%' }} /></Form.Item></Col>
            <Col span={12}><Form.Item name="discharge_date" label="放罐日期"><DatePicker style={{ width: '100%' }} /></Form.Item></Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}><Form.Item name="tank_yield" label="罐产"><InputNumber style={{ width: '100%' }} placeholder="罐产" /></Form.Item></Col>
            <Col span={16}><Form.Item name="attachment" label="附件"><Input placeholder="附件链接" /></Form.Item></Col>
          </Row>
          <Form.Item name="remarks" label="备注"><Input.TextArea rows={2} placeholder="备注" /></Form.Item>
        </Form>
      </Modal>

      <Modal title="月度生产计划" open={planModalVisible && canOperate} onOk={canOperate ? handlePlanSave : undefined} onCancel={() => setPlanModalVisible(false)} width={360} okText="保存" cancelText="取消">
        <Form form={planForm} layout="vertical">
          <Form.Item name="batches" label="计划总批次（批）" rules={[{ required: true, message: '请输入计划批次' }]}>
            <InputNumber style={{ width: '100%' }} min={0} placeholder="本月计划生产批次总数" />
          </Form.Item>
          <Form.Item name="yield" label="计划产量（kg）" rules={[{ required: true, message: '请输入计划产量' }]}>
            <InputNumber style={{ width: '100%' }} min={0} placeholder="本月计划总产量" />
          </Form.Item>
        </Form>
      </Modal>


    </div>
  )
}
