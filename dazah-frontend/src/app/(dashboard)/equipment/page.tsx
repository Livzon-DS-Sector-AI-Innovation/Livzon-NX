import { redirect } from 'next/navigation'
import { IdentityUnavailable } from '@/components/auth/IdentityUnavailable'
import { getCurrentSession } from '@/lib/auth'
import { WorkshopNavBlocks } from '@/components/equipment'
import { EquipmentQueryFailure } from '@/components/equipment/EquipmentQueryFailure'
import { WorkshopDirectoryNotice } from '@/components/equipment/WorkshopDirectoryNotice'
import {
  EQUIPMENT_MODULES,
  EQUIPMENT_PAGE_KEYS,
  firstAccessibleEquipmentModule,
  isEquipmentModule,
  visibleEquipmentWorkshops,
} from '@/lib/equipment-page-permissions'
import { readEnabledEquipmentWorkshops } from '@/lib/equipment-workshop-registry'
import { equipmentWorkshopCode, isEquipmentWorkshopCode } from '@/types/equipment-workshops'
import AssetsView from './_modules/assets-view'
import InspectionView from './_modules/inspection-view'
import RepairView from './_modules/repair-view'
import SummaryView from './_modules/summary-view'

export const dynamic = 'force-dynamic'

const DEFAULT_WORKSHOP_CODE = '201-1'

// 设备管理工作台：车间块行 + 左侧菜单选定的功能模块（巡检 / 检修 / 台账）。
// URL 组合 /equipment?workshop=<车间>&module=<模块>；左侧菜单切换模块时
// 沿用当前车间。未带（或带了无效的）模块参数时，落到当前用户首个有权限的模块。
export default async function EquipmentConsolePage({
  searchParams,
}: {
  searchParams: Promise<{ workshop?: string | string[]; module?: string | string[]; downtime?: string; month?: string }>
}) {
  const { workshop, module: moduleParam, downtime, month } = await searchParams
  const eventId = typeof downtime === 'string' && /^[0-9a-f-]{36}$/i.test(downtime) ? downtime : undefined
  const eventMonth = typeof month === 'string' && /^\d{4}-(0[1-9]|1[0-2])-01$/.test(month) ? month : undefined
  const selectedModule = typeof moduleParam === 'string' ? moduleParam : undefined
  const requestedCode = isEquipmentWorkshopCode(workshop) ? equipmentWorkshopCode(workshop) : undefined
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />
  if (!isEquipmentModule(selectedModule)) {
    const query = new URLSearchParams({ module: firstAccessibleEquipmentModule(user) })
    if (requestedCode) query.set('workshop', requestedCode)
    redirect(`/equipment?${query.toString()}`)
  }
  if (!user) return <EquipmentQueryFailure status={401} />

  const pageKey = EQUIPMENT_MODULES.find((item) => item.module === selectedModule)?.key ?? EQUIPMENT_PAGE_KEYS.inspection
  const allowedCodes = visibleEquipmentWorkshops(user, pageKey)
  if (allowedCodes?.length === 0) return <EquipmentQueryFailure status={403} />
  if (selectedModule !== 'summary' && requestedCode && allowedCodes && !allowedCodes.includes(requestedCode)) {
    return <EquipmentQueryFailure status={403} />
  }

  const registry = await readEnabledEquipmentWorkshops()
  if (registry.status === 'denied') return <EquipmentQueryFailure status={registry.httpStatus} />

  const enabled = registry.status === 'ready' ? registry.workshops : null
  const visibleWorkshops = enabled?.filter(({ code }) => allowedCodes == null || allowedCodes.includes(code)) ?? null
  if (enabled?.length && visibleWorkshops?.length === 0) return <EquipmentQueryFailure status={403} />

  if (selectedModule === 'summary') {
    return (
      <>
        {visibleWorkshops === null && <WorkshopDirectoryNotice status="unavailable" />}
        <SummaryView key={eventId ?? 'summary'} workshops={visibleWorkshops} initialDowntime={eventId} initialMonth={eventMonth} />
      </>
    )
  }

  if (visibleWorkshops === null) return <WorkshopDirectoryNotice status="unavailable" />
  if (enabled?.length === 0) return <WorkshopDirectoryNotice status="empty" />

  const selected = requestedCode
    ? visibleWorkshops.find(({ code }) => code === requestedCode)
    : visibleWorkshops.find(({ code }) => code === DEFAULT_WORKSHOP_CODE) ?? visibleWorkshops[0]

  return (
    <>
      <WorkshopNavBlocks workshops={visibleWorkshops} selectedCode={selected?.code} restoreSelection={workshop === undefined} />
      {!selected && <WorkshopDirectoryNotice status="missing" />}
      {selected && selectedModule === 'assets' && <AssetsView workshopCode={selected.code} />}
      {selected && selectedModule === 'inspection' && (
        <InspectionView workshopCode={selected.code} workshopLabel={selected.name} />
      )}
      {selected && selectedModule === 'maintenance' && (
        <RepairView workshopCode={selected.code} workshopLabel={selected.name} />
      )}
    </>
  )
}
