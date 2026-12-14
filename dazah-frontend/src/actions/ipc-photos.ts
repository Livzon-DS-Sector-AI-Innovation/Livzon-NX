'use server'

import { getAuthHeaders } from '@/lib/auth'
import { IPC_PHOTO_PAGE_KEY } from '@/lib/production-overview-sections'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'
import type { ApiResponse } from '@/types/production'

type PhotoBatch = components['schemas']['IpcPhotoBatchSummary']
type PhotoDetail = components['schemas']['IpcPhotoBatchDetail']
type Photo = components['schemas']['IpcPhotoItem']
const PATH = '/api/v1/production/ipc-photo-batches'
const FEISHU_SETTINGS_PATH = PATH + '/settings/feishu'

type FeishuConfig = components['schemas']['IpcPhotoFeishuConfigView']
type FeishuConfigUpdate = components['schemas']['IpcPhotoFeishuConfigUpdate']

async function feishuConfigRequest(body?: FeishuConfigUpdate): Promise<FeishuConfig> {
  const headers = await getAuthHeaders()
  headers['X-Dazah-Page-Key'] = IPC_PHOTO_PAGE_KEY
  const response = await fetch(getServerApiBaseUrl() + FEISHU_SETTINGS_PATH, {
    method: body ? 'PUT' : 'GET',
    body: body ? JSON.stringify(body) : undefined,
    headers,
    cache: 'no-store',
  })
  await requireActionResponse(response, {
    422: {
      ipc_feishu_secret_required: '请输入新应用的 App Secret',
      ipc_feishu_app_invalid: '飞书应用校验失败，请核对 App ID 和 App Secret',
      ipc_feishu_bot_unavailable: '飞书应用尚未启用机器人',
    },
    409: { ipc_feishu_name_taken: '已有同名应用，请换一个名称' },
    503: { ipc_feishu_encryption_unavailable: '服务尚未配置密钥加密，请联系管理员' },
  })
  const payload: ApiResponse<FeishuConfig> = await response.json()
  if (!payload.data) throw new Error('Missing Feishu configuration payload')
  return payload.data
}

export async function getIpcPhotoFeishuConfig() {
  return serverActionResult('getIpcPhotoFeishuConfig', () => feishuConfigRequest(), '飞书机器人配置加载失败')
}

export async function saveIpcPhotoFeishuConfig(body: FeishuConfigUpdate) {
  return serverActionResult('saveIpcPhotoFeishuConfig', async () => {
    const appId = body.app_id.trim()
    const name = body.name?.trim()
    if (name && name.length > 80) throw new UserFacingError('应用名称最多 80 个字符')
    const chatId = body.chat_id?.trim()
    if (!/^cli_[A-Za-z0-9]+$/.test(appId) || appId.length > 128) {
      throw new UserFacingError('请输入有效的飞书 App ID')
    }
    if (chatId !== undefined && (!/^oc_[A-Za-z0-9]+$/.test(chatId) || chatId.length > 128)) {
      throw new UserFacingError('请输入有效的飞书群 ID')
    }
    const secret = body.app_secret?.trim()
    if (secret && secret.length > 256) throw new UserFacingError('App Secret 长度超出限制')
    return feishuConfigRequest({
      app_id: appId,
      ...(name ? { name } : {}),
      ...(chatId ? { chat_id: chatId } : {}),
      ...(secret ? { app_secret: secret } : {}),
    })
  })
}

async function photoRequest<T>(path: string, options?: RequestInit): Promise<ApiResponse<T>> {
  const headers = await getAuthHeaders()
  if (options?.body instanceof FormData) delete headers['Content-Type']
  const response = await fetch(`${getServerApiBaseUrl()}${PATH}${path}`, {
    ...options,
    headers,
    cache: 'no-store',
  })
  const payload: ApiResponse<T> = await response.json()
  return response.ok ? payload : { ...payload, code: response.status }
}

export async function listIpcPhotoBatches(filters: {
  product?: string
  batchNo: string
  page: number
}) {
  const params = new URLSearchParams({ page: String(filters.page) })
  if (filters.product) params.set('product_code', filters.product)
  if (filters.batchNo) params.set('batch_no', filters.batchNo)
  return photoRequest<PhotoBatch[]>(`?${params}`)
}

export async function getIpcPhotoBatch(id: string) {
  return photoRequest<PhotoDetail>(`/${encodeURIComponent(id)}`)
}

export async function getIpcPhotoVersions(id: string, sheet: number, page: number) {
  return photoRequest<Photo[]>(`/${encodeURIComponent(id)}/sheets/${sheet}/versions?page=${page}`)
}

export async function createIpcPhotoBatch(formData: FormData) {
  return photoRequest<PhotoDetail>('', { method: 'POST', body: formData })
}

export async function addIpcPhoto(id: string, formData: FormData) {
  return photoRequest<Photo>(`/${encodeURIComponent(id)}/photos`, { method: 'POST', body: formData })
}

export async function archiveIpcPhotoBatch(id: string) {
  return photoRequest<PhotoDetail>(`/${encodeURIComponent(id)}/archive`, { method: 'POST' })
}
