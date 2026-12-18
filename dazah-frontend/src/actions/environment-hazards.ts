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
const HAZARD_PAGE = "environment:hazards"

const HAZARD_ERRORS = {
  422: {
    ENVIRONMENT_HAZARD_LINK: "请粘贴多维表格或知识库链接",
    ENVIRONMENT_HAZARD_TABS: "请选择不重复的数据表作为页签",
    ENVIRONMENT_HAZARD_UNBOUND: "尚未绑定环保隐患台账",
    ENVIRONMENT_HAZARD_CREDENTIALS: "请先在安全管理中保存飞书应用凭证",
    ENVIRONMENT_HAZARD_TABLE: "这张表不在已保存的页签里",
    ENVIRONMENT_HAZARD_RECORD: "请按这张表的字段填写后再保存",
  },
  502: {
    ENVIRONMENT_HAZARD_UPSTREAM: "后端连不上飞书，解析没有完成",
  },
} as const

export interface HazardCatalogTable {
  table_id: string
  table_name: string
}

export interface HazardSavedTable {
  table_id: string
  tab_name: string
}

export interface HazardResolveResult {
  app_token: string
  table_id: string | null
  tables: HazardCatalogTable[]
}

export interface HazardConfigResult {
  app_token: string
  tables: HazardSavedTable[]
  last_tested_at: string | null
  last_test_status: string
  last_test_error: string
}

export interface HazardTestResult {
  success: boolean
  message: string
}

export interface HazardCreateInput {
  table_id: string
  values: Record<string, string>
  people: Record<string, string[]>
  files: Record<string, Array<{ name: string; content_base64: string }>>
}

export interface HazardCreateResult {
  record_id: string
  number: string
}

export interface HazardSyncResult {
  synced_tables: number
  failed: string[]
  synced_at: string | null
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

async function writeHazard(path: string, method: "PUT" | "POST", body: unknown): Promise<Record<string, unknown>> {
  const headers = await getAuthHeaders()
  headers["X-Dazah-Page-Key"] = PAGE_KEY
  const response = await fetch(serverApiUrl(path), {
    method,
    headers,
    body: JSON.stringify(body),
    cache: "no-store",
  })
  await requireActionResponse(response, HAZARD_ERRORS)
  return readData(await response.json().catch(() => null))
}

function catalogTables(value: unknown): HazardCatalogTable[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (!isRecord(item) || typeof item.table_id !== "string" || !item.table_id) return []
    const tableName = typeof item.table_name === "string" && item.table_name ? item.table_name : item.table_id
    return [{ table_id: item.table_id, table_name: tableName }]
  })
}

function savedTables(value: unknown): HazardSavedTable[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    if (!isRecord(item) || typeof item.table_id !== "string" || typeof item.tab_name !== "string") return []
    if (!item.table_id || !item.tab_name) return []
    return [{ table_id: item.table_id, tab_name: item.tab_name }]
  })
}

export async function resolveEnvironmentHazardLedger(url: string): Promise<ServerActionResult<HazardResolveResult>> {
  return serverActionResult("resolveEnvironmentHazardLedger", async () => {
    const data = await writeHazard("/environment/hazards/resolve", "POST", { url })
    return {
      app_token: typeof data.app_token === "string" ? data.app_token : "",
      table_id: typeof data.table_id === "string" ? data.table_id : null,
      tables: catalogTables(data.tables),
    }
  }, "解析多维表格未完成，请稍后重试")
}

export async function saveEnvironmentHazardLedger(body: {
  app_token: string
  tables: HazardSavedTable[]
}): Promise<ServerActionResult<HazardConfigResult>> {
  return serverActionResult("saveEnvironmentHazardLedger", async () => {
    const data = await writeHazard("/environment/hazards/config", "PUT", body)
    return {
      app_token: typeof data.app_token === "string" ? data.app_token : "",
      tables: savedTables(data.tables),
      last_tested_at: typeof data.last_tested_at === "string" ? data.last_tested_at : null,
      last_test_status: typeof data.last_test_status === "string" ? data.last_test_status : "",
      last_test_error: typeof data.last_test_error === "string" ? data.last_test_error : "",
    }
  }, "保存隐患台账绑定未完成，请先刷新核对后再试")
}

export async function createEnvironmentHazardRecord(
  body: HazardCreateInput,
): Promise<ServerActionResult<HazardCreateResult>> {
  return serverActionResult("createEnvironmentHazardRecord", async () => {
    const headers = await getAuthHeaders()
    headers["X-Dazah-Page-Key"] = HAZARD_PAGE
    const response = await fetch(serverApiUrl("/environment/hazards/records"), {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      cache: "no-store",
    })
    await requireActionResponse(response, HAZARD_ERRORS)
    const data = readData(await response.json().catch(() => null))
    return {
      record_id: typeof data.record_id === "string" ? data.record_id : "",
      number: typeof data.number === "string" ? data.number : "",
    }
  }, "新建隐患未写入飞书，请稍后重试")
}

export async function syncEnvironmentHazardLedger(): Promise<ServerActionResult<HazardSyncResult>> {
  return serverActionResult("syncEnvironmentHazardLedger", async () => {
    const data = await writeHazard("/environment/hazards/sync", "POST", {})
    return {
      synced_tables: typeof data.synced_tables === "number" ? data.synced_tables : 0,
      failed: Array.isArray(data.failed) ? data.failed.filter((item): item is string => typeof item === "string") : [],
      synced_at: typeof data.synced_at === "string" ? data.synced_at : null,
      message: typeof data.message === "string" ? data.message : "",
    }
  }, "同步隐患台账未完成，请稍后重试")
}

export async function testEnvironmentHazardLedger(): Promise<ServerActionResult<HazardTestResult>> {
  return serverActionResult("testEnvironmentHazardLedger", async () => {
    const data = await writeHazard("/environment/hazards/test", "POST", {})
    return {
      success: data.success === true,
      message: typeof data.message === "string" ? data.message : "",
    }
  }, "测试隐患台账绑定未完成，请稍后重试")
}
