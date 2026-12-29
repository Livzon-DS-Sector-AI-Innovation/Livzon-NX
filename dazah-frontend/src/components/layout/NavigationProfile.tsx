"use client"

import { useId, useRef, useState } from "react"
import { usePathname, useRouter } from "next/navigation"
import { Avatar } from "antd"
import { UserOutlined } from "@ant-design/icons"
import { LogoutForm } from "@/components/auth/LogoutForm"
import { requestSidebarNavigation } from "@/lib/sidebar-navigation"
import type { User } from "@/types/user"
import { NavigationIcon } from "./NavigationIcon"
import { useWorkFolders } from "./workFolderContext"
import styles from "./TopNav.module.css"

export function NavigationProfile({ user }: { user: User }) {
  const router = useRouter()
  const path = usePathname()
  const work = useWorkFolders()
  const [expanded, setExpanded] = useState(false)
  const actionsId = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const displayName = user.name || user.username || "用户"
  const [failedAvatarUrl, setFailedAvatarUrl] = useState<string | null>(null)
  const avatarFailed = failedAvatarUrl !== null && failedAvatarUrl === user.avatar_url
  function returnToLogin() {
    requestSidebarNavigation(() => {
      // Only carry the authorized menu route, never the page's arbitrary query string.
      const current = work?.current?.item.path
      const next = current?.split("?")[0] === path ? current : path
      router.push("/login?view=resume&next=" + encodeURIComponent(next))
    })
  }

  const identity = <>
    <Avatar
      size={28}
      src={avatarFailed ? undefined : user.avatar_url || undefined}
      icon={<UserOutlined />}
      onError={() => {
        setFailedAvatarUrl(user.avatar_url ?? null)
        return false
      }}
    />
    <span className={styles.name} title={displayName}>{displayName}</span>
  </>
  if (user.impersonation) return <div data-navigation-profile data-agent-private className={styles.profile}>{identity}</div>

  return <div data-navigation-profile data-agent-private className={styles.profile}
    onKeyDown={event => {
      if (event.key !== "Escape" || !expanded) return
      event.stopPropagation()
      setExpanded(false)
      trigger.current?.focus()
    }}>
    <button type="button" ref={trigger} className={styles.accountToggle}
      aria-label="账户操作" aria-expanded={expanded} aria-controls={actionsId}
      title={displayName} onClick={() => setExpanded(value => !value)}>
      {identity}
      <span className={styles.accountArrow}><NavigationIcon name="right" /></span>
    </button>
    <div id={actionsId} className={styles.sessionActions} hidden={!expanded}>
      <button type="button" className={styles.sessionAction} onClick={returnToLogin}
        aria-label="返回登录页" title="返回登录页，保留本次登录">
        <NavigationIcon name="return" />
      </button>
      <LogoutForm buttonClassName={styles.sessionAction} label="退出登录"
        icon={<NavigationIcon name="exit" />} />
    </div>
  </div>
}
