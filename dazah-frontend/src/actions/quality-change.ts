'use server'

import { revalidatePath } from 'next/cache'
import { z } from 'zod'
import { serverActionResult } from '@/lib/server-action-result'
import { uncertainWriteMessage, UserFacingError } from '@/lib/user-error'
import {
  QualityAiAnalysisLog,
} from '@/types/quality'
import type { CreateChangeRequest, UpdateChangeRequest } from '@/types/quality'
import type { components } from '@/types/generated/schema'
import { API_BASE_URL, actionFetch, qualityImportErrorMessages } from './quality-shared'

function revalidateChangePaths() {
  revalidatePath('/quality')
  revalidatePath('/quality/change')
  revalidatePath('/quality/change/ledger')
  revalidatePath('/quality/file-change/ledger')
  revalidatePath('/quality/change/action-plans')
}

export async function createChange(data: CreateChangeRequest) {
  const result = await actionFetch(
    `${API_BASE_URL}/api/v1/quality/changes`,
    {
      method: 'POST',
      body: JSON.stringify(data),
    }
  )
  revalidateChangePaths()
  return result
}

export async function updateChange(changeId: string, data: UpdateChangeRequest) {
  const result = await actionFetch(
    `${API_BASE_URL}/api/v1/quality/changes/${changeId}`,
    {
      method: 'PUT',
      body: JSON.stringify(data),
    }
  )
  revalidateChangePaths()
  return result
}

export async function deleteChange(changeId: string) {
  await actionFetch(
    `${API_BASE_URL}/api/v1/quality/changes/${changeId}`,
    { method: 'DELETE' }
  )
  revalidateChangePaths()
}

export async function batchDeleteChanges(ids: string[]) {
  const result = await actionFetch<{ deleted: number; failed: string[] }>(
    `${API_BASE_URL}/api/v1/quality/changes/batch-delete`,
    {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }
  )
  revalidateChangePaths()
  return result ?? { deleted: 0, failed: [] }
}

// ============ Change Action Plan Actions ============

function revalidateChangeActionPlanPaths(changeId?: string) {
  revalidatePath('/quality')
  revalidatePath('/quality/change')
  revalidatePath('/quality/change/action-plans')
  if (changeId) {
    revalidatePath(`/quality/change/${changeId}`)
  }
}

export async function createChangeActionPlan(data: Record<string, unknown>) {
  const result = await actionFetch<components['schemas']['ChangeActionPlanDetail']>(
    `${API_BASE_URL}/api/v1/quality/change-action-plans`,
    {
      method: 'POST',
      body: JSON.stringify(data),
    }
  )
  revalidateChangeActionPlanPaths(data.change_id as string | undefined)
  return result
}

export async function updateChangeActionPlan(id: string, data: Record<string, unknown>) {
  const result = await actionFetch<components['schemas']['ChangeActionPlanDetail']>(
    `${API_BASE_URL}/api/v1/quality/change-action-plans/${id}`,
    {
      method: 'PUT',
      body: JSON.stringify(data),
    }
  )
  revalidateChangeActionPlanPaths(data.change_id as string | undefined)
  return result
}

export async function deleteChangeActionPlan(id: string) {
  return serverActionResult('deleteChangeActionPlan', async () => {
    if (!z.uuid().safeParse(id).success) throw new UserFacingError('变更计划编号无效')
    const result = await actionFetch<components['schemas']['ChangeActionPlanDeleteResult']>(
      `${API_BASE_URL}/api/v1/quality/change-action-plans/${id}`,
      { method: 'DELETE', redirect: 'error' },
      {},
    )
    if (result?.success !== true) throw new Error('Missing change action plan deletion result')
    revalidateChangeActionPlanPaths()
    // Older backends confirm the local delete without reporting the remote outcome.
    return { ...result, feishu_status: result.feishu_status ?? 'unknown' }
  }, uncertainWriteMessage('删除变更计划'))
}

export async function syncChangeActionPlansFromFeishu() {
  const result = await actionFetch<components['schemas']['ChangeActionPlanSyncResult']>(
    `${API_BASE_URL}/api/v1/quality/change-action-plans/sync-from-feishu`,
    { method: 'POST' }
  )
  if (!result) throw new UserFacingError('飞书同步结果待核对，请刷新计划台账')
  revalidateChangeActionPlanPaths()
  return {
    ...result,
    skipped_pending: result.skipped_pending ?? 0,
    skipped_stale: result.skipped_stale ?? 0,
  }
}

export async function syncChangeActionPlanToFeishu(planId: string) {
  return serverActionResult('syncChangeActionPlanToFeishu', async () => {
    if (!z.uuid().safeParse(planId).success) throw new UserFacingError('变更计划编号无效')
    const result = await actionFetch<components['schemas']['ChangeActionPlanDetail']>(
      `${API_BASE_URL}/api/v1/quality/change-action-plans/${planId}/sync-to-feishu`,
      { method: 'POST', redirect: 'error' },
      {},
    )
    if (result?.id !== planId) throw new Error('Missing change action plan sync result')
    revalidateChangeActionPlanPaths(result.change_id ?? undefined)
    if (result.sync_status !== 'synced') {
      throw new UserFacingError(result.sync_error || '飞书回写尚未确认，请核对同步状态')
    }
    return result
  }, uncertainWriteMessage('回写变更计划'))
}

// ============ AI Analysis Actions ============

export async function analyzeChangeAi(changeId: string): Promise<QualityAiAnalysisLog | null> {
  const result = await actionFetch<QualityAiAnalysisLog>(
    `${API_BASE_URL}/api/v1/quality/ai/changes/${changeId}/analyze`,
    { method: 'POST' }
  )
  revalidatePath('/quality/change')
  return result
}

export async function previewChangeImport(formData: FormData, changeType: string = 'technical') {
  const result = await actionFetch<any>(
    `${API_BASE_URL}/api/v1/quality/changes/import/preview?change_type=${changeType}`,
    {
      method: 'POST',
      body: formData,
    },
    qualityImportErrorMessages,
  )
  revalidatePath('/quality/change')
  return result
}

export async function confirmChangeImport(formData: FormData, skipDuplicates: boolean, updateExisting: boolean, changeType: string = 'technical') {
  const result = await actionFetch<any>(
    `${API_BASE_URL}/api/v1/quality/changes/import/confirm?skip_duplicates=${skipDuplicates}&update_existing=${updateExisting}&change_type=${changeType}`,
    {
      method: 'POST',
      body: formData,
    },
    qualityImportErrorMessages,
  )
  revalidatePath('/quality')
  revalidatePath('/quality/change')
  return result
}
