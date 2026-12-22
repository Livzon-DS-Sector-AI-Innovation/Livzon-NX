'use client'

import { useViewState, view } from '@/components/shared/PageViewState'
import { BatchWorkshopField } from './BatchWorkshopField'

import { useCallback, useEffect, useRef, useState } from 'react'
import { authorizePageExport } from '@/actions/page-export'
import { csvCell } from '@/lib/csv-cell'
import {
  Table,
  Button,
  Space,
  Input,
  Select,
  Modal,
  Form,
  InputNumber,
  Tag,
  Card,
  Row,
  Col,
  Statistic,
  Typography,
  Tooltip,
  App,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  PlusOutlined,
  SearchOutlined,
  EditOutlined,
  DeleteOutlined,
  DownloadOutlined,
  ExperimentOutlined,
  PieChartOutlined,
  BarChartOutlined,
  ClockCircleOutlined,
  CheckCircleOutlined,
} from '@ant-design/icons'
import { getBatches, createBatch, updateBatch, deleteBatch } from '@/actions/production'
import type { Batch, BatchFormData, BatchStatus } from '@/types/production'
import { BatchStatus as BatchStatusEnum, BATCH_STATUS_OPTIONS } from '@/types/production'
import {
  PRODUCTION_PAGE_KEYS,
  useProductionPermissions,
  type ProductionPageKey,
} from './useProductionPermissions'

const { Text, Title } = Typography

function getProductionPeriodLabel(): string {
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
  return `${prodMonth}月生产批次数据查看与管理（${fmt(start)}-${fmt(end)}）`
}

const getStatusColor = (status: BatchStatus) => {
  const option = BATCH_STATUS_OPTIONS.find((o) => o.value === status)
  return option?.color || 'default'
}

const getStatusLabel = (status: BatchStatus) => {
  const option = BATCH_STATUS_OPTIONS.find((o) => o.value === status)
  return option?.label || status
}

const exportBatchesToCsv = (batches: Batch[], workshopName: string) => {
  const headers = ['批次号', '产品编码', '产品名称', '规格', '计划数量', '实际产出', '投入数量', '状态', '生产线', '开始时间', '结束时间']
  const rows = batches.map(b => [
    b.batch_no, b.product_code, b.product_name || '', b.specification || '',
    b.planned_qty ?? '', b.actual_qty ?? '', b.input_qty ?? '',
    getStatusLabel(b.status), b.production_line || '',
    b.start_time ? new Date(b.start_time).toLocaleString('zh-CN') : '',
    b.end_time ? new Date(b.end_time).toLocaleString('zh-CN') : '',
  ])

  const csvContent = [headers, ...rows]
    .map(row => row.map(csvCell).join(','))
    .join('\n')

  const BOM = '﻿'
  const blob = new Blob([BOM + csvContent], { type: 'text/csv;charset=utf-8;' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `${workshopName}_批次数据_${new Date().toISOString().slice(0, 10)}.csv`
  link.click()
  URL.revokeObjectURL(link.href)
}

interface WorkshopDataViewProps {
  workshopName: string
  pageKey?: ProductionPageKey
  readOnly?: boolean
}

export default function WorkshopDataView({ workshopName, pageKey, readOnly }: WorkshopDataViewProps) {
  const { message, modal } = App.useApp()
  const permissions = useProductionPermissions(pageKey || PRODUCTION_PAGE_KEYS.overview)
  const canOperate = !readOnly && permissions.canOperate
  const canDelete = !readOnly && permissions.canDelete
  const workshopCode = pageKey?.startsWith('production:batches:workshop-')
    ? pageKey.slice('production:batches:workshop-'.length).split(':')[0] : undefined
  const canExport = permissions.canExport
  const [form] = Form.useForm()
  const [editForm] = Form.useForm()
  const scopeKey = JSON.stringify([pageKey, permissions.authorizationKey])
  const [result, setResult] = useState<{ scopeKey: string; rows: Batch[] }>()
  const batches = permissions.canQuery && result?.scopeKey === scopeKey ? result.rows : []
  const loading = permissions.canQuery && result?.scopeKey !== scopeKey
  const [modalVisible, setModalVisible] = useState(false)
  const [editingBatch, setEditingBatch] = useState<Batch | null>(null)
  const [searchText, setSearchText] = useViewState<string>('search', '', view.text)
  const [statusFilter, setStatusFilter] = useViewState<BatchStatus | undefined>('status', undefined, view.choice(BATCH_STATUS_OPTIONS.map(item => item.value)))
  const [exportLoading, setExportLoading] = useState(false)
  const [page, setPage] = useViewState<number>('page', 1, view.page)
  const [pageSize, setPageSize] = useViewState<number>('size', 20, view.size)

  const stats = {
    total: batches.length,
    targetYield: batches.reduce((sum, b) => sum + (b.planned_qty || 0), 0),
    inProgress: batches.filter(b => b.status === BatchStatusEnum.IN_PROGRESS).length,
    completed: batches.filter(b => b.status === BatchStatusEnum.COMPLETED).length,
    totalYield: batches
      .filter(b => b.status === BatchStatusEnum.COMPLETED)
      .reduce((sum, b) => sum + (b.actual_qty || 0), 0),
    draft: batches.filter(b => b.status === BatchStatusEnum.DRAFT).length,
  }

  const requestId = useRef(0)
  const loadBatches = useCallback(async () => {
    const id = ++requestId.current
    if (!permissions.canQuery) return
    try {
      const rows: Batch[] = []
      for (let current = 1; ; current++) {
        const response = await getBatches({ page: current, page_size: 200 })
        if (id !== requestId.current) return
        if (response.code !== 200 || !Array.isArray(response.data)) throw new Error('加载失败')
        rows.push(...response.data)
        if (!response.data.length || rows.length >= (response.meta?.total ?? rows.length)) break
      }
      setResult({ scopeKey, rows: workshopCode ? rows.filter(row => row.workshop_code === workshopCode) : rows })
    } catch {
      if (id !== requestId.current) return
      setResult({ scopeKey, rows: [] })
      message.error('加载批次数据失败')
    }
  }, [message, permissions.canQuery, scopeKey, workshopCode])

  useEffect(() => {
    void loadBatches()
    return () => { requestId.current++ }
  }, [loadBatches])

  const filtered = batches.filter(b => {
    if (statusFilter && b.status !== statusFilter) return false
    if (searchText && !b.batch_no.toLowerCase().includes(searchText.toLowerCase())) return false
    return true
  })

  const paginated = filtered.slice((page - 1) * pageSize, page * pageSize)

  const handleAdd = () => {
    if (!canOperate) return
    setEditingBatch(null)
    form.resetFields()
    setModalVisible(true)
  }

  const handleEdit = (record: Batch) => {
    if (!canOperate) return
    setEditingBatch(record)
    editForm.setFieldsValue(record)
    setModalVisible(true)
  }

  const handleDelete = async (id: string) => {
    if (!canDelete) return
    modal.confirm({
      title: '确认删除',
      content: '确定要删除这个批次吗？',
      onOk: async () => {
        try {
          const response = await deleteBatch(id)
          if (response.code === 200) {
            message.success('删除成功')
            loadBatches()
          } else {
            message.error(response.message || '删除失败')
          }
        } catch {
          message.error('删除失败')
        }
      },
    })
  }

  const handleSubmit = async () => {
    if (!canOperate) return
    try {
      const values = editingBatch
        ? await editForm.validateFields()
        : await form.validateFields()

      if (editingBatch) {
        const response = await updateBatch(editingBatch.id, values)
        if (response.code === 200) {
          message.success('更新成功')
          setModalVisible(false)
          loadBatches()
        } else {
          message.error(response.message || '更新失败')
        }
      } else {
        const response = await createBatch(values as BatchFormData)
        if (response.code === 200) {
          message.success('创建成功')
          setModalVisible(false)
          form.resetFields()
          loadBatches()
        } else {
          message.error(response.message || '创建失败')
        }
      }
    } catch (error) {
      console.error('表单验证失败:', error)
    }
  }

  const handleExport = async () => {
    if (!canExport) return
    setExportLoading(true)
    try {
      if (filtered.length > 0) {
        if (workshopCode && !await authorizePageExport(pageKey)) {
          message.error('未获得当前页面导出权限')
          return
        }
        exportBatchesToCsv(filtered, workshopName)
        message.success(`已导出 ${filtered.length} 条批次数据`)
      } else {
        message.warning('没有可导出的批次数据')
      }
    } catch {
      message.error('导出失败')
    } finally {
      setExportLoading(false)
    }
  }

  const columns: ColumnsType<Batch> = [
    { title: '批次号', dataIndex: 'batch_no', key: 'batch_no', width: 150, fixed: 'left' },
    { title: '产品编码', dataIndex: 'product_code', key: 'product_code', width: 120 },
    { title: '产品名称', dataIndex: 'product_name', key: 'product_name', width: 150, ellipsis: true },
    { title: '规格', dataIndex: 'specification', key: 'specification', width: 100 },
    { title: '计划数量', dataIndex: 'planned_qty', key: 'planned_qty', width: 100 },
    { title: '实际产出', dataIndex: 'actual_qty', key: 'actual_qty', width: 100 },
    { title: '投入数量', dataIndex: 'input_qty', key: 'input_qty', width: 100 },
    {
      title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (s: BatchStatus) => <Tag color={getStatusColor(s)}>{getStatusLabel(s)}</Tag>,
    },
    { title: '所属车间', dataIndex: 'workshop_code', key: 'workshop_code', width: 110, render: (code?: string | null) => code ? `${code}车间` : '待确认' },
    { title: '生产线', dataIndex: 'production_line', key: 'production_line', width: 100 },
    {
      title: '开始时间', dataIndex: 'start_time', key: 'start_time', width: 160,
      render: (t: string) => t ? new Date(t).toLocaleString('zh-CN') : '-',
    },
    {
      title: '结束时间', dataIndex: 'end_time', key: 'end_time', width: 160,
      render: (t: string) => t ? new Date(t).toLocaleString('zh-CN') : '-',
    },
    {
      title: '操作', key: 'action', width: 180, fixed: 'right',
      render: (_, record) => (
        <Space size="small">
          {canOperate && <Button type="link" size="small" icon={<EditOutlined />} onClick={() => handleEdit(record)}>编辑</Button>}
          {canDelete && <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(record.id)}>删除</Button>}
        </Space>
      ),
    },
  ]

  return (
    <div className="p-6">
      <div className="mb-6">
        <Title level={4} style={{ margin: 0 }}>
          <ExperimentOutlined className="mr-2" />
          {workshopName} - 批次数据
        </Title>
        <Text type="secondary">{getProductionPeriodLabel()}</Text>
      </div>

      <Row gutter={16} className="mb-6">
        <Col span={4}>
          <Card size="small"><Statistic title="总批次" value={stats.total} prefix={<BarChartOutlined />} styles={{ content: { color: '#1677ff' }}} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="计划产量" value={stats.targetYield} prefix={<PieChartOutlined />} styles={{ content: { color: '#13c2c2' }}} suffix="kg" /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="执行中" value={stats.inProgress} prefix={<ClockCircleOutlined />} styles={{ content: { color: '#faad14' }}} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="已完成" value={stats.completed} prefix={<CheckCircleOutlined />} styles={{ content: { color: '#52c41a' }}} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="总产量" value={stats.totalYield} prefix={<CheckCircleOutlined />} styles={{ content: { color: '#722ed1' }}} suffix="kg" /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="完成率" value={stats.total > 0 ? Math.round((stats.completed / stats.total) * 100) : 0} prefix={<BarChartOutlined />} styles={{ content: { color: stats.completed > 0 ? '#52c41a' : '#999' }}} suffix="%" /></Card>
        </Col>
      </Row>

      <Card
        title={`${workshopName} - 批次列表`}
        extra={
          <Space>
            {canExport && <Tooltip title="导出当前筛选结果"><Button icon={<DownloadOutlined />} onClick={handleExport} loading={exportLoading}>导出</Button></Tooltip>}
            {canOperate && <Button type="primary" icon={<PlusOutlined />} onClick={handleAdd}>新建批次</Button>}
          </Space>
        }
      >
        <Row gutter={16} className="mb-4">
          <Col span={6}>
            <Input placeholder="搜索批次号" prefix={<SearchOutlined />} value={searchText} onChange={(e) => { setSearchText(e.target.value); setPage(1) }} allowClear />
          </Col>
          <Col span={4}>
            <Select placeholder="状态筛选" allowClear value={statusFilter} onChange={(v) => { setStatusFilter(v); setPage(1) }} style={{ width: '100%' }}
              options={[
                { value: 'draft', label: '草稿' }, { value: 'released', label: '已下达' },
                { value: 'in_progress', label: '执行中' }, { value: 'completed', label: '已完成' }, { value: 'cancelled', label: '已取消' },
              ]}
            />
          </Col>
        </Row>

        <Table columns={columns} dataSource={paginated} rowKey="id" loading={loading} scroll={{ x: 1400 }}
          pagination={{
            current: page, pageSize, total: filtered.length, showSizeChanger: true, showQuickJumper: true,
            showTotal: (t: number) => `共 ${t} 条`,
            onChange: (p, ps) => { setPage(p); setPageSize(ps) },
          }}
        />
      </Card>

      <Modal title={editingBatch ? `编辑批次 - ${workshopName}` : `新建批次 - ${workshopName}`} open={modalVisible} onOk={canOperate ? handleSubmit : undefined} onCancel={() => setModalVisible(false)} width={600} okText="确认" cancelText="取消">
        <Form form={editingBatch ? editForm : form} layout="vertical" initialValues={editingBatch || { workshop_code: workshopCode }}>
          <Form.Item name="batch_no" label="批次号" rules={[{ required: true, message: '请输入批次号' }]}>
            <Input placeholder="请输入批次号" disabled={!!editingBatch} />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="product_code" label="产品编码" rules={[{ required: true, message: '请输入产品编码' }]}><Input placeholder="请输入产品编码" /></Form.Item></Col>
            <Col span={12}><Form.Item name="product_name" label="产品名称"><Input placeholder="请输入产品名称" /></Form.Item></Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="specification" label="规格"><Input placeholder="请输入规格" /></Form.Item></Col>
            <Col span={12}><Form.Item name="unit" label="单位"><Input placeholder="请输入单位" /></Form.Item></Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}><Form.Item name="planned_qty" label="计划数量"><InputNumber min={0} style={{ width: '100%' }} placeholder="计划数量" /></Form.Item></Col>
            <Col span={8}><Form.Item name="input_qty" label="投入数量"><InputNumber min={0} style={{ width: '100%' }} placeholder="投入数量" /></Form.Item></Col>
            <Col span={8}><Form.Item name="actual_qty" label="实际产出"><InputNumber min={0} style={{ width: '100%' }} placeholder="实际产出" /></Form.Item></Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="production_line" label="生产线"><Select placeholder="请选择生产线" allowClear><Select.Option value="A线">A线</Select.Option><Select.Option value="B线">B线</Select.Option><Select.Option value="C线">C线</Select.Option></Select></Form.Item></Col>
          </Row>
          <BatchWorkshopField pageKey={pageKey} />
          <Form.Item name="notes" label="备注"><Input.TextArea rows={3} placeholder="请输入备注" /></Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
