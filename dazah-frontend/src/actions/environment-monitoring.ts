"use server"

import { getAuthHeaders } from "@/lib/auth"
import { serverApiUrl } from "@/lib/server-api"
import { getUserErrorMessage } from "@/lib/user-error"

export async function backfillMonitoringDay(mn: string, day: string): Promise<string> {
  const headers = await getAuthHeaders()
  headers["X-Dazah-Page-Key"] = "environment:monitoring"
  const params = new URLSearchParams({ mn, day })
  const response = await fetch(serverApiUrl(`/environment/monitoring/backfill?${params}`), {
    method: "POST",
    headers,
    cache: "no-store",
  })
  const body: unknown = await response.json().catch(() => null)
  const message = body && typeof body === "object" && "message" in body && typeof body.message === "string"
    ? body.message
    : undefined
  if (!response.ok) {
    return getUserErrorMessage(message, undefined, response.status)
  }
  const saved = body && typeof body === "object" && "data" in body && body.data && typeof body.data === "object" && "saved" in body.data
    ? Number(body.data.saved)
    : 0
  return `已补录 ${saved} 条分钟数据`
}
