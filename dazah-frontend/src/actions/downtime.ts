'use server'

import { getAuthHeaders } from '@/lib/auth'
import { serverApiUrl } from '@/lib/server-api'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'

type Schemas = components['schemas']
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

async function write(path: string, method: 'POST' | 'PUT', body: object) {
  return serverActionResult('equipment.downtime', async () => {
    const response = await fetch(serverApiUrl('/api/v1/equipment/repair/downtime' + path), {
      method, headers: { ...await getAuthHeaders(), 'Content-Type': 'application/json', 'X-Dazah-Page-Key': 'equipment:summary' },
      body: JSON.stringify(body),
    })
    await requireActionResponse(response)
    const result: { data: Schemas['DowntimeOut'] } = await response.json()
    return result.data
  })
}

export async function createDowntime(body: Schemas['DowntimeCreate']) {
  if (!body || !uuid.test(body.equipment_id) || (body.repair_id && !uuid.test(body.repair_id))) {
    return { ok: false as const, message: '请选择有效的设备和检修记录' }
  }
  return write('', 'POST', body)
}

export async function updateDowntime(id: string, body: Schemas['DowntimeUpdate']) {
  if (!uuid.test(id)) return { ok: false as const, message: '请选择有效的停机记录' }
  return write('/' + encodeURIComponent(id), 'PUT', body)
}

export async function confirmDowntimeImpact(id: string, body: Schemas['ImpactConfirmation']) {
  if (!uuid.test(id) || !body?.batch_no?.trim()) return { ok: false as const, message: '请选择停机记录并填写批号' }
  return write('/' + encodeURIComponent(id) + '/impact', 'PUT', body)
}
