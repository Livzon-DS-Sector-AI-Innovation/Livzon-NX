"use client"

import { useState, type KeyboardEvent } from "react"
import { Menu, type MenuProps } from "antd"
import { IMPERSONATION_SETTINGS_PATH } from "@/lib/impersonation"
import { agentSections, auditGroups, permissionSections, taskSections } from "./settingsSections"
import { useSettingsSections } from "./SettingsSegmentedNav"
import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { NavigationGlass } from "../layout/NavigationGlass"
import { NavigationIcon } from "../layout/NavigationIcon"
import glass from "../layout/Glass.module.css"
import styles from "./SettingsNavigation.module.css"
import {
  AppstoreOutlined,
  ClockCircleOutlined,
  CodeSandboxOutlined,
  FileTextOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  UserOutlined,
} from '@ant-design/icons'

const sectionMenus: Partial<Record<string, readonly { key: string; label: string }[]>> = {
  permissions: permissionSections,
  feishu: agentSections,
  "livzon-task": taskSections,
  audit: auditGroups,
}

function sectionHref(tab: string, section: string) {
  if (tab === "permissions" && section === "checks") return IMPERSONATION_SETTINGS_PATH
  const href = "/settings?tab=" + tab
  return sectionMenus[tab]?.[0].key === section ? href : href + "&section=" + section
}

const settingsGroups = [
  {
    label: '账号与权限',
    items: [
      { key: 'users', label: '用户管理', icon: UserOutlined },
      { key: 'permissions', label: '权限管理', icon: SafetyCertificateOutlined },
    ],
  },
  {
    label: '模型与智能助手',
    items: [
      { key: 'llm', label: 'LLM 模型配置', icon: CodeSandboxOutlined },
      { key: 'feishu', label: 'Livzon Agent管理', icon: RobotOutlined },
      { key: 'agent-skills', label: 'Livzon Agent Skill', icon: AppstoreOutlined },
      { key: 'livzon-task', label: 'Livzon Agent Task', icon: FileTextOutlined },
    ],
  },
  {
    label: '审计与追踪',
    items: [{ key: 'audit', label: '审计日志', icon: ClockCircleOutlined }],
  },
] as const

const entries = settingsGroups.flatMap(group => [...group.items])

export function settingsEntry(tab: string | null) {
  return entries.find(item => item.key === tab) ?? entries[0]
}

export function SettingsBreadcrumb() {
  const query = useSearchParams()
  return <nav className={glass.crumbs} aria-label="页面层级">
    <ol className="flex min-w-0 items-center gap-2">
      <li>系统设置</li>
      <li className="inline-flex items-center gap-2">
        <span aria-hidden="true"><NavigationIcon name="right" /></span>
        <span aria-current="page">{settingsEntry(query.get("tab")).label}</span>
      </li>
    </ol>
  </nav>
}

// After a touch selection the menu can clear its active key while the row still has focus.
function moveSectionFocus(event: KeyboardEvent<HTMLElement>) {
  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return
  const row = event.target
  if (!(row instanceof HTMLElement) || !row.matches(".ant-menu-sub .ant-menu-item:not(.ant-menu-item-active)")) return
  const next = event.key === "ArrowDown" ? row.nextElementSibling : row.previousElementSibling
  if (!(next instanceof HTMLElement) || !next.matches(".ant-menu-item")) return
  event.preventDefault()
  event.stopPropagation()
  next.focus()
}

export function SettingsNavigation({ tab, navigate, closeDrawer }: { tab: string | null; closeDrawer?: () => void; navigate: (href: string) => void }) {
  const current = settingsEntry(tab)
  const sections = useSettingsSections(current.key)
  const [expansion, setExpansion] = useState<{ tab: string; open?: string }>()
  const open = expansion?.tab === current.key ? expansion.open : sectionMenus[current.key] && current.key
  const activeKey = sections?.activeKey ?? sectionMenus[current.key]?.[0].key
  const selected = activeKey ? current.key + ":" + activeKey : current.key
  const target = open === current.key ? selected : current.key
  const items: MenuProps["items"] = settingsGroups.map(group => ({
    type: "group",
    key: group.label,
    label: group.label,
    children: group.items.map(({ key, label, icon: Icon }) => {
      const href = "/settings?tab=" + key
      const active = current.key === key
      return {
        key,
        className: target === key ? "glass-target" : undefined,
        icon: <Icon aria-hidden="true" />,
        label: <Link href={href} prefetch={false} scroll={false}
          data-settings-tab={key} aria-current={active ? "page" : undefined}
          onClick={event => {
            event.stopPropagation()
            if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            event.preventDefault()
            setExpansion(undefined)
            navigate(href)
          }}
          onKeyDown={event => { if (event.key === "Enter") event.stopPropagation() }}
        >{label}</Link>,
        children: (active && sections ? sections.items : sectionMenus[key])?.map(item => {
          const childKey = key + ":" + item.key
          return {
            key: childKey,
            label: item.label,
            className: childKey === target ? "glass-target" : undefined,
            "aria-current": childKey === selected ? "page" : undefined,
            "aria-controls": active ? sections?.panelId : undefined,
          }
        }),
      }
    }),
  }))

  return <nav aria-label="系统设置导航" onKeyDownCapture={moveSectionFocus} className={`${glass.routes} ${styles.navigation}`}>
    <NavigationGlass axis="vertical" selection={target} items={entries} />
    <Menu mode="inline" triggerSubMenuAction="click" className="sidebar-menu relative flex-1"
      style={{ borderInlineEnd: "none" }} items={items} selectedKeys={[selected]}
      openKeys={open ? [open] : []}
      onOpenChange={keys => {
        // Inline Menu also reports the focused leaf when Enter activates it.
        if (keys.some(key => !sectionMenus[key])) return
        setExpansion({ tab: current.key, open: keys.find(key => key !== open) })
      }}
      onClick={({ key }) => {
        const [parent, child] = key.split(":")
        if (!entries.some(entry => entry.key === parent)) return
        if (child && parent === current.key && sections) {
          sections.onChange(child)
          if (new URLSearchParams(window.location.search).has("section")) {
            window.history.replaceState(null, "", sectionHref(parent, child))
          }
          closeDrawer?.()
          return
        }
        if (child && !sectionMenus[parent]?.some(item => item.key === child)) return
        setExpansion(undefined)
        navigate(child ? sectionHref(parent, child) : "/settings?tab=" + parent)
      }}
    />
  </nav>
}
