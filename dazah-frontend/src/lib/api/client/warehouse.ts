/**
 * 仓储模块 - 客户端 API（浏览器只读 GET，使用相对路径 /api/v1/...）
 * 缓存由 React Query 管理，不在此层设置 fetch cache。
 */

import type {
  WarehouseDashboardData,
  WarehouseDashboardGroup,
  WarehouseFeishuMaterialPageData,
  WarehouseHardwareCostAnomalyItem,
  WarehouseHardwareCostSummary,
  WarehouseInspectionOverview,
  WarehouseMaterialPageQueryParams,
  WarehousePageFeishuConfig,
  WarehousePageFeishuTablesBundle,
  WarehouseRecordDetail,
  WarehouseTrendAnomalyItem,
  WarehouseTrendProductLineItem,
  WarehouseTrendSummary,
} from '@/types/warehouse'
import { normalizeWarehouseDashboard } from '@/lib/warehouse-dashboard'
import { getModuleByKey, getPageKeyByPath, type SubMenuItem } from '@/lib/menu-config'

export async function fetchWarehouseDashboard(
  group: WarehouseDashboardGroup,
  force = false,
  detail = false
): Promise<WarehouseDashboardData> {
  const query = `group=${group}${force ? '&force=1' : ''}${detail ? '&detail=1' : ''}`
  const res = await fetch(`/api/v1/warehouse/dashboard?${query}`)
  if (!res.ok) {
    throw new Error('获取仓储仪表盘数据失败')
  }
  const body = await res.json()
  return normalizeWarehouseDashboard(group, body.data)
}

export async function fetchWarehouseInspectionProgressOverview(
  scope: 'raw' | 'product',
  days = 30
): Promise<WarehouseInspectionOverview> {
  const res = await fetch(
    `/api/v1/warehouse/inspection-progress/overview?scope=${scope}&days=${days}`
  )
  if (!res.ok) {
    throw new Error('获取检验进度数据失败')
  }
  const body = await res.json()
  return body.data as WarehouseInspectionOverview
}

export async function fetchWarehousePageFeishuConfigs(): Promise<WarehousePageFeishuConfig[]> {
  const res = await fetch('/api/v1/warehouse/page-feishu-configs')
  if (!res.ok) throw new Error('获取页面飞书配置失败')
  const body = await res.json()
  return body.data
}

/** 读取指定多维表格（支持 /wiki/ 链接）的子表列表，返回解析后的 app_token 与全部子表 */
export async function fetchWarehousePageFeishuConfigTables(
  appToken: string
): Promise<WarehousePageFeishuTablesBundle> {
  const res = await fetch(
    `/api/v1/warehouse/page-feishu-configs/tables?app_token=${encodeURIComponent(appToken)}`
  )
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(body?.message ?? `读取子表列表失败: ${res.status}`)
  }
  const body = await res.json()
  return body.data
}

/** 台账页入库/出库登记表单链接（仓储设置-页面映射维护；未配置为 null） */
export async function fetchWarehousePageFormLinks(
  pageKey: string
): Promise<{ inbound_form_url: string | null; outbound_form_url: string | null }> {
  const res = await fetch(
    `/api/v1/warehouse/material-pages/${pageKey}/form-links`,
    { cache: 'no-store' }
  )
  if (!res.ok) throw new Error('获取表单链接失败')
  const body = await res.json()
  return body.data
}

/** 首页快捷表单卡链接：仅含已配置表单的页面（page_key → 入库/出库链接） */
export async function fetchWarehouseHomeQuickFormLinks(): Promise<
  Record<string, { inbound_form_url: string | null; outbound_form_url: string | null }>
> {
  // 首页不是注册业务页，显式携带快捷卡目标台账（入库总账）的页面上下文
  const res = await fetch('/api/v1/warehouse/home-quick-form-links', {
    cache: 'no-store',
    headers: { 'X-Dazah-Page-Key': 'warehouse:materials:inbound-ledger' },
  })
  if (!res.ok) throw new Error('获取快捷表单链接失败')
  const body = await res.json()
  return body.data ?? {}
}

/** 人员姓名 → 飞书头像 URL 映射（人事-飞书联系人，在职），供文本人员字段渲染真实头像 */
export async function fetchWarehousePersonAvatarMap(): Promise<Record<string, string>> {
  const res = await fetch('/api/v1/warehouse/person-avatar-map')
  if (!res.ok) throw new Error('获取人员头像映射失败')
  const body = await res.json()
  return (body.data ?? {}) as Record<string, string>
}

export async function fetchWarehouseMaterialPage(
  pageKey: string,
  params?: WarehouseMaterialPageQueryParams,
  timeoutMs?: number
): Promise<WarehouseFeishuMaterialPageData> {
  const searchParams = new URLSearchParams()
  searchParams.set('page', String(params?.page ?? 1))
  searchParams.set('page_size', String(params?.page_size ?? 200))

  if (params?.source) {
    searchParams.set('source', params.source)
  }
  if (params?.force) {
    searchParams.set('force', '1')
  }
  if (params?.keyword) {
    searchParams.set('keyword', params.keyword)
  }
  if (params?.start_date) {
    searchParams.set('start_date', params.start_date)
  }
  if (params?.end_date) {
    searchParams.set('end_date', params.end_date)
  }
  if (params?.date_field) {
    searchParams.set('date_field', params.date_field)
  }
  if (params?.product) {
    searchParams.set('product', params.product)
  }
  if (params?.area) {
    searchParams.set('area', params.area)
  }
  if (params?.quality_status) {
    searchParams.set('quality_status', params.quality_status)
  }
  if (params?.warning_status) {
    searchParams.set('warning_status', params.warning_status)
  }
  if (params?.material_category) {
    searchParams.set('material_category', params.material_category)
  }
  if (params?.filters?.length) {
    searchParams.set('filters', JSON.stringify(params.filters))
  }

  const res = await fetch(
    `/api/v1/warehouse/material-pages/${pageKey}?${searchParams.toString()}`,
    {
      ...(timeoutMs ? { signal: AbortSignal.timeout(timeoutMs) } : {}),
    }
  )
  if (!res.ok) {
    throw new Error('获取仓储页面数据失败')
  }
  const body = await res.json()
  return body.data as WarehouseFeishuMaterialPageData
}

function getWarehouseRecordPermissionPageKey(pageKey: string): string | undefined {
  function findPage(items: SubMenuItem[]): string | undefined {
    for (const item of items) {
      if (item.feishuPageKey === pageKey && item.path) {
        return getPageKeyByPath(item.path)
      }
      const nested = item.children && findPage(item.children)
      if (nested) return nested
    }
  }
  return findPage(getModuleByKey('warehouse')?.children ?? [])
}

export async function fetchWarehouseRecordDetail(
  pageKey: string,
  recordId: string,
  timeoutMs?: number
): Promise<WarehouseRecordDetail> {
  // 仪表盘下钻仍停留在原页面，Referer 无法代表记录所属台账。
  // 复用菜单的稳定页面身份，后端继续校验该页面的查询权限和数据范围。
  const permissionPageKey = getWarehouseRecordPermissionPageKey(pageKey)
  if (!permissionPageKey) {
    throw new Error('仓储记录所属页面未登记，无法获取详情')
  }
  const res = await fetch(
    `/api/v1/warehouse/material-pages/${pageKey}/records/${recordId}`,
    {
      headers: { 'X-Dazah-Page-Key': permissionPageKey },
      ...(timeoutMs ? { signal: AbortSignal.timeout(timeoutMs) } : {}),
    }
  )
  if (res.status === 403) {
    throw new Error('无权查看该仓储记录详情，请确认所属台账的查询权限和数据范围')
  }
  if (!res.ok) {
    throw new Error('获取仓储记录详情失败')
  }
  const body = await res.json()
  return body.data as WarehouseRecordDetail
}

export async function fetchWarehouseTrendSummary(): Promise<WarehouseTrendSummary> {
  const res = await fetch('/api/v1/warehouse/ai/trend-summary')
  if (!res.ok) {
    throw new Error('获取仓储趋势概览失败')
  }
  const body = await res.json()
  return body.data as WarehouseTrendSummary
}

export async function fetchWarehouseTrendAnomalies(): Promise<WarehouseTrendAnomalyItem[]> {
  const res = await fetch('/api/v1/warehouse/ai/trend-anomalies')
  if (!res.ok) {
    throw new Error('获取仓储趋势异常失败')
  }
  const body = await res.json()
  return (body.data || []) as WarehouseTrendAnomalyItem[]
}

export async function fetchWarehouseTrendProductLines(): Promise<WarehouseTrendProductLineItem[]> {
  const res = await fetch('/api/v1/warehouse/ai/trend-product-lines')
  if (!res.ok) {
    throw new Error('获取产品线趋势失败')
  }
  const body = await res.json()
  return (body.data || []) as WarehouseTrendProductLineItem[]
}

export async function fetchWarehouseHardwareCostAnomalies(): Promise<WarehouseHardwareCostAnomalyItem[]> {
  const res = await fetch('/api/v1/warehouse/ai/hardware-cost-anomalies')
  if (!res.ok) {
    throw new Error('获取五金费用异常失败')
  }
  const body = await res.json()
  return (body.data || []) as WarehouseHardwareCostAnomalyItem[]
}

export type WarehouseLiquidWeighNotifySettings = {
  enabled: boolean
  enabled_at: string | null
  scale_base_url: string
  scale_username: string
  scale_organ_code: string
  scale_password_configured: boolean
  poll_interval_minutes: number
  recipient_open_ids: string[]
  recipient_chat_ids: string[]
}

export async function fetchWarehouseLiquidWeighNotifySettings(): Promise<WarehouseLiquidWeighNotifySettings> {
  const res = await fetch('/api/v1/warehouse/liquid-weigh-notify-settings')
  if (!res.ok) throw new Error('获取液体过磅通知设置失败')
  const body = await res.json()
  return body.data as WarehouseLiquidWeighNotifySettings
}

export async function fetchWarehouseLiquidWeighNotifyContacts(
  keyword: string
): Promise<Array<{ open_id: string; name: string }>> {
  const res = await fetch(
    `/api/v1/warehouse/liquid-weigh-notify-contacts?keyword=${encodeURIComponent(keyword)}`
  )
  if (!res.ok) throw new Error('搜索通知接收人失败')
  const body = await res.json()
  return (body.data || []) as Array<{ open_id: string; name: string }>
}

export async function fetchWarehouseHardwareCostSummary(): Promise<WarehouseHardwareCostSummary> {
  const res = await fetch('/api/v1/warehouse/ai/hardware-cost-summary')
  if (!res.ok) {
    throw new Error('获取五金费用概览失败')
  }
  const body = await res.json()
  return body.data as WarehouseHardwareCostSummary
}
