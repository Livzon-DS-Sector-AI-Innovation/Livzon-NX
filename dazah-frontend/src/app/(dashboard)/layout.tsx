import { AntdProvider } from "@/components/AntdProvider"
import { AppShell } from "@/components/layout/AppShell"
import { IdentityUnavailable } from "@/components/auth/IdentityUnavailable"
import { getCurrentSession } from "@/lib/auth"
import { redirect } from "next/navigation"
import { headers } from "next/headers"
import { expandEquipmentPagePermissions, getModuleByKey, getPageKeyByPath } from "@/lib/menu-config"
import { EQUIPMENT_CONSOLE_MODULE_HEADER, EQUIPMENT_MODULES, isEquipmentModule } from '@/lib/equipment-page-permissions'
import { PAGE_ACCESS_NOTICE_HEADER, QUERY_PERMISSION_REQUIRED } from '@/lib/page-access-notice'
import '@/lib/dayjs-config'
import MaintenanceBoundary from '@/components/shared/MaintenanceBoundary'

export const dynamic = 'force-dynamic'

export default async function DashboardLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />

  if (!user) {
    redirect('/login')
  }

  const requestHeaders = await headers()
  const isAccessNoticeRequest = requestHeaders.get(PAGE_ACCESS_NOTICE_HEADER) === QUERY_PERMISSION_REQUIRED
  const pathname = requestHeaders.get('X-Dazah-Page-Path') || ''
  const moduleKey = pathname.split('/')[1]
  const currentModule = getModuleByKey(moduleKey)
  const equipmentConsole = pathname === '/equipment'
  const consoleModule = requestHeaders.get(EQUIPMENT_CONSOLE_MODULE_HEADER)
  const pageKeys = equipmentConsole
    ? EQUIPMENT_MODULES.filter((item) => !isEquipmentModule(consoleModule) || item.module === consoleModule).map((item) => item.key)
    : [getPageKeyByPath(pathname, user.page_permissions)]
  const grants = moduleKey === 'equipment' ? expandEquipmentPagePermissions(user.page_permissions) : user.page_permissions
  const pagePolicyApplies = user.role !== 'admin' && Boolean(currentModule)
  const canRender = !pagePolicyApplies || pageKeys.some((pageKey) => {
    const grant = grants?.find((item) => item.page_key === pageKey)
    return grant?.permissions?.includes('access') && grant.permissions.includes('query')
  })

  return (
    <AntdProvider>
      <MaintenanceBoundary><AppShell user={user}>{isAccessNoticeRequest || canRender ? children : null}</AppShell></MaintenanceBoundary>
    </AntdProvider>
  )
}
