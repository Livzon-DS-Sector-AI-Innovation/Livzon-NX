'use server'

import { getAuthHeaders } from '@/lib/auth'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'

type BatchNumberReport = components['schemas']['ScheduleBatchNumberReport']

export async function checkScheduleBatchNumbers(form: FormData) {
  return serverActionResult('checkScheduleBatchNumbers', async () => {
    const headers = new Headers(await getAuthHeaders())
    headers.delete('Content-Type')
    headers.set('X-Dazah-Page-Key', 'production:plan:scheduling')
    const response = await fetch(
      getServerApiBaseUrl() + '/api/v1/production/schedule-excel/batch-number-check',
      { method: 'POST', headers, body: form, cache: 'no-store' },
    )
    await requireActionResponse(response, {
      422: { SCHEDULE_DRAFT_UNREADABLE: '无法读取排产草稿，请重新导出 Excel 后再试。' },
    })
    const body: { data: BatchNumberReport } = await response.json()
    return body.data
  }, '批号查重失败，请稍后重试。')
}
