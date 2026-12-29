'use client'

import { DocumentPreview, formatAttachmentSize, type DocumentPreviewContent } from '@/components/shared/DocumentPreview'
import { getUserErrorMessage } from '@/lib/user-error'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import {
  App,
  Button,
  Empty,
  Modal,
  Space,
  Table,
  Tag,
} from 'antd'
import type { TableColumnsType } from 'antd'
import {
  DeleteOutlined,
  EyeOutlined,
  PaperClipOutlined,
} from '@ant-design/icons'
import { deleteDocumentEntryAttachment } from '@/actions/quality'
import type { DocumentEntryAttachment, DocumentEntryItem } from '@/types/quality'

export interface AttachmentPreviewState extends DocumentPreviewContent {
  attachment: DocumentEntryAttachment
  loading: boolean
}

/** 附件在线预览弹窗：word 附件展示标准 MD；图片直接展示；PDF 内嵌预览 */
export function DocumentAttachmentPreviewModal({
  preview,
  onClose,
}: {
  preview: AttachmentPreviewState | null
  onClose: () => void
}) {
  return (
    <DocumentPreview
      open={!!preview}
      fileName={preview?.attachment.file_name || ''}
      loading={preview?.loading ?? false}
      content={preview}
      onClose={onClose}
    />
  )
}

interface Props {
  open: boolean
  entry: DocumentEntryItem | null
  onClose: () => void
  onChanged: () => void
  onPreview: (attachment: DocumentEntryAttachment) => void
}

/** 文件条目附件管理弹窗：导入附件（自动识别文件名/编号绑定）+ 列表 + 预览 + 删除 */
export default function DocumentEntryAttachmentModal({
  open,
  entry,
  onClose,
  onChanged,
  onPreview,
}: Props) {
  const { canDelete } = usePagePermissions('quality:documents')
  const { message, modal } = App.useApp()

  const attachments: DocumentEntryAttachment[] = entry?.attachments ?? []

  const handleDelete = (attachment: DocumentEntryAttachment) => {
    if (!entry || !canDelete) return
    modal.confirm({
      title: '删除附件',
      content: `确定删除「${attachment.file_name}」吗？`,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await deleteDocumentEntryAttachment(entry.id, attachment.storage_key)
          message.success('已删除')
          onChanged()
        } catch (error) {
          message.error(getUserErrorMessage(error instanceof Error ? error.message : '删除失败'))
        }
      },
    })
  }

  const columns: TableColumnsType<DocumentEntryAttachment> = [
    {
      title: '附件文件',
      dataIndex: 'file_name',
      ellipsis: { showTitle: false },
      render: (value: string) => (
        <Space size={4}>
          <PaperClipOutlined className="text-gray-400" />
          <span>{value}</span>
        </Space>
      ),
    },
    {
      title: '类型',
      dataIndex: 'converted',
      width: 90,
      render: (_: unknown, record: DocumentEntryAttachment) =>
        record.converted ? <Tag color="blue">标准MD</Tag> : <Tag>原文件</Tag>,
    },
    {
      title: '大小',
      dataIndex: 'file_size',
      width: 90,
      render: (value: number | null) => formatAttachmentSize(value),
    },
    {
      title: '上传时间',
      dataIndex: 'uploaded_at',
      width: 160,
      render: (value: string | null) => (value ? value.slice(0, 19).replace('T', ' ') : '-'),
    },
    {
      title: '操作',
      key: 'actions',
      width: 130,
      render: (_: unknown, record: DocumentEntryAttachment) => (
        <Space size="small">
          <Button
            type="link"
            size="small"
            icon={<EyeOutlined />}
            onClick={() => onPreview(record)}
          >
            预览
          </Button>
          <Button
            type="link"
            size="small"
            danger
            icon={<DeleteOutlined />}
            disabled={!canDelete}
            onClick={() => handleDelete(record)}
          >
            删除
          </Button>
        </Space>
      ),
    },
  ]

  return (
    <Modal
      title={
        <span>
          <PaperClipOutlined className="mr-2" />
          附件管理{entry ? ` - ${entry.name}` : ''}
        </span>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      width={860}
      destroyOnHidden
    >
      <div className="mb-4 text-sm text-gray-500">
        附件通过页面顶部「导入附件」统一导入，系统从文件首页页眉或正文读取编号和生效日期，
        按主体编号匹配目录，仅更高版本更新目录并替换原附件。此处可查看、预览或删除当前条目的附件。
      </div>

      <Table<DocumentEntryAttachment>
        rowKey="storage_key"
        size="small"
        columns={columns}
        dataSource={attachments}
        pagination={false}
        locale={{ emptyText: <Empty description="暂无附件" /> }}
      />
    </Modal>
  )
}
