"use client"

import Link from "next/link"
import { usePathname, useSearchParams } from "next/navigation"
import { useEffect, useRef, useState, type ReactNode } from "react"
import { Avatar } from "antd"
import { LoadingOutlined, UserOutlined } from "@ant-design/icons"
import { LogoutForm } from "@/components/auth/LogoutForm"
import type { ModuleMenu } from "@/lib/menu-config"
import { ModuleIcon } from "@/components/icons"
import type { User } from "@/types/user"
import { ToolbarActions } from "./ToolbarActions"
import styles from "./TopNav.module.css"

interface TopNavProps {
  user: User
  modules: ModuleMenu[]
  impersonationNotice?: ReactNode
}

function IdentityPopover({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const container = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    function dismiss(event: PointerEvent) {
      if (event.target instanceof Node && !container.current?.contains(event.target)) setOpen(false)
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return
      if (container.current?.contains(document.activeElement)) trigger.current?.focus()
      setOpen(false)
    }
    document.addEventListener("pointerdown", dismiss)
    document.addEventListener("keydown", onKeyDown)
    return () => {
      document.removeEventListener("pointerdown", dismiss)
      document.removeEventListener("keydown", onKeyDown)
    }
  }, [open])

  return (
    <div
      ref={container}
      className={styles.identityPopover}
      onPointerEnter={event => {
        if (event.pointerType === "mouse") setOpen(true)
      }}
      onPointerLeave={event => {
        if (event.pointerType === "mouse" && !event.currentTarget.contains(document.activeElement)) setOpen(false)
      }}
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <button
        type="button"
        ref={trigger}
        className={styles.identityTrigger}
        aria-label="模拟身份信息"
        aria-expanded={open}
        aria-controls="identity-notice"
        onClick={() => setOpen(value => !value)}
      />
      <div id="identity-notice" className={styles.identityPanel} inert={!open}>{children}</div>
    </div>
  )
}

export function TopNav({ user, modules, impersonationNotice }: TopNavProps) {
  const navRef = useRef<HTMLElement>(null)
  const [navWidth, setNavWidth] = useState(0)
  useEffect(() => {
    const nav = navRef.current
    if (!nav) return
    const observer = new ResizeObserver(([entry]) => setNavWidth(entry.contentRect.width))
    observer.observe(nav)
    return () => observer.disconnect()
  }, [])

  // Budget 80px per stacked tab, or 96px with the icon beside the label, including gaps.
  const stacked = modules.length > 0 && navWidth >= modules.length * 80
  const capacity = Math.max(1, Math.floor(navWidth / 96))
  const rows = stacked ? 1 : Math.max(1, Math.ceil(modules.length / capacity))
  const columns = Math.ceil(modules.length / rows)

  const pathname = usePathname()
  const searchParams = useSearchParams()
  const activeModule = pathname.split("/")[1] || "production"
  const displayName = user.name || user.username || "用户"
  const currentHref = `${pathname}?${searchParams.toString()}`
  const [pendingNavigation, setPendingNavigation] = useState<{
    fromHref: string
    moduleKey: string
  } | null>(null)
  const [failedAvatarUrl, setFailedAvatarUrl] = useState<string | null>(null)
  const avatarFailed = failedAvatarUrl !== null && failedAvatarUrl === user.avatar_url
  const pendingModule = pendingNavigation?.fromHref === currentHref &&
    pendingNavigation.moduleKey !== activeModule
    ? pendingNavigation.moduleKey
    : null

  useEffect(() => {
    if (!pendingNavigation) return
    const timeout = window.setTimeout(() => setPendingNavigation(null), 15_000)
    return () => window.clearTimeout(timeout)
  }, [pendingNavigation])

  return (
    <header
      className="min-h-16 max-h-[65dvh] overflow-y-auto grid grid-cols-[auto_minmax(0,1fr)_auto] gap-y-1 py-1 bg-[var(--color-canvas)] border-b border-[var(--color-hairline)] items-center px-2 sm:px-5 shrink-0"
    >
      {/* Logo */}
      <div className="flex items-center gap-2.5 mr-2 lg:mr-4 shrink-0">
        <div className="w-7 h-7 rounded-[var(--rounded-md)] bg-[var(--color-primary-fill)] flex items-center justify-center">
          <span className="text-white text-xs font-semibold">API</span>
        </div>
        <div className="hidden lg:flex flex-col">
          <span className="text-[var(--color-charcoal)] text-[15px] font-semibold tracking-tight leading-tight">
            原料药
          </span>
          <span className="text-[var(--color-steel)] text-[11px] leading-tight">
            丽珠集团（宁夏）制药有限公司
          </span>
        </div>
      </div>

      {/* Module Tabs */}
      <nav
        ref={navRef}
        aria-label="业务模块"
        className={styles.modules}
        data-stacked={stacked || undefined}
        style={navWidth && columns ? { gridTemplateColumns: `repeat(${columns}, minmax(0, 144px))` } : undefined}
      >
        {modules.map((mod) => {
          const isActive = activeModule === mod.key
          const isPending = pendingModule === mod.key
          return (
            <Link
              key={mod.key}
              href={mod.path}
              className="top-nav-tab"
              aria-current={isActive ? "location" : undefined}
              data-pending={isPending || undefined}
              onClick={(event) => {
                if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                if (!isActive) setPendingNavigation({ fromHref: currentHref, moduleKey: mod.key })
              }}
            >
              {isPending
                ? <LoadingOutlined spin aria-hidden className="text-[16px]" />
                : <ModuleIcon name={mod.icon} className="w-4 h-4" />}
              <span>{mod.label}</span>
            </Link>
          )
        })}
      </nav>

      {/* Right Section */}
      <div className={`col-start-3 row-start-1 flex items-center gap-1.5 ml-auto ${impersonationNotice ? styles.impersonationActions : ''}`}>
        <ToolbarActions key={user.id} user={user} />
        <div className={`ml-2 flex items-center gap-2 h-8 px-2 rounded-[var(--rounded-md)] ${impersonationNotice ? styles.impersonationAvatar : ''}`}>
          <Avatar
            size={28}
            src={avatarFailed ? undefined : user.avatar_url || undefined}
            icon={<UserOutlined />}
            onError={() => {
              setFailedAvatarUrl(user.avatar_url ?? null)
              return false
            }}
          />
          {!impersonationNotice && <span className="text-[13px] text-[var(--color-ink)] hidden md:inline">
            {displayName}
          </span>}
          {!user.impersonation && <LogoutForm
            className="hidden md:block"
            buttonClassName="top-nav-exit inline-flex"
            label="退出"
          />}
        </div>
      </div>
      {impersonationNotice && (
        <IdentityPopover key={user.id}>{impersonationNotice}</IdentityPopover>
      )}
    </header>
  )
}
