import { getAuthHeaders } from '@/lib/auth'
import { serverApiUrl } from '@/lib/server-api'
import { isEquipmentWorkshopCode, type WorkshopSummary } from '@/types/equipment-workshops'

type EnabledWorkshopsResult =
  | { status: 'ready'; workshops: WorkshopSummary[] }
  | { status: 'denied'; httpStatus: 401 | 403 }
  | { status: 'unavailable' }

/** Each equipment page render reads a fresh snapshot of the enabled registry. */
export async function readEnabledEquipmentWorkshops(): Promise<EnabledWorkshopsResult> {
  try {
    const response = await fetch(serverApiUrl('/equipment/workshops'), {
      cache: 'no-store',
      redirect: 'error',
      headers: await getAuthHeaders(),
      signal: AbortSignal.timeout(10_000),
    })
    if (!response.ok) {
      void response.body?.cancel().catch(() => undefined)
      return response.status === 401 || response.status === 403
        ? { status: 'denied', httpStatus: response.status }
        : { status: 'unavailable' }
    }

    const payload: { data?: unknown } | null = await response.json()
    if (!Array.isArray(payload?.data)) return { status: 'unavailable' }

    const codes = new Set<string>()
    const workshops: WorkshopSummary[] = []
    for (const row of payload.data as Array<Partial<WorkshopSummary> | null>) {
      if (!isEquipmentWorkshopCode(row?.code) || typeof row.name !== 'string' || !row.name.trim()
        || typeof row.is_enabled !== 'boolean' || codes.has(row.code)) {
        return { status: 'unavailable' }
      }
      codes.add(row.code)
      if (row.is_enabled) workshops.push({ code: row.code, name: row.name, is_enabled: true })
    }
    return { status: 'ready', workshops }
  } catch {
    return { status: 'unavailable' }
  }
}
