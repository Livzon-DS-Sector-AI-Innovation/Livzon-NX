"use client"

import { navigationFeedback } from "./NavigationFeedback"
import { Suspense, use, useEffect, useMemo, useRef, useState } from "react"
import { Drawer } from 'antd'
import { NavigationIcon } from "./NavigationIcon"
import Link from "next/link"
import { usePathname, useSelectedLayoutSegment } from "next/navigation"
import { AgentFloatingEntry } from "@/components/agent/AgentFloatingEntry"
import { MappedMenuPageGate } from "@/components/feishu-data"
import {
  expandEquipmentPagePermissions,
  getAuthorizedPageMenus,
  getModuleByKey,
  getPageKeyByPath,
  getAdminNavigationMenus,
  type ModuleMenu,
} from "@/lib/menu-config"
import { hasAnyEquipmentModuleAccess } from "@/lib/equipment-page-permissions"
import { PAGE_ACCESS_NOTICE_SEGMENT, QUERY_PERMISSION_REQUIRED } from '@/lib/page-access-notice'
import { useWorkFolders } from "./workFolderContext"
import { WorkFolderProvider } from "./WorkFolderProvider"
import { FeedbackTrigger } from "./feedbackTrigger"
import { TopNav } from "./TopNav"
import { SettingsSectionsProvider } from "../settings/SettingsSegmentedNav"
import { SettingsBreadcrumb } from "../settings/SettingsNavigation"
import { Sidebar } from "./Sidebar"
import glass from "./Glass.module.css"
import { FolderTools, PageHistory } from "./WorkFolderRail"
import { PageNavigation } from "./PageNavigation"
import { getNavigationHierarchy } from "./navigationHierarchy"
import { PageAccessNotice } from './PageAccessNotice'
import noticeStyles from './PageAccessNotice.module.css'
import type { User } from "@/types/user"
import { isSystemAdministrator } from "@/lib/administrator-role"
import { useAuthStore } from "@/stores/auth"
import { ImpersonationBanner } from '@/components/auth/ImpersonationBanner'

interface AppShellProps {
  children: React.ReactNode
  user: User
}

function MobileModuleMenu({ label, user, modules, noticeOnly }: { label: string; user: User; modules: ModuleMenu[]; noticeOnly: boolean }) {
  const [open, setOpen] = useState(false)
  const work = useWorkFolders()
  const dragging = Boolean(work?.dragging)
  useEffect(() => {
    if (!open) return
    const desktop = window.matchMedia("(min-width: 701px)")
    const closeOnDesktop = () => { if (desktop.matches) setOpen(false) }
    desktop.addEventListener("change", closeOnDesktop)
    return () => desktop.removeEventListener("change", closeOnDesktop)
  }, [open])
  useEffect(() => {
    if (!dragging || !window.matchMedia("(max-width: 700px)").matches) return
    const frame = requestAnimationFrame(() => setOpen(true))
    return () => cancelAnimationFrame(frame)
  }, [dragging])

  return (
    <div data-agent-private className={`min-[701px]:hidden ${noticeOnly ? noticeStyles.noticeMenu : ''}`}>
      <button type="button" className={glass.mobileMenu} aria-label={label} aria-haspopup="dialog" aria-expanded={open}
        onClick={() => setOpen(true)}>
        <NavigationIcon name="menu" />
        <span>菜单</span>
      </button>
      <Drawer title={label} placement="left" size={280} styles={{
        header: { position: "absolute", top: 6, right: 2, padding: 0, border: 0, zIndex: 2 },
        title: { display: "none" },
        body: { padding: 0, display: "flex" },
      }} open={open} onClose={() => setOpen(false)} destroyOnHidden>
        <Suspense fallback={null}><Sidebar closeDrawer={() => setOpen(false)} user={user} modules={modules} /></Suspense>
      </Drawer>
    </div>
  )
}

export function AppShell({ children, user }: AppShellProps) {
  const feedback = useRef<(() => void) | null>(null)
  // Keep the server-rendered workspace visible while the simulated view folds away.
  if (typeof document !== 'undefined' && document.workspaceRestoreFinished) {
    use(document.workspaceRestoreFinished)
  }

  const setUser = useAuthStore((state) => state.setUser)

  useEffect(() => {
    setUser({
      id: user.id,
      name: user.name,
      department: user.department,
      role: user.role,
      roles: user.roles,
      permissions: user.permissions,
      page_permissions: user.page_permissions,
      page_permission_rollouts: user.page_permission_rollouts,
      grant_version: user.grant_version,
    })
    return () => setUser(null)
  }, [setUser, user])

  const pathname = usePathname()
  const isAccessNoticeRoute = useSelectedLayoutSegment() === PAGE_ACCESS_NOTICE_SEGMENT
  const moduleKey = pathname.split("/")[1]
  const currentModule = getModuleByKey(moduleKey)
  // 系统管理员不依赖逐项授权；普通用户缺失授权仍保持默认拒绝。
  const authorizedModules = useMemo(() => user.role === 'admin'
    ? getAdminNavigationMenus()
    : getAuthorizedPageMenus(
        user.module_codes,
        user.page_permissions,
      ), [user])
  const isModuleDenied = Boolean(
    currentModule &&
      user.role !== 'admin' &&
      !authorizedModules.some(
        (module) => module.moduleCode === currentModule.moduleCode,
      ),
  )
  const currentPageKey = getPageKeyByPath(pathname, user.page_permissions)
  const nativeEnergyPage = currentModule?.moduleCode === 'energy' && new Set([
    'energy:ledger-overview', 'energy:reports',
    'energy:settings',
  ]).has(currentPageKey ?? '')
  const settingsPage = pathname === "/settings" && isSystemAdministrator(user)
  const showMobileMenu = settingsPage || nativeEnergyPage || isAccessNoticeRoute || Boolean(currentModule)
  const mobileMenuLabel = settingsPage ? '系统设置菜单' : nativeEnergyPage ? '能源菜单' : `${currentModule?.label ?? '模块'}菜单`
  // 展开旧「车间×功能」叶授权后查找；设备统一工作台按任一功能模块授权放行
  const pageGrant = expandEquipmentPagePermissions(user.page_permissions).find(
    (grant) => grant.page_key === currentPageKey,
  )
  const consoleAccess = currentPageKey === 'equipment:console'
    && hasAnyEquipmentModuleAccess(user)
  const isPageDenied = Boolean(
    user.role !== 'admin' &&
      !consoleAccess &&
      (!currentPageKey || !pageGrant?.permissions?.includes("access")),
  )
  const isQueryDenied = Boolean(
    user.role !== 'admin' &&
      pageGrant?.permissions?.includes("access") &&
      !pageGrant.permissions.includes("query"),
  )
  const pageContextPath = currentPageKey && !isModuleDenied && !isPageDenied
    && !isQueryDenied && !isAccessNoticeRoute && moduleKey !== 'system'
    && !pathname.split('/').includes('settings') ? pathname : undefined
  const pageContextName = pageContextPath && currentModule
    ? getNavigationHierarchy(currentModule, pageContextPath).levels.at(-1)?.label : undefined

  if (/^\/system\/roles\/[^/]+\/page-permissions$/.test(pathname) && isSystemAdministrator(user)) {
    return <main className={`${noticeStyles.content} h-dvh overflow-hidden`}>{children}</main>
  }

  return (
    <WorkFolderProvider
      key={JSON.stringify([user.id, user.grant_version, user.role, user.impersonation?.expires_at])}
      user={user}
      modules={authorizedModules}
    >
      <FeedbackTrigger.Provider value={feedback}>
        <SettingsSectionsProvider>
          <div className={`${glass.shell} ${glass.theme}`}>
            <TopNav user={user} modules={authorizedModules} impersonationNotice={user.impersonation && (
              <ImpersonationBanner inToolbar name={user.name} expiresAt={user.impersonation.expires_at} />
            )} />
            <div className={`${noticeStyles.workspace} contents`}>
              <div className={`${noticeStyles.sidebar} ${glass.sidebar} ${showMobileMenu ? 'hidden min-[701px]:flex' : 'flex'} shrink-0`}>
                <Suspense
                  fallback={
                    <aside className="w-56 shrink-0 border-r border-[var(--color-hairline)] bg-[var(--color-canvas)]" />
                  }
                >
                  <Sidebar user={user} modules={authorizedModules} />
                </Suspense>
              </div>
              <div onClickCapture={navigationFeedback} className={glass.bar}>
                <MobileModuleMenu key={pathname} label={mobileMenuLabel} user={user} modules={authorizedModules} noticeOnly={!showMobileMenu} />
                <PageHistory />
                {!isModuleDenied && !isPageDenied && <Suspense fallback={null}>
                  {settingsPage ? <SettingsBreadcrumb /> : <PageNavigation modules={authorizedModules} />}
                </Suspense>}
                <FolderTools />
              </div>
              <main
                data-agent-page={pageContextPath}
                className={`${noticeStyles.content} ${glass.content}`}
              >
                {isModuleDenied ? (
                  <section className="mx-auto flex min-h-full max-w-xl items-center justify-center">
                    <div className="w-full rounded-[var(--rounded-lg)] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-8 text-center">
                      <h1 className="text-[22px] font-semibold text-[var(--color-charcoal)]">
                        暂无模块访问权限
                      </h1>
                      <p className="mt-3 text-[14px] leading-6 text-[var(--color-steel)]">
                        当前账号在“{currentModule?.label}”中没有可访问页面，请联系管理员调整角色或页面授权。
                      </p>
                    </div>
                  </section>
                ) : isPageDenied ? (
                  <section className="mx-auto flex min-h-full max-w-xl items-center justify-center">
                    <div className="w-full rounded-[var(--rounded-lg)] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-8 text-center">
                      <h1 className="text-[22px] font-semibold text-[var(--color-charcoal)]">
                        暂无页面访问权限
                      </h1>
                      <p className="mt-3 text-[14px] leading-6 text-[var(--color-steel)]">
                        当前账号未获得此菜单页面的访问权限，请联系管理员调整页面授权。
                      </p>
                      {user.role === "admin" && (
                        <Link
                          href="/settings"
                          className="mt-5 inline-flex rounded-[var(--rounded-sm)] bg-[var(--color-primary)] px-4 py-2 text-[14px] font-medium text-white transition-colors hover:bg-[var(--color-primary-pressed)]"
                        >
                          前往系统设置
                        </Link>
                      )}
                    </div>
                  </section>
                ) : (
                  <>
                    {isAccessNoticeRoute ? children : isQueryDenied ? <PageAccessNotice reason={QUERY_PERMISSION_REQUIRED} /> : (
                      <MappedMenuPageGate moduleCode={currentModule?.moduleCode}>
                        {children}
                      </MappedMenuPageGate>
                    )}
                  </>
                )}
              </main>
            </div>
            <AgentFloatingEntry page={pageContextPath ? {
              path: pageContextPath, name: pageContextName ?? '当前业务页面',
            } : undefined} />
          </div>
        </SettingsSectionsProvider>
      </FeedbackTrigger.Provider>
    </WorkFolderProvider>
  )
}
