'use client'

import { useEffect, useState } from 'react'
import { App, Button, Modal, Radio, Space } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { deleteFeishuValidationRecordsAction, updateFeishuValidationAction } from '@/actions/quality'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { fetchFeishuValidations, fetchValidationFormLinks } from '@/lib/api/client/quality'
import { getActionErrorMessage } from '@/lib/server-action-result'
import type { FeishuValidationListItem } from '@/types/quality'
import { ValidationEditModal } from './ValidationEditModal'
import { ValidationDetailDrawer } from './ValidationDetailDrawer'
import { ValidationTable, validationTypeLabelMap, type ValidationTableFilters } from './ValidationTable'

interface ValidationLedgerPageProps {
  mode: 'master' | 'child'
  title: string
  description: string
  validationType?: string
}

interface ValidationEditTarget {
  record: FeishuValidationListItem
  validationType?: string
  year?: number
  sourceLabel: string
}

function getErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) {
    return error.message
  }
  return fallback
}

export function ValidationLedgerPage({
  mode,
  validationType,
  title,
  description,
}: ValidationLedgerPageProps) {
  const { message, modal } = App.useApp()
  const queryClient = useQueryClient()
  const permissions = usePagePermissions('quality:validation:validation-plans')
  const canOperate = mode === 'master' && permissions.canOperate
  const canDelete = mode === 'master' && permissions.canDelete
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [selectedRecordIds, setSelectedRecordIds] = useState<string[]>([])
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [filters, setFilters] = useState<ValidationTableFilters>({
    keyword: '',
    status: '',
    department: '',
    validation_type: '',
    planned_end_date_from: '',
    planned_end_date_to: '',
    drafted_at_from: '',
    drafted_at_to: '',
    // 子台账默认筛选当年年度表；主计划默认总表（全部年份）
    year: mode === 'child' ? String(new Date().getFullYear()) : '',
  })
  const [editorOpen, setEditorOpen] = useState(false)
  const [editTarget, setEditTarget] = useState<ValidationEditTarget | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [detailRecord, setDetailRecord] = useState<FeishuValidationListItem | null>(null)
  // 主计划新增改为打开对应年度的飞书多维表单（表单可写群组等开放接口不支持的字段）
  const [formLinkOpen, setFormLinkOpen] = useState(false)
  const [formLinkYear, setFormLinkYear] = useState<number>(new Date().getFullYear())
  const formLinksQuery = useQuery({
    queryKey: ['validation-form-links'],
    queryFn: fetchValidationFormLinks,
    enabled: canOperate,
  })
  const formLinks = formLinksQuery.data ?? []
  const selectedFormLink = formLinks.find((item) => item.year === formLinkYear)

  const listQuery = {
    validation_type: mode === 'master' ? filters.validation_type : validationType,
    keyword: filters.keyword,
    status: filters.status,
    department: filters.department,
    planned_end_date_from: mode === 'master' ? filters.planned_end_date_from : undefined,
    planned_end_date_to: mode === 'master' ? filters.planned_end_date_to : undefined,
    drafted_at_from: mode === 'child' ? filters.drafted_at_from : undefined,
    drafted_at_to: mode === 'child' ? filters.drafted_at_to : undefined,
    year: filters.year ? Number(filters.year) : undefined,
    page,
    page_size: pageSize,
  }
  const { data, isLoading: loading, error } = useQuery({
    queryKey: ['quality-validation', 'list', mode, listQuery],
    queryFn: () => fetchFeishuValidations(listQuery),
  })

  useEffect(() => {
    if (error) {
      message.error(getErrorMessage(error, `加载${title}失败`))
    }
  }, [error, message, title])

  const items = data?.items ?? []
  const total = data?.total ?? 0
  const selectedIdSet = new Set(selectedRecordIds)
  const selectedRecords = canDelete ? items.filter((item) => selectedIdSet.has(item.record_id)) : []
  const sourceLabel = listQuery.year
    ? `${listQuery.year} 年度台账`
    : listQuery.validation_type
      ? `${validationTypeLabelMap[listQuery.validation_type]}台账`
      : '验证总表'

  const handleCreate = () => {
    if (!canOperate) return
    setFormLinkYear(listQuery.year ?? new Date().getFullYear())
    setFormLinkOpen(true)
  }

  const handleOpenFeishuForm = () => {
    if (!canOperate) return
    const url = (selectedFormLink?.form_url || '').trim()
    if (!url) {
      message.warning(`${formLinkYear} 年表单链接未配置，请到 质量管理-设置-飞书设置 中粘贴表单链接`)
      return
    }
    window.open(url, '_blank', 'noopener,noreferrer')
    setFormLinkOpen(false)
    message.info(`已打开 ${formLinkYear} 年飞书表单；提交后回到本页点击「刷新」即可看到新记录`)
  }

  const handleDetail = (record: FeishuValidationListItem) => {
    setDetailRecord(record)
    setDetailOpen(true)
  }

  const handleEdit = (record: FeishuValidationListItem) => {
    if (!canOperate) return
    setEditTarget({
      record,
      validationType: listQuery.validation_type || undefined,
      year: listQuery.year,
      sourceLabel,
    })
    setEditorOpen(true)
  }

  const handleDelete = (records: FeishuValidationListItem[]) => {
    if (!canDelete || deleting || !records.length) return
    const recordIds = records.map((record) => record.record_id)
    const recordNames = new Map(records.map((record) => [record.record_id, record.title || record.record_id]))
    const target = records.length === 1 ? `记录“${recordNames.get(recordIds[0])}”` : `选中的 ${records.length} 条记录`
    modal.confirm({
      title: '确认删除',
      content: `将从${sourceLabel}永久删除${target}。删除后无法从验证台账恢复。`,
      okText: '确认',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: async () => {
        setDeleting(true)
        try {
          const result = await deleteFeishuValidationRecordsAction(
            recordIds,
            listQuery.validation_type || undefined,
            listQuery.year,
          )
          if (!result.ok) {
            if (result.reference) {
              setSelectedRecordIds((ids) => ids.filter((id) => !recordNames.has(id)))
            }
            message.error(result.message)
            return
          }
          const { deletedIds, issues } = result.data
          const completed = new Set([
            ...deletedIds,
            ...issues.filter((issue) => issue.outcome === 'unknown').map((issue) => issue.recordId),
          ])
          setSelectedRecordIds((ids) => ids.filter((id) => !completed.has(id)))
          if (!issues.length) {
            message.success(`已删除 ${deletedIds.length} 条记录`)
            return
          }
          const failed = issues.filter((issue) => issue.outcome === 'failed').length
          const unknown = issues.length - failed
          modal.warning({
            title: '删除结果',
            content: (
              <>
                <div>{`已删除 ${deletedIds.length} 条，失败 ${failed} 条，待核对 ${unknown} 条。`}</div>
                <ul style={{ maxHeight: 220, overflowY: 'auto' }}>
                  {issues.map((issue) => (
                    <li key={issue.recordId}>{`${recordNames.get(issue.recordId) ?? issue.recordId}：${issue.message}`}</li>
                  ))}
                </ul>
              </>
            ),
            okText: '关闭',
          })
        } catch (error: unknown) {
          setSelectedRecordIds((ids) => ids.filter((id) => !recordNames.has(id)))
          message.error(getActionErrorMessage(error, '删除'))
        } finally {
          setDeleting(false)
          void queryClient.invalidateQueries({ queryKey: ['quality-validation'] })
        }
      },
    })
  }

  const handleSubmit = async (values: Record<string, unknown>) => {
    if (!canOperate || !editTarget) return
    try {
      setSaving(true)
      await updateFeishuValidationAction(editTarget.record.record_id, values, editTarget.validationType, editTarget.year)
      message.success(`${title}已更新`)
      setEditorOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['quality-validation'] })
    } catch (error: unknown) {
      message.error(getErrorMessage(error, `保存${title}失败`))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <p className="mb-2 text-[13px] text-[var(--color-stone)]">质量管理 / 验证与确认 / {title}</p>
        <h1 style={{ fontSize: 22, fontWeight: 600, margin: 0 }}>
          {mode === 'master' ? title : `${title}执行台账`}
        </h1>
        <p style={{ marginTop: 8, color: 'var(--color-steel)' }}>{description}</p>
      </div>

      <ValidationTable
        mode={mode}
        items={items}
        total={total}
        loading={loading}
        page={page}
        pageSize={pageSize}
        filters={filters}
        onFilterChange={(patch) => {
          setSelectedRecordIds([])
          setPage(1)
          setFilters((prev) => ({ ...prev, ...patch }))
        }}
        onPageChange={(nextPage, nextPageSize) => {
          setSelectedRecordIds([])
          setPage(nextPage)
          setPageSize(nextPageSize)
        }}
        onRefresh={() => queryClient.invalidateQueries({ queryKey: ['quality-validation', 'list'] })}
        onCreate={canOperate ? handleCreate : undefined}
        onDetail={handleDetail}
        onEdit={canOperate ? handleEdit : undefined}
        onDelete={canDelete ? (record) => handleDelete([record]) : undefined}
        selectedRecordIds={selectedRecords.map((record) => record.record_id)}
        onSelectionChange={canDelete ? setSelectedRecordIds : undefined}
        onBatchDelete={canDelete ? () => handleDelete(selectedRecords) : undefined}
        deleting={deleting}
      />

      <ValidationDetailDrawer
        open={detailOpen}
        record={detailRecord}
        onClose={() => {
          setDetailOpen(false)
          setDetailRecord(null)
        }}
      />

      <ValidationEditModal
        open={editorOpen && canOperate}
        saving={saving}
        validationTypeLabel={title}
        hideCategory={Boolean(editTarget?.year)}
        sourceLabel={editTarget?.sourceLabel ?? sourceLabel}
        initialValue={editTarget?.record}
        onCancel={() => setEditorOpen(false)}
        onSubmit={handleSubmit}
      />

      <Modal
        title="新增验证记录（飞书表单）"
        open={formLinkOpen && canOperate}
        onCancel={() => setFormLinkOpen(false)}
        footer={[
          <Button key="cancel" onClick={() => setFormLinkOpen(false)}>
            取消
          </Button>,
          <Button
            key="open"
            type="primary"
            disabled={!selectedFormLink?.form_url}
            onClick={handleOpenFeishuForm}
          >
            打开 {formLinkYear} 年表单
          </Button>,
        ]}
        width={460}
      >
        <p style={{ marginTop: 0, color: 'var(--color-steel)' }}>
          请选择要录入的验证年度台账，将打开对应的飞书多维表单；群组等字段可在表单中直接填写。
        </p>
        <Radio.Group
          value={formLinkYear}
          onChange={(event) => setFormLinkYear(event.target.value)}
          style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
        >
          <Space orientation="vertical" size={8}>
            {formLinks.map((item) => (
              <Radio key={item.year} value={item.year}>
                {item.year}年验证台账
                {!item.table_configured && (
                  <span style={{ color: 'var(--color-stone)' }}>（年度表未配置）</span>
                )}
                {!item.form_url && item.table_configured && (
                  <span style={{ color: 'var(--color-stone)' }}>（表单链接未配置）</span>
                )}
              </Radio>
            ))}
            {formLinks.length === 0 && (
              <span style={{ color: 'var(--color-stone)' }}>表单链接加载中…</span>
            )}
          </Space>
        </Radio.Group>
      </Modal>
    </div>
  )
}
