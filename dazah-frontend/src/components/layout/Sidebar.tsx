"use client"

import { navigationFeedback } from "./NavigationFeedback"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { useEffect, useMemo, useState } from "react"
import { Menu } from "antd"
import type { MenuProps } from "antd"
import type { ModuleMenu, SubMenuItem } from "@/lib/menu-config"
import { canManageProcurementImports } from "@/lib/menu-config"
import { LoadingOutlined, MenuFoldOutlined, MenuUnfoldOutlined } from "@ant-design/icons"
import type { User } from "@/types/user"
import { isSystemAdministrator } from "@/lib/administrator-role"
import { SettingsNavigation } from "../settings/SettingsNavigation"
import { SystemSettings } from "./SystemSettings"
import { NavigationProfile } from "./NavigationProfile"
import { requestSidebarNavigation } from "@/lib/sidebar-navigation"
import { Bookmark, FolderFooter, FolderRail, FolderSwitch } from "./WorkFolderRail"
import { useWorkFolders, type WorkFolders } from "./workFolderContext"
import folderStyles from "./WorkFolders.module.css"
import { NavigationGlass, Reflection } from "./NavigationGlass"
import { NavigationIcon } from "./NavigationIcon"
import glass from "./Glass.module.css"

type MenuItem = Required<MenuProps>['items'][number]
const settingsModule: ModuleMenu = {
  key: "settings", moduleCode: "system", label: "系统设置", path: "/settings", icon: "settingsGear", children: [],
}
const dashboardModules = new Set(['registration', 'quality', 'hr', 'warehouse'])

function parseMenuPath(path: string): { pathname: string; query: URLSearchParams } {
  const [pathname, queryString = ""] = path.split("?")
  return { pathname, query: new URLSearchParams(queryString) }
}

function queryContains(current: URLSearchParams, expected: URLSearchParams): boolean {
  for (const [key, value] of expected.entries()) {
    if (current.get(key) !== value) return false
  }
  return true
}

function matchesMenuPath(itemPath: string, pathname: string, query: URLSearchParams): boolean {
  const parsed = parseMenuPath(itemPath)
  if (parsed.query.size > 0) {
    return pathname === parsed.pathname && queryContains(query, parsed.query)
  }
  return pathname === parsed.pathname || pathname.startsWith(parsed.pathname + "/")
}

// ── 构建 key → 菜单项映射（叶子节点 key 唯一，path 可重复）──
function buildKeyItemMap(items: SubMenuItem[]): Map<string, SubMenuItem> {
  const map = new Map<string, SubMenuItem>()
  for (const item of items) {
    if (item.children && item.children.length > 0) {
      const childMap = buildKeyItemMap(item.children)
      childMap.forEach((value, key) => map.set(key, value))
    }
    // 叶子与带 path 的父级（如仓储三个仪表盘入口）均可点击导航
    if (item.path) {
      map.set(item.key, item)
    }
  }
  return map
}

// ── 解析点击目标：沿用入口声明的当前地址参数 ──
// 如设备工作台的三个功能入口都带 ?workshop=，切换功能时保持当前车间
function resolveTargetPath(item: SubMenuItem, query: URLSearchParams): string | undefined {
  if (!item.path) return undefined
  const parsed = parseMenuPath(item.path)
  for (const key of item.carryQuery ?? []) {
    const current = query.get(key)
    if (current !== null && !parsed.query.has(key)) parsed.query.set(key, current)
  }
  return parsed.query.size > 0 ? `${parsed.pathname}?${parsed.query.toString()}` : parsed.pathname
}

// ── 递归构建 Ant Design 菜单项 ──
function buildMenuItems(
  items: SubMenuItem[],
  moduleKey: string,
  prefetchPath?: (path: string) => void,
  onParentNavigate?: (path: string) => void,
  targetKey?: string,
  work?: WorkFolders | null,
  parent = moduleKey,
  depth = 0,
): MenuItem[] {
  return items.map((item) => {
    const id = parent + ":" + item.key
    const page = work?.pages.get(id)
    const className = item.key === targetKey ? "glass-target" : undefined
    if (item.children && item.children.length > 0) {
      const directDashboard = depth === 0 && item.dashboard && Boolean(item.path)
      const expandOnly = depth === 0 && dashboardModules.has(moduleKey) && !directDashboard
      const label =
        item.path && !item.disabled && !expandOnly ? (
          <span
            data-work-page={page?.id}
            role="link"
            tabIndex={0}
            aria-label={`打开${item.label}${directDashboard ? '仪表盘' : '页面'}`}
            className="inline-flex w-full min-w-0 items-center rounded-[var(--rounded-sm)] focus-visible:outline-2 focus-visible:outline-[var(--color-primary)]"
            onClick={(event) => {
              event.stopPropagation()
              onParentNavigate?.(item.path)
            }}
            onKeyDown={(event) => {
              if (event.key !== 'Enter' && event.key !== ' ') return
              event.preventDefault()
              event.stopPropagation()
              onParentNavigate?.(item.path)
            }}
            onFocus={() => prefetchPath?.(item.path)}
            onMouseEnter={() => prefetchPath?.(item.path)}
          >
            <span className="min-w-0 truncate">{item.label}</span>
          </span>
        ) : (
          item.label
        )
      return {
        key: item.key,
        className,
        label,
        children: buildMenuItems(item.children, moduleKey, prefetchPath, onParentNavigate, targetKey, work, id, depth + 1),
      }
    }
    const leaf: MenuItem & { "aria-label"?: string } = {
      key: item.key,
      className,
      "aria-label": page ? item.label : undefined,
      label:
        item.path && !item.disabled ? (
          <span className={page ? folderStyles.menuRow : undefined}>
            <span
              data-work-page={page?.id}
              onFocus={() => prefetchPath?.(item.path)}
              onMouseEnter={() => prefetchPath?.(item.path)}
            >
              {item.label}
            </span>
            {work && page && <Bookmark work={work} page={page} />}
          </span>
        ) : (
          item.label
        ),
    }
    if (item.disabled) {
      leaf.disabled = true
    }
    return leaf
  })
}

// ── 收集所有可导航节点（叶子 + 带 path 的父级，跳过 disabled 和空 path）──
function collectNavigableItems(items: SubMenuItem[]): SubMenuItem[] {
  return items.flatMap((item) => {
    if (item.children && item.children.length > 0) {
      const parents = !item.disabled && item.path ? [item] : []
      return [...parents, ...collectNavigableItems(item.children)]
    }
    if (item.disabled || !item.path) return []
    return [item]
  })
}

// ── 查找当前路径匹配的可导航节点（叶子优先，父级落地页精确匹配）──
function findSelectedKey(
  items: SubMenuItem[],
  pathname: string,
  query: URLSearchParams,
): string | undefined {
  const navigable = collectNavigableItems(items)
  const sorted = navigable.sort((a, b) => {
    const aIsParent = Boolean(a.children && a.children.length > 0)
    const bIsParent = Boolean(b.children && b.children.length > 0)
    if (aIsParent !== bIsParent) return aIsParent ? 1 : -1
    return b.path.length - a.path.length
  })
  const match = sorted.find((item) => {
    if (item.children && item.children.length > 0) {
      // 父级落地页仅精确匹配，避免其前缀吞掉叶子高亮
      const parsed = item.path.split("?")
      return pathname === parsed[0]
    }
    return matchesMenuPath(item.path, pathname, query)
      || Boolean(item.activePaths?.some(path => matchesMenuPath(path, pathname, query)))
  })
  return match?.key
}

function containsKey(item: SubMenuItem, key: string): boolean {
  return item.key === key || Boolean(item.children?.some(child => containsKey(child, key)))
}

function splitMenuItemsByPlacement(items: SubMenuItem[]): {
  mainItems: SubMenuItem[]
  bottomItems: SubMenuItem[]
} {
  return items.reduce(
    (acc, item) => {
      if (item.placement === "bottom") {
        acc.bottomItems.push(item)
      } else {
        acc.mainItems.push(item)
      }
      return acc
    },
    { mainItems: [] as SubMenuItem[], bottomItems: [] as SubMenuItem[] },
  )
}

// ═══════════════════════════════════════════════════════════════

interface SidebarProps {
  closeDrawer?: () => void
  user: User
  modules: ModuleMenu[]
}

export function filterMenuItemsByRole(items: SubMenuItem[], isAdmin: boolean, grants?: User["page_permissions"]): SubMenuItem[] {
  return items.flatMap((item) => {
    if (item.adminOnly && !isAdmin && !(item.path === "/purchasing/settings" && canManageProcurementImports(grants))) return []
    if (!item.children || item.children.length === 0) return [item]

    const children = filterMenuItemsByRole(item.children, isAdmin, grants)
    return children.length > 0 ? [{ ...item, children }] : []
  })
}

export function Sidebar({ user, modules, closeDrawer }: SidebarProps) {
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const router = useRouter()
  const work = useWorkFolders()
  const moduleKey = pathname.split("/")[1] || "production"
  const canManageSystem = isSystemAdministrator(user)
  const settingsPage = pathname === "/settings" && canManageSystem
  const currentModule = settingsPage ? settingsModule : modules.find((module) => module.key === moduleKey)
  const queryString = searchParams.toString()
  const query = useMemo(() => new URLSearchParams(queryString), [queryString])
  const currentHref = `${pathname}${queryString ? `?${queryString}` : ""}`
  const [pendingNavigation, setPendingNavigation] = useState<{
    fromHref: string
    targetHref: string
  } | null>(null)
  const [collapsed, setCollapsed] = useState(false)
  useEffect(() => {
    if (closeDrawer) return
    const frame = window.requestAnimationFrame(() => {
      setCollapsed(window.localStorage.getItem(`dazah-sidebar-collapsed:${user.id}`) === "true")
    })
    return () => window.cancelAnimationFrame(frame)
  }, [user.id, closeDrawer])
  const toggleCollapsed = () => {
    const nextCollapsed = !collapsed
    window.localStorage.setItem(`dazah-sidebar-collapsed:${user.id}`, String(nextCollapsed))
    setCollapsed(nextCollapsed)
    setMenuOpenState(undefined)
  }
  const pendingHref = pendingNavigation?.fromHref === currentHref
    ? pendingNavigation.targetHref
    : null
  const [menuOpenState, setMenuOpenState] = useState<{ href: string; keys: string[] }>()
  const expanded = menuOpenState?.href === currentHref ? menuOpenState.keys : undefined
  const setOpenKeys = (keys: string[]) => setMenuOpenState({ href: currentHref, keys })

  useEffect(() => {
    if (!pendingNavigation) return
    if (pendingNavigation.fromHref !== currentHref) {
      const frame = window.requestAnimationFrame(() => setPendingNavigation(null))
      return () => window.cancelAnimationFrame(frame)
    }
    const timeout = window.setTimeout(() => setPendingNavigation(null), 60_000)
    return () => window.clearTimeout(timeout)
  }, [currentHref, pendingNavigation])

  const moduleChildren = useMemo(
    () => filterMenuItemsByRole(currentModule?.children || [], user.role === "admin", user.page_permissions),
    [currentModule, user.role, user.page_permissions],
  )

  const { mainItems, bottomItems } = useMemo(
    () => splitMenuItemsByPlacement(moduleChildren),
    [moduleChildren],
  )
  // 模块首页：模块路径自身是菜单入口时直接用它；工作台型模块（子入口带
  // carryQuery，如设备）没有独立首页，落到菜单首个子入口，是否沿用当前车间
  // 由该入口自己的 carryQuery 决定（如设备落到不携带车间的「检修汇总」）
  const moduleHomePath = useMemo(() => {
    if (!currentModule) return ''
    if (currentModule.children.some((item) => item.path === currentModule.path)) return currentModule.path
    const workbench = moduleChildren.some((item) => item.path && !item.disabled && item.carryQuery?.length)
    const first = workbench ? moduleChildren.find((item) => item.path && !item.disabled) : undefined
    return (first && resolveTargetPath(first, query)) || currentModule.path
  }, [currentModule, moduleChildren, query])
  const navigateTo = (path: string) => {
    if (path === currentHref) {
      closeDrawer?.()
      return
    }
    requestSidebarNavigation(() => {
      setMenuOpenState(undefined)
      setPendingNavigation({ fromHref: currentHref, targetHref: path })
      if (settingsPage) closeDrawer?.()
      router.push(path)
    })
  }
  const prefetchPath = (path: string) => {
    router.prefetch(path)
  }
  const navigateParent = (path: string) => {
    navigateTo(path)
  }
  const keyItemMap = buildKeyItemMap(moduleChildren)
  const destination = pendingHref ? parseMenuPath(pendingHref) : { pathname, query }
  const selectedKey = findSelectedKey(moduleChildren, destination.pathname, destination.query)
  // Nested pages are rendered in a popup. Anchor the glass to their visible parent.
  const branch: string[] = []
  let level = moduleChildren
  while (selectedKey) {
    const parent = level.find(item => item.children?.some(child => containsKey(child, selectedKey)))
    if (!parent?.children) break
    branch.push(parent.key)
    level = parent.children
  }
  const openKeys = expanded ?? (branch.length ? branch : moduleKey === "production" && mainItems.some(item => item.key === "plan") ? ["plan"] : [])
  const targetKey = branch.find(key => !openKeys.includes(key)) ?? selectedKey
  const menuItems = buildMenuItems(mainItems, moduleKey, prefetchPath, navigateParent, targetKey, work)
  const bottomMenuItems = buildMenuItems(bottomItems, moduleKey, prefetchPath, navigateParent, targetKey, work)
  const handleOpenChange = (keys: string[]) => {
    const added = keys.find(key => !openKeys.includes(key))
    const root = moduleChildren.find(item => added && containsKey(item, added))
    setOpenKeys(root ? keys.filter(key => containsKey(root, key)) : keys)
  }

  const handleClick: MenuProps['onClick'] = ({ key }) => {
    const item = keyItemMap.get(key)
    const path = item && resolveTargetPath(item, query)
    if (path) navigateTo(path)
  }

  if (!currentModule) return null

  return (
    <>
      <aside onClickCapture={navigationFeedback} aria-label={`${currentModule.label}侧边栏`}
        className={`${glass.theme} ${glass.side} ${collapsed ? "w-11" : ""}`} data-collapsed={collapsed || undefined}>
        <Reflection interactive vertical />
        {!collapsed && <div className={glass.mast}>
          <Link href={modules.find(mod => mod.key === "production")?.path ?? moduleHomePath}
            className={glass.company} aria-label="返回平台首页">
            <span>API</span><span><b>原料药</b><small>丽珠集团（宁夏）制药有限公司</small></span>
          </Link>
          {work && <FolderSwitch work={work} />}
        </div>}
        <div className={`${glass.heading} border-b`} data-folder={!collapsed && work?.visible || undefined}>
          {!collapsed && <h2 className="min-w-0 text-[18px] font-semibold leading-6">
            <Link
              href={moduleHomePath}
              aria-label={`返回${currentModule.label}首页`}
              title={`点击返回${currentModule.label}首页`}
              onClick={(event) => {
                if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                event.preventDefault()
                navigateTo(moduleHomePath)
              }}
              onMouseEnter={() => prefetchPath(moduleHomePath)}
              onFocus={() => prefetchPath(moduleHomePath)}
              className="sidebar-module-title inline-flex min-h-9 max-w-full cursor-pointer items-center gap-2 rounded-[var(--rounded-sm)] px-1.5 transition-colors hover:bg-[var(--color-surface)] focus-visible:outline-2 focus-visible:outline-[var(--color-primary)] focus-visible:outline-offset-2"
            >
              <span className={glass.moduleIcon}><NavigationIcon name={settingsPage ? settingsModule.icon : moduleKey} /></span>
              <span className="truncate">{currentModule.label}</span>
            </Link>
          </h2>}
          <button
            type="button"
            onClick={toggleCollapsed}
            aria-label={collapsed ? "展开侧边栏" : "收起侧边栏"}
            aria-expanded={!collapsed}
            title={collapsed ? "展开侧边栏" : "收起侧边栏，扩大页面显示区域"}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--rounded-sm)] text-[var(--color-steel)] hover:bg-[var(--color-surface)] hover:text-[var(--color-primary)] focus-visible:outline-2 focus-visible:outline-[var(--color-primary)]"
          >
            {collapsed ? <MenuUnfoldOutlined aria-hidden /> : <MenuFoldOutlined aria-hidden />}
          </button>
        </div>
        {!collapsed && <>
          {work?.visible ? <FolderRail work={work} /> : settingsPage
            ? <SettingsNavigation tab={destination.query.get("tab")} navigate={navigateTo} closeDrawer={closeDrawer} />
            : <div className={glass.routes}>
              <NavigationGlass key={moduleKey} axis="vertical" selection={targetKey} items={moduleChildren} />
              <Menu
                mode="inline"
                triggerSubMenuAction="click"
                selectedKeys={selectedKey ? [selectedKey] : []}
                openKeys={openKeys}
                onOpenChange={handleOpenChange}
                items={menuItems}
                onClick={handleClick}
                className="sidebar-menu relative flex-1"
                style={{ borderInlineEnd: 'none' }}
              />

              {bottomMenuItems.length > 0 && (
                <div className="mt-auto border-t border-[var(--color-hairline-soft)] py-2">
                  <Menu
                    mode="inline"
                    triggerSubMenuAction="click"
                    selectedKeys={selectedKey ? [selectedKey] : []}
                    openKeys={openKeys}
                    onOpenChange={handleOpenChange}
                    items={bottomMenuItems}
                    onClick={handleClick}
                    className="sidebar-menu relative"
                    style={{ borderInlineEnd: 'none' }}
                  />
                </div>
              )}

          </div>}
        </>}
        <div className={glass.tail}>
          {!collapsed && work && <FolderFooter work={work} />}
          <div className={glass.userLine}>
            {closeDrawer && <NavigationProfile user={user} />}
            <SystemSettings closeDrawer={closeDrawer} openAdmin={canManageSystem ? () => {
              if (settingsPage && work?.visible) work.show(false)
              if (collapsed) toggleCollapsed()
              navigateTo("/settings")
            } : undefined} />
          </div>
        </div>
      </aside>
      {pendingHref && (
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className="pointer-events-none fixed right-4 top-20 z-50 flex min-h-9 max-w-[calc(100vw-2rem)] items-center gap-2 rounded-[var(--rounded-md)] border border-[var(--color-hairline)] bg-[var(--color-canvas)] px-3 py-2 text-[12px] text-[var(--color-steel)] shadow-[0_8px_24px_rgba(18,25,38,0.12)] sm:right-6"
        >
          <LoadingOutlined spin aria-hidden />
          <span>正在打开页面…</span>
        </div>
      )}
    </>
  )
}
