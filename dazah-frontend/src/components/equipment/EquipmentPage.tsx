'use client'

import { useSaveField, useViewFields, useViewState, view } from '@/components/shared/PageViewState'
import { getUserErrorMessage } from '@/lib/user-error'
import { useEffect, useCallback, useMemo, useState } from 'react'
import { App, Button } from 'antd'
import { QrcodeOutlined, ReloadOutlined } from '@ant-design/icons'
import type { EquipmentStatus, EquipmentListResponse, EquipmentStatistics, DepartmentOption } from '@/types/equipment'
import { useEquipmentStore } from '@/stores/equipment'
import { fetchEquipmentsClient, fetchEquipmentStatisticsClient, fetchCategoriesClient, fetchLocationsClient, fetchDepartmentsClient } from '@/lib/api/equipment-client'

import { fetchEquipmentQrcodePdf } from '@/lib/api/client/equipmentQrcode'
import { equipmentLedgerPath, EQUIPMENT_LEDGER_PAGE_SIZE, type EquipmentLedgerFilters } from '@/lib/api/equipment-ledger'
import { ActionRequestError } from '@/lib/server-action-result'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { EquipmentTable } from './EquipmentTable'
import { EquipmentDrawer } from './EquipmentDrawer'
import { RepairDrawer } from './RepairDrawer'

interface EquipmentPageProps {
  workshopCode: string
  initialLedger: EquipmentListResponse | null
  initialStatistics: EquipmentStatistics | null
  initialDepartments: DepartmentOption[] | null
}

function useLedgerRead<T>(
  key: string,
  initial: T | null,
  request: (signal: AbortSignal) => Promise<T>,
  scope = key,
) {
  const [response, setResponse] = useState<{ key: string; scope: string; data?: T; status?: number }>()

  useEffect(() => {
    if (initial !== null) return
    const controller = new AbortController()
    const { signal } = controller
    const load = async () => {
      await Promise.resolve()
      if (signal.aborted) return
      try {
        const data = await request(signal)
        if (!signal.aborted) setResponse({ key, scope, data })
      } catch (error) {
        if (!signal.aborted) setResponse({ key, scope, status: error instanceof ActionRequestError ? error.status : 503 })
      }
    }
    void load()
    return () => controller.abort()
  }, [initial, key, request, scope])

  const current = response?.key === key ? response : undefined
  return {
    data: initial ?? current?.data,
    status: initial === null ? current?.status : undefined,
    loading: initial === null && !current,
    previousData: response?.scope === scope ? response.data : undefined,
  }
}

// 状态筛选按钮配置：点击筛选、再点取消
const STATUS_FILTERS = [
  { key: '' as const, label: '总数', dotColor: '#787671' },
  { key: '在用' as const, label: '在用', dotColor: '#1aae39' },
  { key: '维修中' as const, label: '维修中', dotColor: '#dd5b00' },
  { key: '停用' as const, label: '停用', dotColor: '#787671' },
]

function useLedgerFilters() {
  const fields = useViewFields()
  const store = useEquipmentStore()
  const [keyword, setKeyword] = useViewState<string>('keyword', '', view.text)
  const [selectedCategory, setSelectedCategory] = useViewState<string | null>('category', null, view.text)
  const [selectedLocation, setSelectedLocation] = useViewState<string | null>('location', null, view.text)
  const [departmentFilter, setDepartmentFilter] = useViewState<string | null>('department', null, view.text)
  const [statusFilter, setStatusFilter] = useViewState<EquipmentStatus | ''>('status', '', {
    ...view.choice(['在用', '备用', '维修中', '停用', '报废']), write: value => value || undefined,
  })
  if (!fields) return store
  return {
    keyword, selectedCategory, selectedLocation, departmentFilter, statusFilter,
    setKeyword, setSelectedCategory, setSelectedLocation, setDepartmentFilter, setStatusFilter,
    resetFilters() {
      setKeyword('')
      setSelectedCategory(null)
      setSelectedLocation(null)
      setDepartmentFilter(null)
      setStatusFilter('')
    },
  }
}

export function EquipmentPage({
  workshopCode,
  initialLedger,
  initialStatistics,
  initialDepartments,
}: EquipmentPageProps) {
  const {
    failureCodes,
    setDepartments,
    setCategories,
    setLocations,
    closeEquipmentDrawer,
    closeRepairDrawer,
  } = useEquipmentStore()

  const fields = useViewFields()
  const controls = useLedgerFilters()
  const { selectedCategory, selectedLocation, departmentFilter, statusFilter, keyword, setStatusFilter, resetFilters } = controls
  const filters = useMemo<EquipmentLedgerFilters>(() => ({
    workshop: workshopCode,
    category_id: selectedCategory,
    location_id: selectedLocation,
    department_id: departmentFilter,
    status: statusFilter || undefined,
    keyword: keyword || undefined,
  }), [workshopCode, selectedCategory, selectedLocation, departmentFilter, statusFilter, keyword])
  const scope = equipmentLedgerPath(filters)
  const hasActiveFilters = Boolean(selectedCategory || selectedLocation || departmentFilter || statusFilter || keyword)
  const [pagination, setPagination] = useState(() => ({
    scope,
    page: view.page.read(fields?.get('page') ?? '') ?? 1,
    pageSize: view.size.read(fields?.get('size') ?? '') ?? EQUIPMENT_LEDGER_PAGE_SIZE,
  }))
  const { pageSize } = pagination
  const page = pagination.scope === scope ? pagination.page : 1
  useSaveField('page', page > 1 ? String(page) : undefined)
  useSaveField('size', pageSize !== EQUIPMENT_LEDGER_PAGE_SIZE ? String(pageSize) : undefined)
  if (pagination.scope !== scope) setPagination({ scope, page: 1, pageSize })

  const [ledgerRevision, setLedgerRevision] = useState(0)
  const [statisticsRevision, setStatisticsRevision] = useState(0)
  const listParams = useMemo(() => ({ ...filters, page, page_size: pageSize }), [filters, page, pageSize])
  const requestLedger = useCallback((signal: AbortSignal) => fetchEquipmentsClient(listParams, signal), [listParams])
  const requestStatistics = useCallback((signal: AbortSignal) => fetchEquipmentStatisticsClient(workshopCode, signal), [workshopCode])
  const ledger = useLedgerRead(
    `${equipmentLedgerPath(listParams)}#${ledgerRevision}`,
    !hasActiveFilters && page === 1 && pageSize === EQUIPMENT_LEDGER_PAGE_SIZE && ledgerRevision === 0 ? initialLedger : null,
    requestLedger,
    scope,
  )
  const statistics = useLedgerRead(
    `${workshopCode}#${statisticsRevision}`,
    statisticsRevision === 0 ? initialStatistics : null,
    requestStatistics,
  )

  const equipments = ledger.data?.items ?? []
  const total = ledger.status ? 0 : ledger.data?.total ?? ledger.previousData?.total ?? (!hasActiveFilters ? initialLedger?.total : undefined) ?? 0
  const [qrcodeExporting, setQrcodeExporting] = useState(false)
  const { canExport, canOperate } = usePagePermissions('equipment:assets')
  const { message } = App.useApp()

  const handleExportQrcode = useCallback(async () => {
    if (qrcodeExporting) return
    setQrcodeExporting(true)
    try {
      await fetchEquipmentQrcodePdf(workshopCode)
      message.success('设备报修码 PDF 已开始下载')
    } catch (error) {
      message.error(getUserErrorMessage(error instanceof Error ? error.message : '设备码导出失败'))
    } finally {
      setQrcodeExporting(false)
    }
  }, [qrcodeExporting, workshopCode, message])

  // Reference options are shared with the drawers and the import form.
  useEffect(() => {
    let active = true
    const apply = <T,>(set: (value: T) => void) => (value: T) => { if (active) set(value) }
    const { categories, locations } = useEquipmentStore.getState()
    if (!categories.length) void fetchCategoriesClient().then(apply(setCategories)).catch(() => {})
    if (!locations.length) void fetchLocationsClient().then(apply(setLocations)).catch(() => {})
    setDepartments(initialDepartments ?? [])
    if (initialDepartments === null) void fetchDepartmentsClient().then(apply(setDepartments)).catch(() => {})
    return () => { active = false }
  }, [initialDepartments, setCategories, setDepartments, setLocations])

  useEffect(() => {
    return () => {
      closeEquipmentDrawer()
      closeRepairDrawer()
    }
  }, [closeEquipmentDrawer, closeRepairDrawer, workshopCode])

  const refresh = () => {
    setPagination({ scope, page: 1, pageSize })
    setLedgerRevision((revision) => revision + 1)
    setStatisticsRevision((revision) => revision + 1)
  }

  return (
    <div className="flex flex-col gap-3" style={{ height: 'calc(100vh - 210px)', minHeight: 400 }}>
      {/* 状态筛选按钮行 */}
      <div className="flex items-center gap-3 flex-wrap">
        {STATUS_FILTERS.map(({ key, label, dotColor }) => {
          const isActive = statusFilter === key
          const currentStats = statistics.data
          const value = currentStats ? (key === '' ? currentStats.total : currentStats.by_status[key] ?? 0) : '—'
          return (
            <button
              key={key || 'all'}
              type="button"
              onClick={() => setStatusFilter(key)}
              aria-pressed={isActive}
              style={{
                display: 'inline-flex', alignItems: 'center', gap: 6,
                cursor: 'pointer',
                background: isActive ? 'var(--color-primary-soft)' : 'transparent',
                border: isActive ? '1px solid var(--color-primary)' : '1px solid transparent',
                borderRadius: 20, padding: '4px 14px',
                fontSize: 13, fontWeight: isActive ? 600 : 400,
                color: isActive ? 'var(--color-charcoal)' : 'var(--color-steel)',
                transition: 'all 0.15s ease', fontFamily: 'inherit',
              }}
            >
              <span style={{ width: 8, height: 8, borderRadius: '50%', backgroundColor: dotColor, flexShrink: 0 }} />
              {label}
              <span className="ml-0.5 font-semibold text-[var(--color-charcoal)]">{value}</span>
            </button>
          )
        })}
        {hasActiveFilters && (
          <Button
            type="text" size="small" icon={<ReloadOutlined />}
            onClick={resetFilters}
            className="text-[var(--color-steel)]"
          >
            重置筛选
          </Button>
        )}
        <div style={{ flex: 1 }} />
        {canExport && <Button
          size="small" icon={<QrcodeOutlined />}
          loading={qrcodeExporting}
          onClick={() => { void handleExportQrcode() }}
        >
          导出设备码
        </Button>}
      </div>

      {statistics.status && (
        <div className="flex flex-wrap items-center gap-2">
          <PlatformNotice className="min-w-0 flex-1" type="warning" showRulesLink={false}
            title={statistics.status === 401 || statistics.status === 403
              ? getUserErrorMessage(undefined, undefined, statistics.status) : '暂时无法读取设备统计。'}
          />
          <Button size="small" onClick={() => setStatisticsRevision((revision) => revision + 1)}>重试统计</Button>
        </div>
      )}
      {ledger.status && (
        <div className="flex flex-wrap items-center gap-2">
          <PlatformNotice className="min-w-0 flex-1" type="error" showRulesLink={false}
            title={ledger.status === 401 || ledger.status === 403
              ? getUserErrorMessage(undefined, undefined, ledger.status) : '暂时无法读取设备台账。'}
          />
          <Button size="small" onClick={() => setLedgerRevision((revision) => revision + 1)}>重试台账</Button>
        </div>
      )}

      {/* 表格（含搜索/下拉筛选/操作按钮） */}
      <EquipmentTable
        controls={controls}
        loading={ledger.loading}
        equipments={equipments}
        total={total}
        page={page}
        pageSize={pageSize}
        onPageChange={(nextPage, nextSize) => setPagination({ scope, page: pageSize === nextSize ? nextPage : 1, pageSize: nextSize })}
        onRefresh={refresh}
        workshopCode={workshopCode}
      />

      {/* 抽屉 */}
      {canOperate && <EquipmentDrawer workshopCode={workshopCode} onRefresh={refresh} />}
      {canOperate && <RepairDrawer
        equipments={equipments.map(e => ({
          id: e.id, equipment_no: e.equipment_no, name: e.name, importance: e.importance,
        }))}
        symptoms={failureCodes.symptoms}
        onRefresh={refresh}
      />}
    </div>
  )
}
