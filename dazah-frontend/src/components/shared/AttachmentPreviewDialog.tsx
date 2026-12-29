import type { ReactNode } from 'react'
import { Modal, Spin } from 'antd'

interface AttachmentPreviewDialogProps {
  open: boolean
  title: ReactNode
  width?: number
  loading: boolean
  onClose: () => void
  afterOpenChange?: (open: boolean) => void
  children: ReactNode
}

export function AttachmentPreviewDialog({
  open, title, width = 900, loading, onClose, afterOpenChange, children,
}: AttachmentPreviewDialogProps) {
  return (
    <Modal
      open={open}
      title={title}
      width={width}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      afterOpenChange={afterOpenChange}
    >
      <Spin spinning={loading}>{children}</Spin>
    </Modal>
  )
}
