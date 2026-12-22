'use client'

import { useViewState, useViewFields, view } from '@/components/shared/PageViewState'
import { useState } from 'react'
import { Table, Space, Input, Select, Button, Descriptions, Tag } from 'antd'
import { EditOutlined, SearchOutlined, ToolOutlined, PlusOutlined, ImportOutlined, HistoryOutlined } from '@ant-design/icons'
import { Equipment, EquipmentStatus } from '@/types/equipment'
import { useEquipmentStore } from '@/stores/equipment'
import { linkPrimary, linkWarning } from '@/components/equipment/shared-styles'
import { EquipmentImportArchiveDrawer } from './EquipmentImportArchiveDrawer'
import { EquipmentImportModal } from './EquipmentImportModal'
import EquipmentProductionHistory from './EquipmentProductionHistory'
import { usePagePermissions } from '@/hooks/usePagePermissions'

const statusOptions: { label: EquipmentStatus; value: EquipmentStatus }[] = (
  ['在用', '备用', '维修中', '停用', '报废'] as EquipmentStatus[]
).map(value => ({ label: value, value }))

const STATUS_TAG_COLOR: Record<string, string> = {
  '在用': 'green',
  '备用': 'blue',
  '维修中': 'orange',
  '停用': 'default',
  '报废': 'red',
}

interface EquipmentTableProps {
  controls?: Pick<ReturnType<typeof useEquipmentStore.getState>,
    'statusFilter' | 'keyword' | 'departmentFilter' | 'selectedCategory' | 'selectedLocation' |
    'setStatusFilter' | 'setKeyword' | 'setDepartmentFilter' | 'setSelectedCategory' | 'setSelectedLocation'>
  loading?: boolean
  equipments: Equipment[]
  total: number
  page: number
  pageSize: number
  onPageChange: (page: number, pageSize: number) => void
  onRefresh: () => void
  workshopCode?: string
}

// 技术参数 JSON 渲染为「参数名：值；…」
function renderTechParams(params: Record<string, unknown> | null | undefined) {
  if (!params || Object.keys(params).length === 0) return '-'
  return Object.entries(params).map(([k, v]) => `${k}：${String(v)}`).join('；')
}

export function EquipmentTable({ controls, loading = false, equipments, total, page, pageSize, onPageChange, onRefresh, workshopCode }: EquipmentTableProps) {
  const store = useEquipmentStore()
  const { departments, categories, locations, openRepairDrawer, openEquipmentDrawer } = store
  const {
    statusFilter, keyword, departmentFilter,
    selectedCategory, selectedLocation,
    setStatusFilter, setKeyword,
    setDepartmentFilter,
    setSelectedCategory, setSelectedLocation,
  } = controls ?? store

  const [importOpen, setImportOpen] = useState(false)
  const [archiveOpen, setArchiveOpen] = useState(false)
  const fields = useViewFields()
  const [historyId, setHistoryId] = useViewState<string | undefined>('history', undefined, view.text, true)
  const history = historyId ? equipments.find(item => item.id === historyId) : undefined
  const { canImport, canOperate, canQuery } = usePagePermissions('equipment:assets')
  const canViewHistory = canQuery && workshopCode === '103'

  // 展开行渲染：设备完整信息
  const expandedRowRender = (record: Equipment) => (
    <Descriptions
      size="small"
      column={{ xs: 1, sm: 2, lg: 4 }}
      items={[
        { key: 'manufacturer', label: '生产厂家', children: record.manufacturer || '-' },
        { key: 'production_date', label: '出厂日期', children: record.production_date || '-' },
        { key: 'factory_no', label: '出厂编号', children: record.factory_no || '-' },
        { key: 'arrival_date', label: '入厂日期', children: record.arrival_date || '-' },
        { key: 'tech', label: '技术参数', children: renderTechParams(record.technical_params), span: 2 },
        { key: 'remark', label: '备注', children: record.description || '-', span: 2 },
      ]}
    />
  )

  // 列表直接展示原台账其余字段（列顺序与导入模板一致）；技术参数内容较长，
  // 不进列表列，点行首展开图标查看完整详情
  const columns = [
    { title: '设备编号', dataIndex: 'equipment_no', key: 'equipment_no', width: 140 },
    { title: '设备名称', dataIndex: 'name', key: 'name', width: 180, ellipsis: true },
    { title: '规格型号', dataIndex: 'model', key: 'model', width: 150, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '生产厂家', dataIndex: 'manufacturer', key: 'manufacturer', width: 160, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '出厂日期', dataIndex: 'production_date', key: 'production_date', width: 110, render: (v: string | null) => v || '-' },
    { title: '出厂编号', dataIndex: 'factory_no', key: 'factory_no', width: 130, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '入厂日期', dataIndex: 'arrival_date', key: 'arrival_date', width: 110, render: (v: string | null) => v || '-' },
    { title: '安装地点', dataIndex: 'location_name', key: 'location', width: 140, ellipsis: true, render: (v: string | null) => v || '-' },
    { title: '备注', dataIndex: 'description', key: 'description', width: 100, ellipsis: true, render: (v: string | null) => v || '-' },
    {
      title: '状态', dataIndex: 'status', key: 'status', width: 64,
      render: (v: string) => <Tag color={STATUS_TAG_COLOR[v] || 'default'}>{v}</Tag>,
    },
    ...(canOperate || canViewHistory ? [{
      title: '操作', key: 'action', width: canViewHistory ? (canOperate ? 220 : 105) : 180, fixed: 'right' as const,
      render: (_: unknown, record: Equipment) => (
        <Space size={8} wrap>
          {canViewHistory && <Button size="small" type="link" style={{ paddingInline: 0 }}
            onClick={() => setHistoryId(record.id)}>生产履历</Button>}
          {canOperate && <span role="button" style={linkWarning} onClick={() => openRepairDrawer(record.id)}>
            <ToolOutlined />报修
          </span>}
          {canOperate && <span role="button" style={linkPrimary} onClick={() => openEquipmentDrawer(record)}>
            <EditOutlined />编辑
          </span>}
        </Space>
      ),
    }] : []),
  ]

  // 分类选项（树转平）
  const categoryOptions = categories.map(c => ({ label: c.name, value: c.id }))
  const locationOptions = locations.map(l => ({ label: l.name, value: l.id }))

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', gap: 12 }}>
      {canViewHistory && history && <EquipmentProductionHistory key={history.id} equipmentName={history.name} equipmentId={history.id}
        onClose={() => {
          for (const key of ['historyProduct', 'historyDates', 'historyPage', 'historyTab', 'usage']) fields?.save(key, undefined, true)
          setHistoryId(undefined)
        }} />}
      {/* 筛选行 */}
      <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap', flexShrink: 0 }}>
        <Input
          placeholder="搜索设备编号或名称"
          prefix={<SearchOutlined style={{ color: '#a4a097' }} />}
          style={{ width: 220 }}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          allowClear
        />
        <Select
          placeholder="状态" allowClear style={{ width: 100 }}
          value={statusFilter || undefined}
          onChange={(v) => setStatusFilter(v || '')}
          options={statusOptions}
        />
        <Select
          placeholder="分类" allowClear style={{ width: 130 }}
          value={selectedCategory || undefined}
          onChange={(v) => setSelectedCategory(v || null)}
          options={categoryOptions}
          showSearch optionFilterProp="label"
        />
        <Select
          placeholder="位置" allowClear style={{ width: 130 }}
          value={selectedLocation || undefined}
          onChange={(v) => setSelectedLocation(v || null)}
          options={locationOptions}
          showSearch optionFilterProp="label"
        />
        <Select
          placeholder="归属部门" allowClear style={{ width: 130 }}
          value={departmentFilter || undefined}
          onChange={(v) => setDepartmentFilter(v || null)}
          options={departments.map(d => ({ label: d.name, value: d.id }))}
        />
        <div style={{ flex: 1 }} />
        {canQuery && <Button icon={<HistoryOutlined />} onClick={() => setArchiveOpen(true)}>上传历史</Button>}
        {canImport && <Button icon={<ImportOutlined />} onClick={() => setImportOpen(true)}>导入</Button>}
        {canOperate && <Button type="primary" icon={<PlusOutlined />} onClick={() => openEquipmentDrawer()}>新增</Button>}
      </div>

      {/* 表格 */}
      <div style={{ flex: 1, minHeight: 0 }}>
        <Table
          columns={columns}
          dataSource={equipments}
          rowKey="id"
          size="small"
          loading={loading}
          scroll={{ x: 'max-content' }}
          expandable={{ expandedRowRender }}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            showTotal: (t) => `共 ${t} 条`,
            onChange: onPageChange,
          }}
        />
      </div>

      <EquipmentImportModal
        open={canImport && importOpen}
        onClose={() => setImportOpen(false)}
        onImported={onRefresh}
        workshopCode={workshopCode}
      />

      <EquipmentImportArchiveDrawer
        open={canQuery && archiveOpen}
        onClose={() => setArchiveOpen(false)}
        workshopCode={workshopCode}
      />
    </div>
  )
}
