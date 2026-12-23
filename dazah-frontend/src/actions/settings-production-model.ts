'use server'

import { getAuthHeaders } from '@/lib/auth'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Schema = components['schemas']
type Update = Schema['ProductionModelUpdate']

async function request(update?: Update): Promise<Schema['ProductionModelBinding']> {
  const response = await fetch(getServerApiBaseUrl() + '/api/v1/llm/configs/modules/production', {
    headers: { ...await getAuthHeaders(), 'Content-Type': 'application/json' },
    cache: 'no-store',
    method: update ? 'PUT' : 'GET',
    body: update && JSON.stringify({ config_id: update.config_id, updated_at: update.updated_at }),
  })
  if (response.status === 409) throw new UserFacingError('连接已变更或不符合内部访问策略，请刷新后重新选择。')
  await requireActionResponse(response)
  return response.json()
}

export async function getProductionModel() {
  return serverActionResult('settings.productionModel.read', () => request())
}

export async function setProductionModel(update: Update) {
  return serverActionResult('settings.productionModel.update', () => request(update))
}
