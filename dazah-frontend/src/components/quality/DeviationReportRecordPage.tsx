'use client'

import { PageCsvExport } from '@/components/shared/PageCsvExport'
import { getUserErrorMessage } from '@/lib/user-error'
import { alignFeishuColumns, feishuColumnLayouts } from './feishuColumnLayout'

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { App, Avatar, Button, Card, Descriptions, Drawer, Form, Input, Modal, Select, Space, Table, Typography } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import type { ColumnsType } from 'antd/es/table'
import { ReloadOutlined } from '@ant-design/icons'
import { ConfirmFlagFromResult } from './ConfirmFlag'
import {
  DEVIATION_EVENT_TYPE_OPTIONS,
  DEVIATION_PRODUCT_OPTIONS,
} from './CreateDeviationReportRecordModal'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { pullQualityRecordsFromFeishu } from '@/actions/quality'
import { deleteDeviationReportRecord, updateDeviationReportRecord } from '@/actions/quality-deviation'
import { fetchQualityPersonDirectory, fetchFeishuDeviationReportRecords, fetchQualityFeishuAppSettings, formatQualitySyncSummary } from '@/lib/api/client/quality'

import type { FeishuDeviationReportRecordItem } from '@/types/quality'
import { FeishuAttachmentPreviewModal } from '@/components/shared/FeishuAttachmentPreviewModal'
import {
  renderQualityFeishuValue,
  type FeishuAttachmentPreviewContext,
  type FeishuAttachmentUrlBuilder,
} from './renderQualityFeishuValue'
import { buildResizableColumns, ResizableHeaderCell } from '@/components/shared/ResizableTableHeader'

const COLUMN_WIDTH_STORAGE_KEY = 'quality-deviation-report-record-table-column-widths-v2'

const defaultColumnWidths: Record<string, number> = {
  deviation_code: 107,
  report_time: 180,
  event_type: 100,
  description: 280,
  product_batch: 220,
  department: 93,
  reporters: 107,
  attachments: 200,
  actions: 220,
}

const minColumnWidths: Record<string, number> = {
  deviation_code: 100,
  report_time: 150,
  event_type: 90,
  description: 220,
  product_batch: 160,
  department: 80,
  reporters: 100,
  attachments: 140,
  actions: 160,
}

function formatDateTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const y = date.getFullYear()
  const m = `${date.getMonth() + 1}`.padStart(2, '0')
  const d = `${date.getDate()}`.padStart(2, '0')
  const h = `${date.getHours()}`.padStart(2, '0')
  const mi = `${date.getMinutes()}`.padStart(2, '0')
  return `${y}-${m}-${d} ${h}:${mi}`
}

function formatBaseText(value: string | null | undefined): string {
  return value?.trim() || '-'
}


function formatReportStatus(value: string | null | undefined): string {
  if (!value) return '-'
  return value
}

interface EditFormValues {
  description: string
  event_type: string
  products: string[]
  batch_numbers: string
  reporter_open_id?: string
}

type ReportPersonItem = { name?: string; avatar_url?: string; id?: string }
type AttachmentPreviewState = { recordId: string; fileName: string; fileToken: string }

const deviationReportAttachmentUrlBuilder: FeishuAttachmentUrlBuilder = (
  _entityCode,
  recordId,
  fileToken,
) =>
  `/api/v1/quality/deviation-report-records/${encodeURIComponent(recordId)}/attachments/${encodeURIComponent(fileToken)}/content`

/** 编辑偏差弹窗：独立子组件，仅在打开时挂载，避免 useForm 未连接与 SSR hydration 问题 */
function EditDeviationRecordModal({
  record,
  onClose,
  onSuccess,
}: {
  record: FeishuDeviationReportRecordItem
  onClose: () => void
  onSuccess?: () => void
}) {
  const { message } = App.useApp()
  const [submitting, setSubmitting] = useState(false)
  const [form] = Form.useForm<EditFormValues>()

  // 编辑弹窗的报告人选项
  const { data: contacts = [], isLoading: contactsLoading } = useQuery({
    queryKey: ['quality-person-directory', 'for-deviation-report-edit', record.record_id || record.id],
    queryFn: () => fetchQualityPersonDirectory(),
  })

  const contactOptions = useMemo(
    () =>
      contacts
        .filter((c) => c.name && c.open_id)
        .map((c) => ({ label: c.name, value: c.open_id! })),
    [contacts],
  )

  // 打开时回填（报告人 id 为飞书 open_id，需能在联系人中匹配）
  useEffect(() => {
    const reporterId = record.reporters?.[0]?.id
    const matched = reporterId ? contacts.some((c) => c.open_id === reporterId) : false
    form.setFieldsValue({
      description: record.description || '',
      event_type: record.event_type || '偏差',
      products: record.products || [],
      batch_numbers: record.batch_numbers || '',
      reporter_open_id: matched ? reporterId : undefined,
    })
  }, [record, contacts, form])

  const handleSave = async () => {
    try {
      const values = await form.validateFields()
      setSubmitting(true)
      await updateDeviationReportRecord(record.record_id || record.id, {
        description: values.description.trim(),
        event_type: values.event_type || '偏差',
        products: values.products || [],
        batch_numbers: (values.batch_numbers || '').trim(),
        reporter_open_id: values.reporter_open_id,
      })
      message.success('偏差报告记录已更新')
      onClose()
      onSuccess?.()
    } catch (error) {
      if (error && typeof error === 'object' && 'errorFields' in error) return
      message.error(getUserErrorMessage(error instanceof Error ? error.message : '更新失败'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title="编辑偏差"
      open
      onCancel={onClose}
      onOk={() => void handleSave()}
      confirmLoading={submitting}
      okText="保存"
      cancelText="取消"
      width={560}
    >
      <Form form={form} layout="vertical">
        <Form.Item
          name="event_type"
          label="事件类型"
          rules={[{ required: true, message: '请选择事件类型' }]}
        >
          <Select
            placeholder="请选择事件类型"
            options={DEVIATION_EVENT_TYPE_OPTIONS.map((v) => ({ label: v, value: v }))}
          />
        </Form.Item>
        <Form.Item
          name="description"
          label="偏差内容"
          rules={[{ required: true, message: '请输入偏差内容' }]}
        >
          <Input.TextArea
            rows={4}
            placeholder="请输入偏差内容"
            maxLength={2000}
            showCount
          />
        </Form.Item>
        <Form.Item
          name="products"
          label="涉及产品"
          rules={[{ required: true, message: '请选择涉及产品' }]}
        >
          <Select
            mode="multiple"
            placeholder="请选择涉及产品（可多选）"
            options={DEVIATION_PRODUCT_OPTIONS.map((v) => ({ label: v, value: v }))}
            maxTagCount="responsive"
          />
        </Form.Item>
        <Form.Item name="batch_numbers" label="涉及批次">
          <Input placeholder="请输入涉及批次" maxLength={255} />
        </Form.Item>
        <Form.Item
          name="reporter_open_id"
          label="报告人"
          rules={[{ required: true, message: '请选择报告人' }]}
        >
          <Select
            placeholder="请选择报告人"
            loading={contactsLoading}
            options={contactOptions}
            showSearch
            optionFilterProp="label"
          />
        </Form.Item>
      </Form>
    </Modal>
  )
}

/** 人员列渲染：优先展示人员对象（头像+姓名），无对象时回退到姓名字符串 */
function renderPersons(
  persons: ReportPersonItem[] | null | undefined,
  fallbackName?: string | null,
): ReactNode {
  const list = persons && persons.length > 0 ? persons : fallbackName ? [{ name: fallbackName }] : []
  if (list.length === 0) return <span>-</span>
  return (
    <Space size={4} wrap>
      {list.map((person, index) => (
        <span key={index} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <Avatar size={20} src={person.avatar_url || undefined}>
            {person.name?.slice(0, 1) || '?'}
          </Avatar>
          <span>{person.name || '-'}</span>
        </span>
      ))}
    </Space>
  )
}

export function DeviationReportRecordPage({
  initialItems = [],
  initialLoadError = null,
}: {
  initialItems?: FeishuDeviationReportRecordItem[]
  initialLoadError?: string | null
}) {
  const { message, modal } = App.useApp()
  const router = useRouter()
  const queryClient = useQueryClient()
  const [pulling, setPulling] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [detailRecord, setDetailRecord] = useState<FeishuDeviationReportRecordItem | null>(null)
  const [editRecord, setEditRecord] = useState<FeishuDeviationReportRecordItem | null>(null)
  const [previewFile, setPreviewFile] = useState<AttachmentPreviewState | null>(null)
  const [columnWidths, setColumnWidths] = useState<Record<string, number>>(defaultColumnWidths)

  const { data, isLoading: loading, error, refetch } = useQuery({
    queryKey: ['quality-deviation-report', 'list', page, pageSize],
    queryFn: () => fetchFeishuDeviationReportRecords({ page, page_size: pageSize }),
  })

  const items = data?.items ?? initialItems
  const total = data?.total ?? items.length
  const loadError = error
    ? (error instanceof Error ? error.message : '加载报告记录失败')
    : initialLoadError

  // 读取飞书 App 设置（获取偏差报告新建表单链接）
  const { data: appSettings } = useQuery({
    queryKey: ['quality-feishu-settings', 'app'],
    queryFn: fetchQualityFeishuAppSettings,
  })

  useEffect(() => {
    if (error) {
      const nextError = error instanceof Error ? error.message : '加载报告记录失败'
      message.error(nextError)
    }
  }, [error, message])

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(COLUMN_WIDTH_STORAGE_KEY)
      if (!raw) return
      const saved = JSON.parse(raw) as Record<string, number>
      const normalized = Object.fromEntries(
        Object.entries({ ...defaultColumnWidths, ...saved }).map(([key, width]) => [
          key,
          Math.max(minColumnWidths[key] ?? 80, Number(width) || defaultColumnWidths[key] || 120),
        ]),
      )
      setColumnWidths(normalized)
    } catch {
      setColumnWidths(defaultColumnWidths)
    }
  }, [])

  useEffect(() => {
    window.localStorage.setItem(COLUMN_WIDTH_STORAGE_KEY, JSON.stringify(columnWidths))
  }, [columnWidths])

  const handleResizeStart = useCallback((columnKey: string, event: React.MouseEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.stopPropagation()

    const startX = event.clientX
    const startWidth = columnWidths[columnKey] ?? defaultColumnWidths[columnKey] ?? 120

    const handleMouseMove = (moveEvent: MouseEvent) => {
      const delta = moveEvent.clientX - startX
      const nextWidth = Math.max(
        minColumnWidths[columnKey] ?? 80,
        startWidth + delta,
      )
      setColumnWidths((prev) => ({
        ...prev,
        [columnKey]: nextWidth,
      }))
    }

    const handleMouseUp = () => {
      document.removeEventListener('mousemove', handleMouseMove)
      document.removeEventListener('mouseup', handleMouseUp)
    }

    document.addEventListener('mousemove', handleMouseMove)
    document.addEventListener('mouseup', handleMouseUp)
  }, [columnWidths])

  const resetColumnWidths = useCallback(() => {
    setColumnWidths(defaultColumnWidths)
    window.localStorage.removeItem(COLUMN_WIDTH_STORAGE_KEY)
    message.success('已恢复默认列宽')
  }, [message])

  async function handleOpenAiWorkbench(record: FeishuDeviationReportRecordItem) {
    const recordId = record.record_id?.trim() || record.feishu_base_record_id?.trim() || record.id?.trim()
    if (!recordId) {
      message.warning('当前飞书记录缺少 record_id，暂时无法进入偏差工作台')
      return
    }
    // 进入新的独立偏差工作台页面，并预填该报告记录
    router.push(`/quality/deviations/workbench?record_id=${encodeURIComponent(recordId)}`)
  }

  const handlePullFromFeishu = useCallback(async () => {
    try {
      setPulling(true)
      const result = await pullQualityRecordsFromFeishu('deviation_report_record')
      message.success(formatQualitySyncSummary(result))
      await queryClient.invalidateQueries({ queryKey: ['quality-deviation-report'] })
    } catch (error) {
      const nextError = error instanceof Error ? error.message : '从飞书拉取失败'
      message.error(nextError)
    } finally {
      setPulling(false)
    }
  }, [queryClient, message])

  // 新建偏差：跳转到飞书配置的新建表单链接
  const handleCreateNew = useCallback(() => {
    const url = (appSettings?.deviation_report_form_url || '').trim()
    if (!url) {
      message.warning('请在质量设置-飞书设置中配置新建表单链接')
      return
    }
    window.open(url, '_blank', 'noopener,noreferrer')
  }, [appSettings, message])

  const handleDeleteRecord = useCallback(
    (record: FeishuDeviationReportRecordItem) => {
      modal.confirm({
        title: '删除确认',
        content: `确定要删除偏差报告记录「${record.deviation_code || record.record_id || record.id}」吗？删除后不可恢复。`,
        okText: '确认',
        cancelText: '取消',
        okButtonProps: { danger: true },
        onOk: async () => {
          try {
            await deleteDeviationReportRecord(record.record_id || record.id)
            message.success('删除成功')
            await queryClient.invalidateQueries({ queryKey: ['quality-deviation-report'] })
          } catch (error) {
            message.error(getUserErrorMessage(error instanceof Error ? error.message : '删除失败'))
          }
        },
      })
    },
    [modal, message, queryClient],
  )

  const handleAttachmentPreview = useCallback(
    ({ record, attachment }: FeishuAttachmentPreviewContext) => {
      const recordId = String(record.record_id || record.id || '')
      const fileToken = attachment.file_token || ''
      if (!fileToken && attachment.url && /^https?:\/\//i.test(attachment.url)) {
        window.open(attachment.url, '_blank', 'noopener,noreferrer')
        return
      }
      if (!recordId || !fileToken) {
        message.warning('该附件缺少文件标识，无法预览')
        return
      }
      setPreviewFile({
        recordId,
        fileName: attachment.name || '附件',
        fileToken,
      })
    },
    [message],
  )

  const renderRecordAttachments = useCallback(
    (record: FeishuDeviationReportRecordItem) =>
      renderQualityFeishuValue(
        record.attachments,
        record as unknown as Record<string, unknown>,
        'deviation_report_record',
        message,
        {
          uiType: 'Attachment',
          attachmentUrlBuilder: deviationReportAttachmentUrlBuilder,
          onAttachmentPreview: handleAttachmentPreview,
        },
      ),
    [handleAttachmentPreview, message],
  )

  const baseColumns: ColumnsType<FeishuDeviationReportRecordItem> = [
    { title: '报告状态', key: 'report_status', dataIndex: 'report_status', width: 140, render: formatReportStatus },
    {
      title: '偏差编号',
      dataIndex: 'deviation_code',
      key: 'deviation_code',
      width: defaultColumnWidths.deviation_code,
      render: (value: string | null | undefined) => formatBaseText(value),
    },
    {
      title: '报告时间',
      dataIndex: 'report_time',
      key: 'report_time',
      width: 180,
      render: (value: string | null | undefined) => formatDateTime(value),
    },
    {
      title: '事件类型',
      dataIndex: 'event_type',
      key: 'event_type',
      width: defaultColumnWidths.event_type,
      render: (value: string | null | undefined) => formatBaseText(value),
    },
    {
      title: '偏差内容',
      dataIndex: 'description',
      key: 'description',
      width: 280,
      render: (value: string | null) => formatBaseText(value),
    },
    {
      title: '涉及产品/批次',
      dataIndex: 'product_batch',
      key: 'product_batch',
      width: 220,
      render: (value: string | null | undefined) => formatBaseText(value),
    },
    {
      title: '部门',
      dataIndex: 'department',
      key: 'department',
      width: defaultColumnWidths.department,
      render: (value: string | null | undefined) => formatBaseText(value),
    },
    {
      title: '报告人',
      key: 'reporters',
      width: defaultColumnWidths.reporters,
      render: (_: unknown, record: FeishuDeviationReportRecordItem) =>
        renderPersons(record.reporters, record.reporter_name),
    },
    {
      title: '附件',
      key: 'attachments',
      width: 200,
      render: (_: unknown, record: FeishuDeviationReportRecordItem) =>
        renderRecordAttachments(record),
    },
    {
      title: '操作',
      key: 'actions',
      width: 220,
      fixed: 'right',
      render: (_value, record) => (
        <Space size={4}>
          <Button type="link" style={{ padding: 0 }} onClick={() => setDetailRecord(record)}>
            详情
          </Button>
          <Button
            type="link"
            style={{ padding: 0 }}
            onClick={() => setEditRecord(record)}
          >
            编辑
          </Button>
          <Button type="link" danger style={{ padding: 0 }} onClick={() => void handleDeleteRecord(record)}>
            删除
          </Button>
        </Space>
      ),
    },
  ]

  const columns = useMemo(
    () =>
      buildResizableColumns(alignFeishuColumns(baseColumns, feishuColumnLayouts.deviationReport), {
        widths: columnWidths,
        minWidths: minColumnWidths,
        onResizeStart: handleResizeStart,
      }),
    [baseColumns, columnWidths, handleResizeStart],
  )

  const tableScrollX = useMemo(
    () => columns.reduce((sum, column) => sum + (typeof column.width === 'number' ? column.width : 0), 0),
    [columns],
  )

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <p className="mb-2 text-[13px] text-[var(--color-stone)]">质量管理 / 偏差管理 / 报告记录</p>
        <Typography.Title level={3} style={{ margin: 0 }}>报告记录</Typography.Title>
      </div>
      <Space wrap style={{ marginBottom: 16 }}>
        <PageCsvExport rows={items} name="偏差报告记录" fields={{ deviation_code: "偏差编号", report_time: "报告时间", event_type: "事件类型", description: "描述", product_batch: "批号", department: "部门" }} />
        <Button type="primary" onClick={() => void handleCreateNew()}>新建偏差</Button>
        <Button icon={<ReloadOutlined />} loading={pulling} onClick={() => void handlePullFromFeishu()}>
          从飞书拉取
        </Button>
        <Link href="/quality/deviations/ledger"><Button>查看偏差台账</Button></Link>
        <Button icon={<ReloadOutlined />} onClick={resetColumnWidths}>恢复默认列宽</Button>
      </Space>
      <Card>
        {loadError ? (
          <Alert
            type="error"
            showIcon
            action={(
              <Button size="small" onClick={() => void refetch()}>
                重试加载
              </Button>
            )}
            message="报告记录加载失败"
            description={loadError}
          />
        ) : (
          <Table<FeishuDeviationReportRecordItem>
            components={{
              header: {
                cell: ResizableHeaderCell,
              },
            }}
            rowKey={(record) => record.record_id || record.id}
            loading={loading}
            columns={columns}
            dataSource={items}
            pagination={{
              current: page,
              pageSize,
              total,
              showSizeChanger: true,
              showTotal: (t) => `共 ${t} 条`,
              onChange: (nextPage, nextPageSize) => {
                setPage(nextPage)
                setPageSize(nextPageSize)
              },
            }}
            scroll={{ x: tableScrollX }}
          />
        )}
      </Card>
      <Drawer
        title="报告记录详情"
        open={!!detailRecord}
        onClose={() => setDetailRecord(null)}
        size="large"
        extra={
          detailRecord ? (
            <Button type="primary" onClick={() => void handleOpenAiWorkbench(detailRecord)}>
              进入偏差工作台
            </Button>
          ) : null
        }
      >
        {detailRecord ? (
          <Descriptions column={1} bordered size="small">
            <Descriptions.Item label="偏差编号">
              {formatBaseText(detailRecord.deviation_code)}
            </Descriptions.Item>
            <Descriptions.Item label="报告时间">
              {formatDateTime(detailRecord.report_time)}
            </Descriptions.Item>
            <Descriptions.Item label="事件类型">
              {formatBaseText(detailRecord.event_type)}
            </Descriptions.Item>
            <Descriptions.Item label="偏差内容">
              {formatBaseText(detailRecord.description)}
            </Descriptions.Item>
            <Descriptions.Item label="涉及产品">
              {formatBaseText(
                detailRecord.products?.length
                  ? detailRecord.products.join('、')
                  : null,
              )}
            </Descriptions.Item>
            <Descriptions.Item label="涉及批次">
              {formatBaseText(detailRecord.batch_numbers)}
            </Descriptions.Item>
            <Descriptions.Item label="部门">
              {formatBaseText(detailRecord.department)}
            </Descriptions.Item>
            <Descriptions.Item label="报告人">
              {renderPersons(detailRecord.reporters, detailRecord.reporter_name)}
            </Descriptions.Item>
            <Descriptions.Item label="附件">
              {renderRecordAttachments(detailRecord)}
            </Descriptions.Item>
            <Descriptions.Item label="部门负责人">
              <Space orientation="vertical" size={2}>
                {renderPersons(detailRecord.department_heads, detailRecord.department_head)}
                <span>确认结果：<ConfirmFlagFromResult value={detailRecord.department_head_result} /></span>
                <span>确认时间：{formatDateTime(detailRecord.department_head_reviewed_at)}</span>
              </Space>
            </Descriptions.Item>
            <Descriptions.Item label="QA">
              <Space orientation="vertical" size={2}>
                {renderPersons(detailRecord.qas, detailRecord.qa_name)}
                <span>确认结果：<ConfirmFlagFromResult value={detailRecord.qa_result} /></span>
                <span>确认时间：{formatDateTime(detailRecord.qa_reviewed_at)}</span>
              </Space>
            </Descriptions.Item>
            <Descriptions.Item label="QA负责人">
              <Space orientation="vertical" size={2}>
                {renderPersons(detailRecord.qa_heads, detailRecord.qa_head_name)}
                <span>确认结果：<ConfirmFlagFromResult value={detailRecord.qa_head_result} /></span>
                <span>确认时间：{formatDateTime(detailRecord.qa_head_reviewed_at)}</span>
              </Space>
            </Descriptions.Item>
            <Descriptions.Item label="报告状态">
              {formatReportStatus(detailRecord.report_status)}
            </Descriptions.Item>
          </Descriptions>
        ) : null}
      </Drawer>

      {editRecord ? (
        <EditDeviationRecordModal
          record={editRecord}
          onClose={() => setEditRecord(null)}
          onSuccess={() => void queryClient.invalidateQueries({ queryKey: ['quality-deviation-report'] })}
        />
      ) : null}

      <FeishuAttachmentPreviewModal
        open={previewFile !== null}
        fileName={previewFile?.fileName ?? ''}
        previewSrc={
          previewFile
            ? `/api/v1/quality/deviation-report-records/${encodeURIComponent(previewFile.recordId)}/attachments/${encodeURIComponent(previewFile.fileToken)}/preview`
            : ''
        }
        downloadSrc={
          previewFile
            ? deviationReportAttachmentUrlBuilder(
                'deviation_report_record',
                previewFile.recordId,
                previewFile.fileToken,
              )
            : ''
        }
        onClose={() => setPreviewFile(null)}
      />
    </div>
  )
}
