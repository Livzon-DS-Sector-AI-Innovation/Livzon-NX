'use client'

import { PageCsvExport } from '@/components/shared/PageCsvExport'
import { useState, useCallback, useEffect } from 'react'
import { App, Button, Table, Space, Popconfirm, Input, Tag, Tooltip, Select, AutoComplete, DatePicker } from 'antd'
import { PlusOutlined, SearchOutlined, EditOutlined, DeleteOutlined, EyeOutlined, SyncOutlined, FileTextOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { OffboardingRecord } from '@/types/hr'
import { deleteOffboardingRecord, syncOffboardingFromFeishuAction, updateOffboardingRecord, generateOffboardingCertificateAction } from '@/actions/hr'
import { fetchOffboardingRecords, HrListReadError } from '@/lib/api/hr'
import { getUserErrorMessage } from '@/lib/user-error'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import PlatformNotice from '@/components/shared/PlatformNotice'
import OffboardingForm from './OffboardingForm'
import OffboardingDetailDrawer from './OffboardingDetailDrawer'
import { getOffboardingEmploymentStatus, getOffboardingFeishuStatus } from './offboardingStatus'
import { usePagePermissions } from '@/hooks/usePagePermissions'

interface OffboardingClientProps {
  initialRecords: OffboardingRecord[]
  initialTotal: number
}

export default function OffboardingClient({
  initialRecords,
  initialTotal }: OffboardingClientProps) {
  const { message } = App.useApp()
  const {
    canOperate: canEditHr,
    canDelete,
    canSync,
  } = usePagePermissions('hr:offboarding')
  const [records, setRecords] = useState<OffboardingRecord[]>(initialRecords)
  const [total, setTotal] = useState(initialTotal)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [formOpen, setFormOpen] = useState(false)
  const [editingRecord, setEditingRecord] = useState<OffboardingRecord | null>(null)
  const [viewingRecordId, setViewingRecordId] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [searchKeyword, setSearchKeyword] = useState('')
  const [editingCell, setEditingCell] = useState<{ recordId: string; field: string } | null>(null)
  const [editingReason, setEditingReason] = useState('')
  const [today, setToday] = useState(() => dayjs().format('YYYY-MM-DD'))
  const viewingRecord = records.find((record) => record.id === viewingRecordId) ?? null

  useEffect(() => {
    const refreshDate = () => setToday(dayjs().format('YYYY-MM-DD'))
    const timer = window.setInterval(refreshDate, 60_000)
    window.addEventListener('focus', refreshDate)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', refreshDate)
    }
  }, [])

  const loadData = useCallback(async () => {
    setLoading(true)
    try {
      const res = await fetchOffboardingRecords({
        keyword: searchKeyword || undefined,
        page,
        page_size: pageSize })
      setRecords(res.data)
      setTotal(res.meta?.total || 0)
      setLoadError(null)
    } catch (err) {
      setLoadError(getUserErrorMessage(err, '离职记录加载失败，请稍后重试'))
      if (err instanceof HrListReadError && [401, 403].includes(err.status)) {
        setRecords([])
        setTotal(0)
        setViewingRecordId(null)
      }
    } finally {
      setLoading(false)
    }
  }, [searchKeyword, page, pageSize])

  const handlePageChange = (newPage: number, newPageSize: number) => {
    setPage(newPage)
    setPageSize(newPageSize)
  }

  const handleEdit = (record: OffboardingRecord) => {
    setEditingRecord(record)
    setFormOpen(true)
  }

  const handleView = (record: OffboardingRecord) => {
    setViewingRecordId(record.id)
  }

  const handleAdd = () => {
    setEditingRecord(null)
    setFormOpen(true)
  }

  const handleFormSuccess = () => {
    loadData()
  }

  const handleDelete = async (id: string) => {
    if (!canDelete) return
    try {
      const result = unwrapServerActionResult(await deleteOffboardingRecord(id))
      if (result.data.state === 'pending') {
        message.info('删除已登记，等待飞书确认')
      } else {
        message.success('删除成功')
      }
    } catch (err) {
      message.error(getUserErrorMessage((err instanceof Error ? err.message : '') || '删除失败'))
    } finally {
      loadData()
    }
  }

  const handleGenerateCertificate = async (record: OffboardingRecord) => {
    const result = await generateOffboardingCertificateAction(record.id)
    if (!result.ok || !result.bytes) {
      message.error(result.message || '生成失败')
      return
    }
    try {
      const { bytes, filename } = result
      const blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' })
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = filename || '解除劳动合同通知单.docx'
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
      message.success('离职证明已生成并下载')
      loadData()
    } catch (err) {
      message.error(getUserErrorMessage((err instanceof Error ? err.message : '') || '生成失败'))
    }
  }

  const handleSyncFeishu = async () => {
    if (!canSync) return
    setSyncing(true)
    try {
      const result = unwrapServerActionResult(await syncOffboardingFromFeishuAction())
      const sync = result.data
      if (sync.row_failed || sync.dedup_pending || sync.reconciliation === 'unverified_rows') {
        message.warning(result.message)
      } else if (sync.reconciliation === 'empty_snapshot') {
        message.info(result.message)
      } else {
        message.success(result.message)
      }
    } catch (err) {
      message.error(getActionErrorMessage(err, '同步离职台账'))
    } finally {
      loadData()
      setSyncing(false)
    }
  }

  useEffect(() => {
    queueMicrotask(loadData)
  }, [searchKeyword, page, pageSize, loadData])

  // 离职类型选项（与表单、后端一致）
  const offboardingTypeOptions = [
    { label: '辞职', value: '辞职' },
    { label: '正常离职', value: '正常离职' },
    { label: '补办手续', value: '补办手续' },
    { label: '辞退', value: '辞退' },
    { label: '合同到期', value: '合同到期' },
    { label: '退休', value: '退休' },
    { label: '其他', value: '其他' },
  ]

  // 离职原因选项（可下拉选择或手动输入；HR 自动转离职的特殊原因不在此列）
  const offboardingReasonOptions = [
    { value: '薪资低' },
    { value: '与领导关系不融洽' },
    { value: '家庭原因' },
  ]

  // 行内编辑处理
  const handleCellEdit = (recordId: string, field: string) => {
    setEditingCell({ recordId, field })
  }

  const handleCellSave = async (recordId: string, field: string, value: string) => {
    try {
      await updateOffboardingRecord(recordId, { [field]: value })
      message.success('更新成功')
      setEditingCell(null)
      loadData()
    } catch (err) {
      message.error(getUserErrorMessage((err instanceof Error ? err.message : '') || '更新失败'))
      setEditingCell(null)
    }
  }

  const handleCellCancel = () => {
    setEditingCell(null)
  }

  const typeColorMap: Record<string, string> = {
    正常离职: 'default',
    补办手续: 'orange',
    辞退: 'red',
    合同到期: 'orange',
    退休: 'blue',
    其他: 'purple' }

  // 离职管理核心列（其余字段在详情查看）
  const columns = [
    {
      title: '工号',
      dataIndex: 'employee_number',
      key: 'employee_number',
      width: 110,
      fixed: 'left' as const,
      render: (_: unknown, record: OffboardingRecord) => record.employee_number || record.employee?.employee_number || '-' },
    {
      title: '姓名',
      dataIndex: 'name',
      key: 'name',
      width: 90,
      fixed: 'left' as const,
      render: (_: unknown, record: OffboardingRecord) => (
        <a onClick={() => handleView(record)} className="text-[var(--color-info)] hover:underline cursor-pointer">
          {record.name || record.employee?.name || '-'}
        </a>
      ) },
    {
      title: '域账户',
      dataIndex: 'domain_account',
      key: 'domain_account',
      width: 120,
      render: (_: unknown, record: OffboardingRecord) => record.domain_account || record.employee?.domain_account || '-' },
    {
      title: '性别',
      dataIndex: 'gender',
      key: 'gender',
      width: 70,
      render: (_: unknown, record: OffboardingRecord) => record.gender || record.employee?.gender || '-' },
    {
      title: '一级部门',
      dataIndex: 'department',
      key: 'department',
      width: 120,
      render: (_: unknown, record: OffboardingRecord) => record.department || record.employee?.department || '-' },
    {
      title: '二级部门',
      dataIndex: 'sub_department',
      key: 'sub_department',
      width: 120,
      render: (_: unknown, record: OffboardingRecord) => record.sub_department || '-' },
    {
      title: '离职类型',
      dataIndex: 'offboarding_type',
      key: 'offboarding_type',
      width: 100,
      render: (type: string, record: OffboardingRecord) => {
        if (editingCell?.recordId === record.id && editingCell?.field === 'offboarding_type') {
          return (
            <Select
              value={type}
              options={offboardingTypeOptions}
              onChange={(value) => handleCellSave(record.id, 'offboarding_type', value)}
              onBlur={handleCellCancel}
              autoFocus
              style={{ width: '100%' }}
              size="small"
            />
          )
        }
        return (
          <Tag
            color={typeColorMap[type] || 'default'}
            onClick={() => handleCellEdit(record.id, 'offboarding_type')}
            className="cursor-pointer hover:opacity-80"
          >
            {type || '-'}
          </Tag>
        )
      }
    },
    {
      title: '在职状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (_: unknown, record: OffboardingRecord) => {
        const s = getOffboardingEmploymentStatus(record.offboarding_date, today)
        return (
          <Tag
            color={s === '离职' ? 'red' : s === '在职' ? 'green' : 'default'}
          >
            {s || '-'}
          </Tag>
        )
      }
    },
    {
      title: '最后工作日',
      dataIndex: 'offboarding_date',
      key: 'offboarding_date',
      width: 120,
      render: (date: string, record: OffboardingRecord) => {
        if (editingCell?.recordId === record.id && editingCell?.field === 'offboarding_date') {
          return (
            <DatePicker
              value={date ? dayjs(date) : null}
              onChange={(d) => handleCellSave(record.id, 'offboarding_date', d ? d.format('YYYY-MM-DD') : '')}
              onBlur={handleCellCancel}
              autoFocus
              style={{ width: '100%' }}
              size="small"
              format="YYYY-MM-DD"
            />
          )
        }
        return (
          <span
            onClick={() => handleCellEdit(record.id, 'offboarding_date')}
            className="cursor-pointer hover:opacity-80"
          >
            {date || '-'}
          </span>
        )
      }
    },
    {
      title: '离职原因',
      dataIndex: 'reason',
      key: 'reason',
      width: 200,
      render: (reason: string, record: OffboardingRecord) => {
        if (editingCell?.recordId === record.id && editingCell?.field === 'reason') {
          return (
            <AutoComplete
              value={editingReason}
              options={offboardingReasonOptions}
              onChange={(value) => setEditingReason(value)}
              onSelect={(value) => handleCellSave(record.id, 'reason', value)}
              onBlur={() => handleCellSave(record.id, 'reason', editingReason)}
              autoFocus
              style={{ width: '100%' }}
              size="small"
              allowClear
            />
          )
        }
        return (
          <Tooltip title={reason}>
            <span
              onClick={() => { handleCellEdit(record.id, 'reason'); setEditingReason(reason || '') }}
              className="cursor-pointer hover:opacity-80 inline-block w-full truncate"
            >
              {reason || '-'}
            </span>
          </Tooltip>
        )
      }
    },
    {
      title: '飞书同步',
      key: 'feishu_sync_state',
      width: 104,
      render: (_: unknown, record: OffboardingRecord) => {
        const status = getOffboardingFeishuStatus(record)
        return status ? <Tag color={status.color}>{status.label}</Tag> : '-'
      },
    },
    {
      title: '操作',
      key: 'action',
      width: 140,
      fixed: 'right' as const,
      render: (_: unknown, record: OffboardingRecord) => (
        <Space size="small">
          <Tooltip title="查看详情">
            <Button
              type="text"
              size="small"
              aria-label="查看详情"
              icon={<EyeOutlined />}
              onClick={() => handleView(record)}
            />
          </Tooltip>
          {canEditHr && record.feishu_sync_state !== 'deleting' ? (
            <>
              <Tooltip title="编辑">
                <Button
                  type="text"
                  size="small"
                  icon={<EditOutlined />}
                  onClick={() => handleEdit(record)}
                />
              </Tooltip>
              <Tooltip title="生成离职证明">
                <Button
                  type="text"
                  size="small"
                  icon={<FileTextOutlined />}
                  onClick={() => handleGenerateCertificate(record)}
                />
              </Tooltip>
            </>
          ) : null}
          {canDelete ? (
              <Popconfirm
                title={record.feishu_sync_state === 'deleting' ? '继续确认删除' : '确认删除'}
                description={record.feishu_sync_state === 'deleting'
                  ? `将按原关联继续处理 ${record.name || '该记录'} 的删除。`
                  : `确定要删除 ${record.name || '该离职记录'} 及其已关联的飞书行吗？`}
                onConfirm={() => handleDelete(record.id)}
                okText="确定"
                cancelText="取消"
              >
                <Tooltip title={record.feishu_sync_state === 'deleting' ? '继续确认删除' : '删除'}>
                  <Button
                    type="text"
                    size="small"
                    danger
                    aria-label={record.feishu_sync_state === 'deleting' ? '继续确认删除' : '删除'}
                    icon={<DeleteOutlined />}
                  />
                </Tooltip>
              </Popconfirm>
          ) : null}
        </Space>
      ) },
  ]

  return (
    <div className="space-y-4">
      <div className="flex justify-between items-center">
        <h1 className="text-[22px] font-semibold text-[var(--color-charcoal)]">
          离职管理
        </h1>
        <PageCsvExport rows={records} name="离职记录" fields={{ employee_number: "工号", name: "姓名", department: "部门", offboarding_date: "离职日期", offboarding_type: "离职类型", status: "状态" }} />
        <Button type="primary" icon={<PlusOutlined />} disabled={!canEditHr} onClick={handleAdd}>
          新增离职记录
        </Button>
        {canSync ? (
          <Popconfirm
            title="同步飞书离职表"
            description="导入当前飞书表，核对缺失记录并处理符合条件的重复项。"
            onConfirm={handleSyncFeishu}
            okText="开始同步"
            cancelText="取消"
            disabled={syncing}
          >
            <Button icon={<SyncOutlined spin={syncing} />} loading={syncing}>
              同步飞书
            </Button>
          </Popconfirm>
        ) : null}
      </div>

      <div className="flex flex-nowrap gap-2 items-center">
        <Input
          placeholder="姓名/工号"
          value={searchKeyword}
          onChange={(e) => setSearchKeyword(e.target.value)}
          prefix={<SearchOutlined />}
          style={{ width: 130 }}
          allowClear
        />
      </div>

      {loadError && <PlatformNotice type="error" title={loadError}
        description="离职记录查询未成功。临时故障时保留上次加载的记录；登录失效或权限不足时清空记录，请重新登录或联系管理员。恢复后可重试。"
        action={<Button loading={loading} onClick={loadData}>重试</Button>} />}

      <Table
        columns={columns}
        dataSource={records}
        rowKey="id"
        loading={loading}
        locale={loadError ? { emptyText: '离职记录未加载成功' } : undefined}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          showTotal: (t) => `共 ${t} 条`,
          onChange: handlePageChange }}
        scroll={{ x: 1600 }}
        size="small"
      />

      <OffboardingForm
        open={formOpen}
        record={editingRecord}
        onClose={() => setFormOpen(false)}
        onSuccess={handleFormSuccess}
      />

      <OffboardingDetailDrawer
        open={viewingRecord !== null}
        record={viewingRecord}
        onClose={() => setViewingRecordId(null)}
        onReviewCompleted={canSync ? loadData : undefined}
      />

    </div>
  )
}
