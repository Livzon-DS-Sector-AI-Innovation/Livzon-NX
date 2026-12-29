"use client"

import { navigationFeedback } from "./NavigationFeedback"
import Link from "next/link"
import { usePathname, useSearchParams } from "next/navigation"
import { useEffect, useRef, useState, type ReactNode } from "react"
import { NavigationProfile } from "./NavigationProfile"
import { LoadingOutlined } from "@ant-design/icons"
import type { ModuleMenu } from "@/lib/menu-config"
import { NavigationIcon } from "./NavigationIcon"
import glass from "./Glass.module.css"
import type { User } from "@/types/user"
import { ToolbarActions } from "./ToolbarActions"
import { useWorkFolders } from "./workFolderContext"
import { NavigationGlass, Reflection } from "./NavigationGlass"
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
  const work = useWorkFolders()
  const track = useRef<HTMLInputElement>(null)
  const hold = useRef(0)
  const held = useRef(false)
  const cancelHold = () => window.clearTimeout(hold.current)
  useEffect(() => () => window.clearTimeout(hold.current), [])
  useEffect(() => {
    const nav = navRef.current
    if (!nav) return
    const updateEdges = () => {
      const max = nav.scrollWidth - nav.clientWidth
      if (track.current) {
        track.current.hidden = max < 2
        track.current.value = String(max > 0 ? nav.scrollLeft * 100 / max : 0)
        track.current.style.setProperty("--thumb", Math.max(8, nav.clientWidth * 100 / (nav.scrollWidth || 1)) + "%")
      }
      nav.toggleAttribute("data-before", nav.scrollLeft > 1)
      nav.toggleAttribute("data-after", nav.scrollLeft + nav.clientWidth < nav.scrollWidth - 1)
    }
    const scrollModules = (event: WheelEvent) => {
      if (event.ctrlKey || event.shiftKey || event.deltaX || !event.deltaY) return
      const previous = nav.scrollLeft
      nav.scrollLeft += event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? nav.clientWidth : 1)
      if (nav.scrollLeft !== previous) event.preventDefault()
    }
    const observer = new ResizeObserver(updateEdges)
    observer.observe(nav)
    nav.addEventListener("scroll", updateEdges)
    nav.addEventListener("wheel", scrollModules, { passive: false })
    return () => {
      observer.disconnect()
      nav.removeEventListener("scroll", updateEdges)
      nav.removeEventListener("wheel", scrollModules)
    }
  }, [modules])

  const pathname = usePathname()
  const searchParams = useSearchParams()
  const activeModule = pathname.split("/")[1] || "production"
  const currentHref = `${pathname}?${searchParams.toString()}`
  const [pendingNavigation, setPendingNavigation] = useState<{
    fromHref: string
    moduleKey: string
  } | null>(null)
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
    <header className={styles.header}>
      <div onClickCapture={navigationFeedback} className={`${styles.ribbon} ${glass.ribbon}`}>
        <Reflection interactive />
      <nav
        ref={navRef}
        aria-label="业务模块"
        className={`${styles.modules} ${glass.port}`}
      >
        <NavigationGlass axis="horizontal" selection={pendingModule ?? activeModule} items={modules} />
        {modules.map((mod) => {
          const quick = work && [...work.pages.values()].some(p => p.module === mod.key) ? work.quick : undefined
          const isActive = activeModule === mod.key
          const isPending = pendingModule === mod.key
          return (
            <Link
              key={mod.key}
              href={work?.moduleHref(mod.key) ?? mod.path}
              className="top-nav-tab"
              aria-current={isActive ? "location" : undefined}
              data-target={(pendingModule ?? activeModule) === mod.key || undefined}
              data-pending={isPending || undefined}
              aria-haspopup={quick ? "dialog" : undefined}
              onContextMenu={e => {
                if (!quick) return
                e.preventDefault()
                cancelHold()
                quick(mod.key, e.currentTarget)
              }}
              onKeyDown={e => {
                if (quick && (e.key === "ArrowDown" || e.key === "ArrowUp" || (e.shiftKey && e.key === "F10"))) {
                  e.preventDefault()
                  quick(mod.key, e.currentTarget)
                }
              }}
              onPointerDown={e => {
                held.current = false
                if (!quick || e.pointerType !== "touch") return
                const link = e.currentTarget
                hold.current = window.setTimeout(() => { held.current = true; quick(mod.key, link) }, 435)
              }}
              onPointerCancel={cancelHold}
              onPointerUp={cancelHold}
              onPointerLeave={cancelHold}
              onClick={(event) => {
                if (held.current) { held.current = false; event.preventDefault(); return }
                if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                setPendingNavigation(isActive ? null : { fromHref: currentHref, moduleKey: mod.key })
              }}
            >
              {isPending
                ? <LoadingOutlined spin aria-hidden className="text-[16px]" />
                : <NavigationIcon name={mod.key} />}
              <span>{mod.label}</span>
            </Link>
          )
        })}
      </nav>

      <input type="range" hidden min={0} max={100} step="any" defaultValue={0} ref={track}
        className={styles.track} aria-label="横向滚动业务模块" onInput={event => {
          const nav = navRef.current
          if (nav) nav.scrollLeft = event.currentTarget.valueAsNumber * (nav.scrollWidth - nav.clientWidth) / 100
        }} />
      </div>
      <div className={styles.account} data-agent-private>
        <ToolbarActions key={user.id} user={user} />
        <NavigationProfile user={user} />
      </div>
      {impersonationNotice && (
        <IdentityPopover key={user.id}>{impersonationNotice}</IdentityPopover>
      )}
    </header>
  )
}
