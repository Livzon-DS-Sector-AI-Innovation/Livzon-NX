'use client'

import { useSearchParams } from 'next/navigation'
import { settingsEntry } from './SettingsNavigation'
import styles from './SettingsNavigation.module.css'
import { lazy, Suspense, type ReactNode } from 'react'
import {
  AppstoreOutlined,
  CodeSandboxOutlined,
  UserOutlined,
} from '@ant-design/icons'
import SystemPermissionsPanel from './SystemPermissionsPanel'
import type { SystemPermissionsData } from './SystemPermissionsPanel'
import UserManagementClient from './UserManagementClient'

const AgentSkillManagementClient = lazy(() => import('./AgentSkillManagementClient'))
const AuditLogClient = lazy(() => import('./AuditLogClient'))
const FeishuSettingsClient = lazy(() => import('./FeishuSettingsClient'))
const LLMConfigClient = lazy(() => import('./LLMConfigClient'))
const LivzonTaskClient = lazy(() => import('./LivzonTaskClient'))

interface SettingsAdminClientProps {
  activeTab: string
  systemPermissions: SystemPermissionsData | null
  permissionView?: string
}

function SettingsSimplePage({ title, description, icon, children }: { title: string; description: string; icon: ReactNode; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className={styles.heading}>
        <span aria-hidden="true" className="flex size-12 shrink-0 items-center justify-center rounded-[var(--rounded-lg)] border border-[var(--color-hairline-soft)] bg-[var(--color-canvas)] text-xl text-[var(--color-primary)]">{icon}</span>
        <div className="min-w-0">
          <h2 className="m-0 text-xl font-semibold text-[var(--color-ink-deep)]">{title}</h2>
          <p className="m-0 text-sm text-[var(--color-slate)]">{description}</p>
        </div>
      </div>
      <div className={styles.card}>
        <Suspense fallback={null}>{children}</Suspense>
      </div>
    </div>
  )
}

export default function SettingsAdminClient({ activeTab, systemPermissions, permissionView }: SettingsAdminClientProps) {
  const selectedTab = settingsEntry(activeTab).key
  const initialSection = useSearchParams()?.get('section') ?? undefined

  return (
    <section aria-label="设置内容" className={styles.content}>
      {selectedTab === 'users' && <SettingsSimplePage title="用户管理" description="管理本地账号与飞书用户的平台角色。" icon={<UserOutlined />}><UserManagementClient /></SettingsSimplePage>}
      {selectedTab === 'permissions' && (systemPermissions
        ? <SystemPermissionsPanel key={permissionView} {...systemPermissions} initialView={permissionView} />
        : <p role="status" className="text-sm text-[var(--color-steel)]">正在加载权限设置…</p>)}
      {selectedTab === 'audit' && <Suspense fallback={null}><AuditLogClient initialSection={initialSection} /></Suspense>}
      {selectedTab === 'llm' && <SettingsSimplePage title="LLM 模型配置" description="维护业务模块使用的模型连接与激活状态。" icon={<CodeSandboxOutlined />}><LLMConfigClient embedded /></SettingsSimplePage>}
      {selectedTab === 'feishu' && <Suspense fallback={null}><FeishuSettingsClient initialSection={initialSection} /></Suspense>}
      {selectedTab === 'agent-skills' && <SettingsSimplePage title="Livzon Agent Skill" description="管理助手可使用的 Skill 与触发配置。" icon={<AppstoreOutlined />}><AgentSkillManagementClient /></SettingsSimplePage>}
      {selectedTab === 'livzon-task' && <LivzonTaskClient initialSection={initialSection} />}
    </section>
  )
}
