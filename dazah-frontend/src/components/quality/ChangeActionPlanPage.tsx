'use client'

import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { App, Button, Space } from 'antd'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createChangeActionPlan, deleteChangeActionPlan, syncChangeActionPlanToFeishu, syncChangeActionPlansFromFeishu, updateChangeActionPlan } from '@/actions/quality-change'
import { fetchChangeActionPlans } from '@/lib/api/client/quality'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { ChangeActionPlanTable } from './ChangeActionPlanTable'

import type { ChangeActionPlanListItem } from '@/types/quality'
import type { components } from '@/types/generated/schema'
import { ChangeActionPlanEditModal } from './ChangeActionPlanEditModal'

function getErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) {
    return error.message
  }
  return fallback
}

const deletionFeedback = {
  not_linked: { level: 'success', text: '变更计划已删除' },
  deleted: { level: 'success', text: '本地变更计划和飞书记录已删除' },
  already_absent: { level: 'success', text: '本地变更计划已删除，飞书记录已不存在' },
  not_configured: { level: 'warning', text: '本地变更计划已删除，飞书删除配置未启用，请核对关联记录' },
  failed: { level: 'warning', text: '本地变更计划已删除，飞书删除失败，请核对关联记录' },
  unknown: { level: 'warning', text: '本地变更计划已删除，飞书删除结果待核对' },
} satisfies Record<components['schemas']['ChangeActionPlanDeleteResult']['feishu_status'], {
  level: 'success' | 'warning'
  text: string
}>

export function ChangeActionPlanPage() {
  const { message, modal } = App.useApp()
  const queryClient = useQueryClient()
  const searchParams = useSearchParams()
  const { canDelete } = usePagePermissions('quality:change:change-action-plans')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [filters, setFilters] = useState({
    change_code: searchParams.get('change_code') ?? '',
    project_name: '',
    related_work: '',
    owner_name: '',
    status: '',
  })
  const [editorOpen, setEditorOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [editingRecord, setEditingRecord] = useState<ChangeActionPlanListItem | null>(null)

  const { data, isLoading: loading, error } = useQuery({
    queryKey: ['quality-change-plan', 'list', { ...filters, page, pageSize }],
    queryFn: () => fetchChangeActionPlans({
      ...filters,
      page,
      page_size: pageSize,
    }),
  })

  useEffect(() => {
    if (error) {
      message.error(getErrorMessage(error, '加载变更计划失败'))
    }
  }, [error, message])

  const items = data?.items ?? []
  const total = data?.total ?? 0

  const handleCreate = useCallback(() => {
    setEditingRecord(null)
    setEditorOpen(true)
  }, [])

  const handleSubmit = useCallback(
    async (values: Record<string, unknown>) => {
      try {
        setSaving(true)
        const saved = editingRecord
          ? await updateChangeActionPlan(editingRecord.id, values)
          : await createChangeActionPlan(values)
        if (saved?.sync_status === 'synced') {
          message.success(editingRecord ? '变更计划已更新' : '变更计划已创建')
        } else if (saved) {
          message.warning(`本地变更计划已保存。${saved.sync_error || '飞书回写待处理。'}`)
        } else {
          message.warning('保存结果待核对，请刷新计划台账')
        }
        setEditorOpen(false)
        queryClient.invalidateQueries({ queryKey: ['quality-change-plan'] })
      } catch (error: unknown) {
        message.error(getErrorMessage(error, '保存变更计划失败'))
      } finally {
        setSaving(false)
      }
    },
    [editingRecord, message, queryClient]
  )

  const handleSyncAll = useCallback(async () => {
    try {
      const result = await syncChangeActionPlansFromFeishu()
      const stale = result.skipped_stale ? `，跳过未更新的快照 ${result.skipped_stale} 条` : ''
      if (result.failed > 0 || result.skipped_pending > 0) {
        const pending = result.skipped_pending ? `，保留本地待回写计划 ${result.skipped_pending} 条` : ''
        message.warning(`同步完成。成功 ${result.synced} 条，失败 ${result.failed} 条${pending}${stale}。`)
      } else if (stale) {
        message.success(`同步完成。成功 ${result.synced} 条${stale}。`)
      } else {
        message.success(`同步完成：成功 ${result.synced} 条。飞书多维表中的总负责人/部门负责人已按最新结果回写系统。`)
      }
      queryClient.invalidateQueries({ queryKey: ['quality-change-plan'] })
    } catch (error: unknown) {
      message.error(getErrorMessage(error, '同步飞书失败'))
    }
  }, [message, queryClient])

  const handleSyncSingle = useCallback(
    async (record: ChangeActionPlanListItem) => {
      try {
        unwrapServerActionResult(await syncChangeActionPlanToFeishu(record.id))
        message.success('已回写飞书')
      } catch (error: unknown) {
        message.error(getActionErrorMessage(error, '回写变更计划'))
      } finally {
        void queryClient.invalidateQueries({ queryKey: ['quality-change-plan'] })
      }
    },
    [message, queryClient]
  )

  const handleDelete = useCallback(
    (record: ChangeActionPlanListItem) => {
      if (!canDelete) return
      modal.confirm({
        title: '确认删除',
        content: `将从本地台账删除变更计划“${record.project_name}”，随后尝试清理关联飞书记录。`,
        okText: '删除',
        okType: 'danger',
        cancelText: '取消',
        onOk: async () => {
          try {
            const result = unwrapServerActionResult(await deleteChangeActionPlan(record.id))
            const feedback = deletionFeedback[result.feishu_status]
            message[feedback.level](feedback.text)
            void queryClient.invalidateQueries({ queryKey: ['quality-change-plan'] })
          } catch (error: unknown) {
            message.error(getActionErrorMessage(error, '删除变更计划'))
          }
        },
      })
    },
    [canDelete, message, modal, queryClient]
  )

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 22, fontWeight: 600, margin: 0 }}>变更计划台账</h1>
        <Space>
          <Button type="primary" onClick={handleCreate}>
            新增变更计划
          </Button>
        </Space>
      </div>
      <ChangeActionPlanTable
        items={items}
        total={total}
        loading={loading}
        page={page}
        pageSize={pageSize}
        filters={filters}
        onFilterChange={(patch) => {
          setPage(1)
          setFilters((prev) => ({ ...prev, ...patch }))
        }}
        onPageChange={(nextPage, nextPageSize) => {
          setPage(nextPage)
          setPageSize(nextPageSize)
        }}
        onRefresh={() => queryClient.invalidateQueries({ queryKey: ['quality-change-plan'] })}
        onSyncAll={handleSyncAll}
        onEdit={(record) => {
          setEditingRecord(record)
          setEditorOpen(true)
        }}
        onSyncSingle={handleSyncSingle}
        onDelete={canDelete ? handleDelete : undefined}
      />

      <ChangeActionPlanEditModal
        open={editorOpen}
        saving={saving}
        initialValue={editingRecord}
        onCancel={() => setEditorOpen(false)}
        onSubmit={handleSubmit}
      />
    </div>
  )
}
