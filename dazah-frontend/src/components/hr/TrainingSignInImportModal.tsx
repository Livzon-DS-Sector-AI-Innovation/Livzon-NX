'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { useMemo, useState } from 'react'
import { App, Button, Checkbox, Input, Modal, Table, Tag, Upload } from 'antd'
import { InboxOutlined, UploadOutlined } from '@ant-design/icons'
import { importTrainingRoster } from '@/actions/hr'
import { unwrapServerActionResult } from '@/lib/server-action-result'

export interface RosterPerson {
  name: string
  department?: string
}

interface RosterRow {
  key: string
  name: string
  department: string
  checked: boolean
  source: string
  row: number
  matchStatus: string
  existing: boolean
}

interface Props {
  open: boolean
  existingNames: string[]
  onClose: () => void
  onConfirm: (people: RosterPerson[]) => void
}

const SOURCE_LABELS: Record<string, string> = { rule: '规则', ai: 'AI' }
const MATCH_LABELS: Record<string, { label: string; color?: string }> = {
  file: { label: '表格部门' },
  unique: { label: '档案匹配' },
  ambiguous: { label: '同名多部门', color: 'orange' },
}

export default function TrainingSignInImportModal({
  open,
  existingNames,
  onClose,
  onConfirm,
}: Props) {
  const { message } = App.useApp()
  const [parsing, setParsing] = useState(false)
  const [rows, setRows] = useState<RosterRow[]>([])
  const [warnings, setWarnings] = useState<string[]>([])
  const existing = useMemo(() => new Set(existingNames), [existingNames])

  const handleParse = async (file: File) => {
    setParsing(true)
    setRows([])
    setWarnings([])
    try {
      const res = unwrapServerActionResult(await importTrainingRoster(file))
      const data = res.data
      const next: RosterRow[] = (data.items || []).map((item, idx) => {
        const isExisting = existing.has(item.name)
        return {
          key: `${item.row}-${idx}`,
          name: item.name,
          department: item.suggested_department || '',
          checked: !isExisting,
          source: item.source,
          row: item.row,
          matchStatus: item.match_status,
          existing: isExisting,
        }
      })
      setRows(next)
      setWarnings(data.warnings || [])
      if (next.length) {
        message.success(res.message || `识别出 ${next.length} 名参训人员`)
      } else {
        message.warning(res.message || '未能识别出参训人员')
      }
    } catch (err) {
      message.error(
        getUserErrorMessage((err instanceof Error ? err.message : '') || '解析参训名单失败'),
      )
    } finally {
      setParsing(false)
    }
  }

  const updateRow = (key: string, patch: Partial<RosterRow>) => {
    setRows((prev) => prev.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  }

  const toggleAll = (checked: boolean) => {
    setRows((prev) => prev.map((r) => ({ ...r, checked })))
  }

  const checkedRows = rows.filter((r) => r.checked && r.name.trim())

  const handleConfirm = () => {
    if (!checkedRows.length) return
    onConfirm(
      checkedRows.map((r) => ({
        name: r.name.trim(),
        department: r.department.trim() || undefined,
      })),
    )
    handleClose()
  }

  const handleClose = () => {
    setRows([])
    setWarnings([])
    setParsing(false)
    onClose()
  }

  const columns = [
    {
      title: (
        <Checkbox
          aria-label="全选参训人员"
          checked={rows.length > 0 && rows.every((r) => r.checked)}
          onChange={(e) => toggleAll(e.target.checked)}
        />
      ),
      width: 50,
      render: (_: unknown, record: RosterRow) => (
        <Checkbox
          checked={record.checked}
          onChange={(e) => updateRow(record.key, { checked: e.target.checked })}
        />
      ),
    },
    {
      title: '姓名',
      width: 130,
      render: (_: unknown, record: RosterRow) => (
        <Input
          size="small"
          value={record.name}
          onChange={(e) => updateRow(record.key, { name: e.target.value })}
        />
      ),
    },
    {
      title: '部门',
      render: (_: unknown, record: RosterRow) => (
        <Input
          size="small"
          value={record.department}
          onChange={(e) => updateRow(record.key, { department: e.target.value })}
        />
      ),
    },
    {
      title: '来源',
      width: 150,
      render: (_: unknown, record: RosterRow) => (
        <>
          {SOURCE_LABELS[record.source] && (
            <Tag>{SOURCE_LABELS[record.source]}</Tag>
          )}
          {MATCH_LABELS[record.matchStatus] && (
            <Tag color={MATCH_LABELS[record.matchStatus].color}>
              {MATCH_LABELS[record.matchStatus].label}
            </Tag>
          )}
          {record.existing && <Tag color="default">已在名单</Tag>}
        </>
      ),
    },
    {
      title: '行',
      dataIndex: 'row',
      width: 50,
    },
  ]

  return (
    <Modal
      title="导入参训名单"
      open={open}
      onCancel={handleClose}
      width={640}
      footer={[
        <Button key="cancel" onClick={handleClose}>
          取消
        </Button>,
        <Button
          key="confirm"
          type="primary"
          disabled={!checkedRows.length}
          onClick={handleConfirm}
        >
          确认导入{checkedRows.length ? `（${checkedRows.length} 人）` : ''}
        </Button>,
      ]}
    >
      <Upload.Dragger
        accept=".xlsx"
        showUploadList={false}
        beforeUpload={(f) => {
          handleParse(f)
          return false
        }}
        disabled={parsing}
      >
        <p className="ant-upload-drag-icon">
          {parsing ? <UploadOutlined spin /> : <InboxOutlined />}
        </p>
        <p className="ant-upload-text">{parsing ? '正在识别...' : '点击或拖拽文件到此处'}</p>
        <p className="ant-upload-hint">支持 .xlsx 表格，自动识别姓名与部门</p>
      </Upload.Dragger>

      {warnings.length > 0 && (
        <ul className="mt-2 text-xs text-amber-600">
          {warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      {rows.length > 0 && (
        <Table
          className="mt-3"
          dataSource={rows}
          columns={columns}
          rowKey="key"
          size="small"
          pagination={rows.length > 10 ? { pageSize: 10, size: 'small' } : false}
          scroll={{ y: 320 }}
        />
      )}
    </Modal>
  )
}
