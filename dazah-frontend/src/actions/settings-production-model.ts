'use server'

import { z } from 'zod'
import { getAuthHeaders } from '@/lib/auth'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Schema = components['schemas']
type Update = Schema['ProductionModelUpdate']

const bindingSchema = z.object({
  status: z.enum(['bound', 'unbound', 'blocked']),
  config_id: z.string().min(1).nullable(),
  eligible_ids: z.array(z.string().min(1)),
}).refine(({ status, config_id, eligible_ids }) => status === 'bound'
  ? config_id !== null && eligible_ids.includes(config_id)
  : config_id === null)

async function request(update?: Update): Promise<Schema['ProductionModelBinding']> {
  const response = await fetch(getServerApiBaseUrl() + '/api/v1/llm/configs/modules/production', {
    headers: { ...await getAuthHeaders(), 'Content-Type': 'application/json' },
    cache: 'no-store',
    method: update ? 'PUT' : 'GET',
    body: update && JSON.stringify({ config_id: update.config_id, updated_at: update.updated_at }),
  })
  if (response.status === 409) throw new UserFacingError('连接已变更或不符合内部访问策略，请刷新后重新选择。')
  await requireActionResponse(response)
  const binding = bindingSchema.safeParse(await response.json())
  if (!binding.success) throw new UserFacingError('无法确认生产模型绑定状态，请刷新后核对。')
  return binding.data
}

export async function getProductionModel() {
  return serverActionResult('settings.productionModel.read', () => request())
}

export async function setProductionModel(update: Update) {
  return serverActionResult('settings.productionModel.update', () => request(update))
}
