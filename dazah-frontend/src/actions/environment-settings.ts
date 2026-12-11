"use server"

import { getAuthHeaders } from "@/lib/auth"
import { serverApiUrl } from "@/lib/server-api"
import { getUserErrorMessage } from "@/lib/user-error"

async function writeSettings(path: string, method: "PUT" | "POST", body?: unknown) {
  const headers = await getAuthHeaders()
  headers["X-Dazah-Page-Key"] = "environment:settings"
  const response = await fetch(serverApiUrl(path), {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  })
  const payload: unknown = await response.json().catch(() => null)
  const message = payload && typeof payload === "object" && "message" in payload && typeof payload.message === "string"
    ? payload.message
    : undefined
  if (!response.ok) return getUserErrorMessage(message, undefined, response.status)
  if (payload && typeof payload === "object" && "data" in payload && payload.data && typeof payload.data === "object" && "message" in payload.data) {
    return String(payload.data.message)
  }
  return "已保存"
}

export async function saveEnvironmentSettings(body: {
  app_id: string
  app_secret: string
  monitoring_base_url: string
  monitoring_login: string
  monitoring_password: string
  anomaly_ratio: number
  trend_points: number
  recipients: Array<{ station_mn: string; feishu_open_id: string; display_name: string }>
}) {
  return writeSettings("/environment/settings", "PUT", body)
}

export async function testEnvironmentSettings() {
  return writeSettings("/environment/settings/test", "POST")
}

export interface MonitoringPullProgress {
  status: string
  done: number
  total: number
  message: string
  error: string
}

export async function startEnvironmentPull(): Promise<
  { ok: true; progress: MonitoringPullProgress } | { ok: false; message: string }
> {
  const headers = await getAuthHeaders()
  headers["X-Dazah-Page-Key"] = "environment:settings"
  const response = await fetch(serverApiUrl("/environment/settings/pull"), {
    method: "POST",
    headers,
    cache: "no-store",
  })
  const payload: unknown = await response.json().catch(() => null)
  const message = payload && typeof payload === "object" && "message" in payload && typeof payload.message === "string"
    ? payload.message
    : undefined
  if (!response.ok) return { ok: false, message: getUserErrorMessage(message, undefined, response.status) }
  const data = payload && typeof payload === "object" && "data" in payload ? payload.data : null
  if (!data || typeof data !== "object") return { ok: false, message: "拉取未能开始" }
  const progress = data as Partial<MonitoringPullProgress>
  return {
    ok: true,
    progress: {
      status: progress.status || "running",
      done: Number(progress.done) || 0,
      total: Number(progress.total) || 0,
      message: progress.message || "正在拉取监测数据",
      error: progress.error || "",
    },
  }
}
