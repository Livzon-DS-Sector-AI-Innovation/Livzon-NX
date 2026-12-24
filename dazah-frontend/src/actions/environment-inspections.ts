"use server"

import { getAuthHeaders } from "@/lib/auth"
import { serverApiUrl } from "@/lib/server-api"
import {
  ActionRequestError,
  requireActionResponse,
  serverActionResult,
  type ServerActionResult,
} from "@/lib/server-action-result"

const PAGE_KEY = "environment:settings"

const INSPECTION_ERRORS = {
  422: {
    ENVIRONMENT_INSPECTION_LINK: "请粘贴多维表格或知识库链接",
    ENVIRONMENT_INSPECTION_TABS: "请选择不重复的数据表作为页签",
    ENVIRONMENT_INSPECTION_UNBOUND: "尚未绑定设施巡查台账",
    ENVIRONMENT_INSPECTION_CREDENTIALS: "请先在安全管理中保存飞书应用凭证",
    ENVIRONMENT_INSPECTION_TABLE: "这张表不在已保存的页签里",
  },
  502: {
    ENVIRONMENT_INSPECTION_UPSTREAM: "后端连不上飞书，解析没有完成",
  },
} as const

export interface InspectionCatalogTable {
  table_id: string
  table_name: string
}

export interface InspectionSavedTable {
  table_id: string
  tab_name: string
}

export interface InspectionResolveResult {
  app_token: string
  table_id: string | null
  tables: InspectionCatalogTable[]
}

export interface InspectionRecipient {
  table_id: string
  feishu_open_id: string
  display_name: string
}

export interface InspectionConfigResult {
  app_token: string
  tables: InspectionSavedTable[]
  recipients: InspectionRecipient[]
  notify_time: string
  last_tested_at: string | null
  last_test_status: string
  last_test_error: string
}

export interface InspectionTestResult {
  success: boolean
  message: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object"
}

function readData(payload: unknown): Record<string, unknown> {
  if (!isRecord(payload) || !("data" in payload) || !isRecord(payload.data)) {
    throw new ActionRequestError(502, "")
  }
  return payload.data
}

async function writeInspection(path: string, method: "PUT" | "POST", body: unknown): Promise<Record<string, unknown>> {
  const headers = await getAuthHeaders()
  headers["X-Dazah-Page-Key"] = PAGE_KEY
  const response = await fetch(serverApiUrl(path), {
    method,
    headers,
    body: JSON.stringify(body),
    cache: "no-store",
  })
  await requireActionResponse(response, INSPECTION_ERRORS)
  return readData(await response.json().catch(() => null))
}

function catalogTables(value: unknown): InspectionCatalogTable[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (!isRecord(item) || typeof item.table_id !== "string" || !item.table_id) return []
    const tableName = typeof item.table_name === "string" && item.table_name ? item.table_name : item.table_id
    return [{ table_id: item.table_id, table_name: tableName }]
  })
}

function savedTables(value: unknown): InspectionSavedTable[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (!isRecord(item) || typeof item.table_id !== "string" || typeof item.tab_name !== "string") return []
    if (!item.table_id || !item.tab_name) return []
    return [{ table_id: item.table_id, tab_name: item.tab_name }]
  })
}

export async function resolveEnvironmentInspectionLedger(url: string): Promise<ServerActionResult<InspectionResolveResult>> {
  return serverActionResult("resolveEnvironmentInspectionLedger", async () => {
    const data = await writeInspection("/environment/inspections/resolve", "POST", { url })
    return {
      app_token: typeof data.app_token === "string" ? data.app_token : "",
      table_id: typeof data.table_id === "string" ? data.table_id : null,
      tables: catalogTables(data.tables),
    }
  }, "解析多维表格未完成，请稍后重试")
}

function savedRecipients(value: unknown): InspectionRecipient[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (!isRecord(item) || typeof item.table_id !== "string" || typeof item.feishu_open_id !== "string") return []
    if (typeof item.display_name !== "string" || !item.table_id || !item.feishu_open_id || !item.display_name) return []
    return [{ table_id: item.table_id, feishu_open_id: item.feishu_open_id, display_name: item.display_name }]
  })
}

export async function saveEnvironmentInspectionLedger(body: {
  app_token: string
  tables: InspectionSavedTable[]
  recipients?: InspectionRecipient[]
  notify_time?: string
}): Promise<ServerActionResult<InspectionConfigResult>> {
  return serverActionResult("saveEnvironmentInspectionLedger", async () => {
    const data = await writeInspection("/environment/inspections/config", "PUT", {
      ...body,
      recipients: body.recipients ?? [],
      notify_time: body.notify_time ?? "",
    })
    return {
      app_token: typeof data.app_token === "string" ? data.app_token : "",
      tables: savedTables(data.tables),
      recipients: savedRecipients(data.recipients),
      notify_time: typeof data.notify_time === "string" ? data.notify_time : "",
      last_tested_at: typeof data.last_tested_at === "string" ? data.last_tested_at : null,
      last_test_status: typeof data.last_test_status === "string" ? data.last_test_status : "",
      last_test_error: typeof data.last_test_error === "string" ? data.last_test_error : "",
    }
  }, "保存巡查台账绑定未完成，请先刷新核对后再试")
}

export async function syncEnvironmentInspectionLedger(): Promise<ServerActionResult<{ message: string }>> {
  return serverActionResult("syncEnvironmentInspectionLedger", async () => {
    const data = await writeInspection("/environment/inspections/sync", "POST", {})
    return { message: typeof data.message === "string" ? data.message : "" }
  }, "同步巡查台账未完成，请稍后重试")
}

export async function testEnvironmentInspectionLedger(): Promise<ServerActionResult<InspectionTestResult>> {
  return serverActionResult("testEnvironmentInspectionLedger", async () => {
    const data = await writeInspection("/environment/inspections/test", "POST", {})
    return {
      success: data.success === true,
      message: typeof data.message === "string" ? data.message : "",
    }
  }, "测试巡查台账绑定未完成，请稍后重试")
}
