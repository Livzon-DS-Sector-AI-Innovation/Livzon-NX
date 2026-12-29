import { renderToReadableStream, renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

vi.mock('./UserManagementClient', () => ({ default: () => <div>用户列表内容</div> }))
vi.mock('./SystemPermissionsPanel', () => ({ default: () => <div>权限配置内容</div> }))
vi.mock('./AuditLogClient', () => ({ default: () => <div>审计内容</div> }))
vi.mock('./LLMConfigClient', () => ({ default: () => <div>模型内容</div> }))
vi.mock('./FeishuSettingsClient', () => ({ default: () => <div>Agent 内容</div> }))
vi.mock('./AgentSkillManagementClient', () => ({ default: () => <div>Skill 内容</div> }))
vi.mock('./LivzonTaskClient', () => ({ default: () => <div>Task 内容</div> }))

import SettingsAdminClient from './SettingsAdminClient'
import { SettingsNavigation } from './SettingsNavigation'

describe('SettingsAdminClient navigation', () => {
  it.each([
    ['audit', '审计内容'],
    ['llm', '模型内容'],
    ['feishu', 'Agent 内容'],
    ['agent-skills', 'Skill 内容'],
    ['livzon-task', 'Task 内容'],
  ])('renders the requested secondary settings tab %s on the server', async (activeTab, content) => {
    const stream = await renderToReadableStream(<SettingsAdminClient activeTab={activeTab} systemPermissions={null} />)
    await stream.allReady
    const html = await new Response(stream).text()
    expect(html).toContain(content)
    expect(html).not.toContain('权限配置内容')
  })

  it('renders the settings content without a second navigation column or reserved rail width', () => {
    const html = renderToStaticMarkup(<SettingsAdminClient activeTab="users" systemPermissions={null} />)
    expect(html).toMatch(/^<section aria-label="设置内容"/)
    expect(html).not.toMatch(/<aside|系统设置导航|settings-side-link|xl:w-56|max-w-\[1480px\]/)
  })

  it('groups settings entries and marks the direct URL as current', () => {
    const html = renderToStaticMarkup(<>
      <SettingsNavigation tab="permissions" navigate={vi.fn()} />
      <SettingsAdminClient activeTab="permissions" systemPermissions={{ roles: [], departments: [], deptRules: [] }} />
    </>)
    expect(html).toContain('账号与权限')
    expect(html).toContain('模型与智能助手')
    expect(html).toContain('审计与追踪')
    expect(html).toContain('aria-label="系统设置导航"')
    expect(html).toContain('<section aria-label="设置内容"')
    expect(html).not.toContain('<aside')
    expect(html.match(/data-axis="vertical"/g)).toHaveLength(1)
    expect(html.match(/glass-target/g)).toHaveLength(1)
    expect(html).toContain('href="/settings?tab=permissions"')
    expect(html).toMatch(/aria-current="page"[^>]*href="\/settings\?tab=permissions"/)
    expect(html).toContain('权限配置内容')
    expect(html).not.toContain('用户列表内容')
    const sideLinks = html.match(/<a[^>]*data-settings-tab="[^"]+"[^>]*>.*?<\/a>/g) || []
    expect(sideLinks).toHaveLength(7)
    expect(html).toContain('sidebar-menu')
    expect(html).toContain('ant-menu-inline')
    expect(html.match(/aria-hidden="true"[^>]*class="anticon|class="anticon[^"]*"[^>]*aria-hidden="true"/g)?.length).toBeGreaterThanOrEqual(7)
  })

  it('uses the user list for an unknown tab', () => {
    const html = renderToStaticMarkup(<SettingsAdminClient activeTab="unknown" systemPermissions={null} />)
    expect(html).toMatch(/<h2[^>]*>用户管理<\/h2>/)
    expect(html).toContain('用户列表内容')
    expect(html).not.toContain('权限配置内容')
  })

  it('shows Livzon Agent Skill and Livzon Agent Task without changing their destinations', () => {
    const html = renderToStaticMarkup(<>
      <SettingsNavigation tab="agent-skills" navigate={vi.fn()} />
      <SettingsAdminClient activeTab="agent-skills" systemPermissions={null} />
    </>)
    expect(html).toMatch(/href="\/settings\?tab=agent-skills"[^>]*>.*?Livzon Agent Skill<\/a>/)
    expect(html).toMatch(/href="\/settings\?tab=livzon-task"[^>]*>.*?Livzon Agent Task<\/a>/)
    expect(html).toMatch(/<h2[^>]*>Livzon Agent Skill<\/h2>/)
    expect(html).not.toContain('Livzon Skill')
    expect(html).not.toContain('Livzon Task')
  })
})
