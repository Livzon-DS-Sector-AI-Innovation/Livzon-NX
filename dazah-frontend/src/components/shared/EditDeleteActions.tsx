import type { ReactNode } from 'react'
import { Button, Popconfirm, Space } from 'antd'

interface EditDeleteActionsProps {
  children?: ReactNode
  compact?: boolean
  editDisabled?: boolean
  deleteDisabled?: boolean
  deleteTitle: string
  onEdit: () => void
  onDelete: () => void | Promise<void>
}

export function EditDeleteActions({
  children, compact, editDisabled, deleteDisabled, deleteTitle, onEdit, onDelete,
}: EditDeleteActionsProps) {
  const buttonProps = compact ? { size: 'small' as const, style: { padding: 0 } } : {}
  return (
    <Space size={compact ? 4 : 'small'}>
      {children}
      <Button type="link" {...buttonProps} disabled={editDisabled} onClick={onEdit}>
        {compact ? '编辑' : '修改'}
      </Button>
      <Popconfirm
        title={deleteTitle}
        disabled={deleteDisabled}
        okText={compact ? undefined : '删除'}
        cancelText={compact ? undefined : '取消'}
        onConfirm={onDelete}
      >
        <Button type="link" {...buttonProps} danger disabled={deleteDisabled}>删除</Button>
      </Popconfirm>
    </Space>
  )
}
