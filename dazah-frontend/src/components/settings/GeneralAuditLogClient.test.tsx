/* @vitest-environment happy-dom */

import { SettingsNavigation } from './SettingsNavigation'
import { SettingsSectionsProvider } from './SettingsSegmentedNav'
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  fetchGeneralAuditLogs: vi.fn(),
  fetchGeneralAuditLog: vi.fn(),
}))
vi.mock('@/lib/api/generalAudit', () => api)
vi.mock('@/lib/api/agentAudit', () => ({
  fetchAgentAuditSessions: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  fetchAgentAuditSession: vi.fn(),
}))
vi.mock('@/lib/api/agent', () => ({
  fetchPlatformLivzonTasks: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  fetchPlatformLivzonTaskRuns: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  fetchLivzonTaskVersions: vi.fn().mockResolvedValue([]),
  fetchLivzonTaskRun: vi.fn(),
}))

import AuditLogClient from './AuditLogClient'
import GeneralAuditLogClient from './GeneralAuditLogClient'

function AuditSettings({ initialSection }: { initialSection?: string }) {
  return (
    <App>
      <SettingsSectionsProvider>
        <SettingsNavigation tab="audit" navigate={vi.fn()} />
        <AuditLogClient initialSection={initialSection} />
      </SettingsSectionsProvider>
    </App>
  )
}

describe('user operation audit tab', () => {
  let host: HTMLDivElement
  let root: Root

  beforeEach(() => {
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
    api.fetchGeneralAuditLogs.mockResolvedValue({
      items: [{
        id: '0a62d7e6-e1da-42ea-bcdb-3f82137a0ea1',
        category: 'operations',
        actor_name: '质量员甲',
        actor_user_id: 'b27a2871-890b-4544-879d-151d5af842b3',
        action: 'platform_api_request',
        operation: '查看质量记录',
        method: 'GET',
        path: '/api/v1/quality/items/{item_id}',
        resource_type: 'quality',
        status_code: 200,
        summary: { target: 'item_id=123' },
        created_at: '2026-09-22T08:00:00Z',
      }],
      page: 1,
      page_size: 20,
      total: 1,
    })
    api.fetchGeneralAuditLog.mockResolvedValue({})
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    vi.clearAllMocks()
  })

  it('loads the requested audit section directly without querying the default section', async () => {
    await act(async () => root.render(<AuditSettings initialSection="business" />))
    expect(host.querySelector('.ant-menu-sub .glass-target')?.textContent).toBe('业务与外部交互')
    expect(api.fetchGeneralAuditLogs).toHaveBeenCalledWith(expect.objectContaining({ category: 'business' }))
    expect(api.fetchGeneralAuditLogs).not.toHaveBeenCalledWith(expect.objectContaining({ category: 'operations' }))
  })

  it('opens the user operation tab by default', async () => {
    await act(async () => root.render(<AuditSettings />))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    const activeTab = host.querySelector('.ant-menu-sub .glass-target')
    expect(activeTab?.textContent).toContain('用户操作')
    expect(api.fetchGeneralAuditLogs).toHaveBeenCalledWith(expect.objectContaining({ category: 'operations' }))
    const topTabs = Array.from(host.querySelectorAll('.ant-menu-sub .ant-menu-item')).map((tab) => tab.textContent)
    expect(topTabs).toEqual(['用户操作', '权限与授权', 'Livzon助手', '业务与外部交互'])
  })

  it('groups Livzon and external audit views under their own entrances', async () => {
    await act(async () => root.render(<AuditSettings />))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    const livzon = Array.from(host.querySelectorAll('.ant-menu-sub .ant-menu-item')).find((tab) => tab.textContent === 'Livzon助手') as HTMLElement
    await act(async () => livzon.click())
    const livzonNav = host.querySelector('nav[aria-label="Livzon助手子导航"]')
    expect(livzonNav?.textContent).toContain('自动化版本与运行')
    expect(livzonNav?.querySelector('[aria-current="page"]')?.textContent).toContain('对话')
    const automationAccess = Array.from(livzonNav?.querySelectorAll('button') || []).find((button) => button.textContent?.includes('自动化访问记录'))
    await act(async () => automationAccess?.click())
    expect(livzonNav?.querySelector('[aria-current="page"]')?.textContent).toContain('自动化访问记录')
    expect(api.fetchGeneralAuditLogs).toHaveBeenCalledWith(expect.objectContaining({ category: 'automations' }))
    const business = Array.from(host.querySelectorAll('.ant-menu-sub .ant-menu-item')).find((tab) => tab.textContent === '业务与外部交互') as HTMLElement
    await act(async () => business.click())
    const businessNav = host.querySelector('nav[aria-label="业务与外部交互子导航"]')
    expect(businessNav?.textContent).toContain('飞书交互')
    expect(businessNav?.querySelector('[aria-current="page"]')?.textContent).toContain('业务与平台记录')
  })

  it('supports keyboard switching in the primary audit navigation', async () => {
    await act(async () => root.render(<AuditSettings />))
    const permissionItem = host.querySelectorAll<HTMLElement>('.ant-menu-sub .ant-menu-item')[1]
    await act(async () => permissionItem.focus())
    expect(document.activeElement).toBe(permissionItem)
    const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })
    Object.defineProperty(enter, 'keyCode', { value: 13 })
    await act(async () => permissionItem.dispatchEvent(enter))
    expect(host.querySelector('.ant-menu-sub .glass-target')?.textContent).toBe('权限与授权')
    expect(api.fetchGeneralAuditLogs).toHaveBeenCalledWith(expect.objectContaining({ category: 'permissions' }))
  })

  it('shows actor, operation, module and time from the paged API', async () => {
    await act(async () => {
      root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))
    })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(api.fetchGeneralAuditLogs).toHaveBeenCalledWith(expect.objectContaining({ category: 'operations', page: 1, pageSize: 20 }))
    expect(host.textContent).toContain('质量员甲')
    expect(host.textContent).toContain('查看质量记录')
    expect(host.textContent).toContain('item_id=123')
    expect(host.textContent).toContain('质量管理')
    expect(host.textContent).toContain('2026-09-22')
  })

  it.each(['light', 'dark'])('labels anonymous security events without attributing them to the system (%s)', async (mode) => {
    api.fetchGeneralAuditLogs.mockResolvedValue({
      items: [{
        id: 'anonymous-login', category: 'operations', action: 'platform_api_request',
        operation: '本地账号登录', method: 'POST', status_code: 401,
        path: '/api/v1/identity/auth/local/login', resource_type: 'identity',
        actor_user_id: null, actor_name: null, actor_username: null,
        summary: { audit_reason: 'security', actor_identified: false },
        created_at: '2026-11-02T08:00:00Z',
      }], page: 1, page_size: 20, total: 1,
    })
    await act(async () => root.render(createElement(ConfigProvider, {
      theme: { algorithm: mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm },
    }, createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(host.textContent).toContain('未识别用户')
    expect(host.textContent).toContain('本地账号登录')
    expect(host.textContent).toContain('401')
    expect(host.textContent).toContain('关键业务操作、敏感数据访问和安全事件')
  })

  it('shows Chinese descriptions for recorded route names, including historical entries', async () => {
    const operations = [
      ['list_automations', '查询自动化列表'],
      ['list_interaction_requests', '查询交互请求列表'],
      ['list_skills', '查询技能列表'],
      ['get_control_plane_runtime_overview', '查看控制平面运行概况'],
      ['unknown_agent_query', '查询智能助手信息'],
    ]
    api.fetchGeneralAuditLogs.mockResolvedValue({
      items: operations.map(([operation], index) => ({
        id: `operation-${index}`, category: 'operations', action: 'platform_api_request',
        operation, method: 'GET', path: '/api/v1/agent/unknown', resource_type: 'agent',
        status_code: 200, created_at: '2026-09-22T08:00:00Z',
      })),
      page: 1, page_size: 20, total: operations.length,
    })
    api.fetchGeneralAuditLog.mockResolvedValue({
      id: 'operation-0', category: 'operations', action: 'platform_api_request',
      operation: 'list_automations', method: 'GET', path: '/api/v1/agent/automations',
      resource_type: 'agent', status_code: 200, created_at: '2026-09-22T08:00:00Z',
    })
    await act(async () => {
      root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))
    })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    for (const [, label] of operations) expect(host.textContent).toContain(label)
    expect(host.textContent).not.toContain('list_automations')

    const viewButton = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
    await act(async () => viewButton?.click())
    expect(document.body.textContent).toContain('具体操作查询自动化列表')
  })

  it('opens the detail without a deprecated Drawer warning', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      await act(async () => {
        root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))
      })
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
      const viewButton = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
      expect(viewButton).toBeDefined()
      await act(async () => viewButton?.click())

      expect(api.fetchGeneralAuditLog).toHaveBeenCalledWith('0a62d7e6-e1da-42ea-bcdb-3f82137a0ea1')
      expect(document.body.textContent).toContain('用户操作审计详情')
      expect(consoleError.mock.calls.flat().join(' ')).not.toContain("[antd: Drawer] `width` is deprecated")
    } finally {
      consoleError.mockRestore()
    }
  })

  it('shows request trace and response metadata in the operation detail', async () => {
    api.fetchGeneralAuditLog.mockResolvedValue({
      id: '0a62d7e6-e1da-42ea-bcdb-3f82137a0ea1',
      category: 'operations', actor_name: '质量员甲', action: 'platform_api_request',
      operation: '查看质量记录', method: 'GET', path: '/api/v1/quality/items/{item_id}',
      resource_type: 'quality', status_code: 200, summary: { target: 'item_id=123' },
      created_at: '2026-09-22T08:00:00Z', request_id: 'trace-123', duration_ms: 42,
      ip_address: '127.0.0.1', user_agent: 'audit-test-client',
      extra: {
        request: { path_params: { item_id: '123' }, query_params: { page: '2' } },
        impersonation: { administrator_id: 'administrator-1', target_id: 'employee-1', session_id: 'simulation-1' },
        response: { status_code: 200, content_length: 24 },
        related_events: [{ action: 'update_quality_item', old_value: { status: 'draft' }, new_value: { status: 'approved' } }],
      },
    })
    await act(async () => {
      root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))
    })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    const viewButton = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
    await act(async () => viewButton?.click())
    const content = document.body.textContent || ''
    expect(content).toContain('trace-123')
    expect(content).toContain('42 ms')
    expect(content).toContain('127.0.0.1')
    expect(content).toContain('audit-test-client')
    expect(content).toContain('请求参数与内容')
    expect(content).toContain('content_length')
    expect(content).toContain('关联业务变更')
    expect(content).toContain('发起管理员 ID')
    expect(content).toContain('administrator-1')
    expect(content).toContain('employee-1')
    expect(content).toContain('update_quality_item')
    expect(content).toContain('操作描述')
    expect(content).toContain('记录质量管理操作')
  })

  it('shows an empty list after a successful empty response', async () => {
    api.fetchGeneralAuditLogs.mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 })
    await act(async () => {
      root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))
    })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(host.textContent).toContain('暂无操作记录')
  })

  it.each([true, false])('shows permission query results and trace metadata (snapshot: %s)', async (hasSnapshot) => {
    const detail = {
      id: 'permission-1', category: 'permissions', actor_name: '管理员甲',
      action: 'view_user_module_permissions', resource_type: 'user_module_permissions',
      method: 'GET', path: '/api/v1/identity/users/user-1/module-permissions',
      status_code: 200, created_at: '2026-09-28T08:00:00Z',
      request_id: 'permission-trace', duration_ms: 0,
      ip_address: '127.0.0.1', user_agent: 'permission-client',
      new_value: hasSnapshot ? { grant_version: 5, grants: [{ module_code: 'quality', permissions: ['module.view'] }] } : null,
      extra: { grant_version: 5 },
    }
    api.fetchGeneralAuditLogs.mockResolvedValue({ items: [detail], page: 1, page_size: 20, total: 1 })
    api.fetchGeneralAuditLog.mockResolvedValue(detail)
    await act(async () => root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'permissions' }))))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    const viewButton = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
    await act(async () => viewButton?.click())
    const content = document.body.textContent || ''
    expect(content).toContain('权限与授权审计详情')
    expect(content).toContain('本次为只读查询，未变更授权。')
    expect(content).toContain('查询结果')
    expect(content).not.toContain('变更前')
    expect(content).not.toContain('变更后')
    expect(content).toContain('permission-trace')
    expect(content).toContain('0 ms')
    expect(content).toContain('127.0.0.1')
    expect(content).toContain('permission-client')
    expect(content).toContain(hasSnapshot ? 'module.view' : '此记录未保存查询结果')
  })

  it('keeps before and after values for permission changes', async () => {
    const detail = {
      id: 'permission-write', category: 'permissions', action: 'replace_user_module_permissions',
      resource_type: 'user_module_permissions', method: 'PUT', created_at: '2026-09-28T08:00:00Z',
      old_value: { permissions: ['module.view'] }, new_value: { permissions: ['module.view', 'module.admin'] },
    }
    api.fetchGeneralAuditLogs.mockResolvedValue({ items: [detail], page: 1, page_size: 20, total: 1 })
    api.fetchGeneralAuditLog.mockResolvedValue(detail)
    await act(async () => root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'permissions' }))))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    const viewButton = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
    await act(async () => viewButton?.click())
    const content = document.body.textContent || ''
    expect(content).toContain('变更前')
    expect(content).toContain('变更后')
    expect(content).toContain('module.admin')
    expect(content).not.toContain('本次为只读查询')
  })

  it.each(['automations', 'business', 'feishu'] as const)('shows captured and historical details for %s', async (category) => {
    const configurations = {
      automations: {
        action: 'list_agent_automations', method: 'GET', resource_type: 'agent_automation',
        extra: { scope: 'platform', status: null },
        new_value: { total: 1, page: 2, page_size: 20, items: [{ id: 'automation-1', name: '偏差日报' }] },
        heading: '自动化查询条件', resultText: '偏差日报', missingText: '此记录未保存自动化查询结果',
      },
      business: {
        action: 'search_agent_tools', method: 'POST', resource_type: 'agent_capability_search',
        extra: { module: null, result_count: 0 },
        new_value: { result_count: 1, items: [{ operation: 'quality.list_deviations' }] },
        heading: '搜索条件', resultText: 'quality.list_deviations', missingText: '"result_count": 0',
      },
      feishu: {
        action: 'restart_livzon_feishu_gateway', method: 'POST', resource_type: 'feishu_gateway',
        extra: { status: 'connected', previous_reconnects: 2, gateway_reconnects: 3, config_version: 3 },
        new_value: { status: 'connected', message: '飞书连接已恢复' },
        heading: '交互结果', resultText: '飞书连接已恢复', missingText: '已记录摘要',
      },
    }
    const configuration = configurations[category]
    for (const hasSnapshot of [true, false]) {
      const detail = {
        id: `${category}-1`, category, created_at: '2026-09-28T08:00:00Z',
        action: configuration.action, method: configuration.method, resource_type: configuration.resource_type,
        new_value: hasSnapshot ? configuration.new_value : null,
        extra: configuration.extra,
        request_id: 'audit-trace', duration_ms: 0, ip_address: '127.0.0.1', user_agent: 'audit-client',
      }
      api.fetchGeneralAuditLogs.mockResolvedValue({ items: [detail], page: 1, page_size: 20, total: 1 })
      api.fetchGeneralAuditLog.mockResolvedValue(detail)
      await act(async () => root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category }))))
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
      const view = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
      await act(async () => view?.click())
      const content = document.body.querySelector('.ant-drawer-body')?.textContent || ''
      expect(content).toContain(configuration.heading)
      expect(content).toContain(hasSnapshot ? configuration.resultText : configuration.missingText)
      expect(content).toContain('audit-trace')
      expect(content).toContain('0 ms')
      expect(content).toContain('127.0.0.1')
      expect(content).toContain('audit-client')
      if (category === 'business') {
        expect(content).not.toContain('变更前')
        expect(content).not.toContain('变更后')
        expect(content).toContain('本次为只读查询，未变更业务数据。')
      }
    }
  })

  it.each([
    ['automations', 'list_agent_automations', '此记录未保存自动化查询结果'],
    ['business', 'search_agent_tools', '此记录未保存搜索结果'],
    ['feishu', 'restart_livzon_feishu_gateway', '此记录未保存交互结果'],
  ] as const)('explains missing historical information in %s', async (category, action, emptyDescription) => {
    const detail = { id: 'historical-1', category, action, created_at: '2026-09-22T08:00:00Z', extra: {} }
    api.fetchGeneralAuditLogs.mockResolvedValue({ items: [detail], page: 1, page_size: 20, total: 1 })
    api.fetchGeneralAuditLog.mockResolvedValue(detail)
    await act(async () => root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category }))))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    const view = Array.from(host.querySelectorAll('button')).find((button) => button.textContent?.includes('查看'))
    await act(async () => view?.click())
    const content = document.body.querySelector('.ant-drawer-body')?.textContent || ''
    expect(content).toContain(emptyDescription)
    expect(content.match(/未采集/g)).toHaveLength(4)
    expect(content).not.toContain('已记录摘要')
  })

  it('shows Hermes Feishu outcome and external log ID', async () => {
    api.fetchGeneralAuditLogs.mockResolvedValue({
      items: [{
        id: 'feishu-1', category: 'feishu', actor_name: null,
        action: 'base.record.update', resource_type: 'feishu_resource', method: 'HERMES',
        summary: { result: 'succeeded', feishu_log_id: 'log-123' },
        created_at: '2026-09-22T08:00:00Z',
      }], page: 1, page_size: 20, total: 1,
    })
    await act(async () => root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'feishu' }))))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(api.fetchGeneralAuditLogs).toHaveBeenCalledWith(expect.objectContaining({ category: 'feishu' }))
    expect(host.textContent).toContain('修改飞书多维表格记录')
    expect(host.textContent).toContain('成功')
    expect(host.textContent).toContain('log-123')
  })

  it('shows deletion attempts and unresolved receipts with the Feishu record ID', async () => {
    const entry = {
      category: 'feishu',
      actor_name: '质量审计员',
      resource_type: 'quality.feishu.validation_master_plan_2026',
      created_at: '2026-09-22T08:00:00Z',
    }
    api.fetchGeneralAuditLogs.mockResolvedValue({
      items: [
        { ...entry, id: 'attempt-1', action: 'feishu_record_delete_requested',
          summary: { status: 'requested', feishu_record_id: 'rec-audit' } },
        { ...entry, id: 'result-1', action: 'feishu_record_delete_result',
          summary: { status: 'unknown', feishu_record_id: 'rec-audit' } },
      ],
      page: 1, page_size: 20, total: 2,
    })
    await act(async () => root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'feishu' }))))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(host.textContent).toContain('发起飞书记录删除')
    expect(host.textContent).toContain('已发起')
    expect(host.textContent).toContain('记录飞书删除结果')
    expect(host.textContent).toContain('待核对')
    expect(host.textContent).toContain('rec-audit')
  })

  it('shows a retry action when loading fails', async () => {
    api.fetchGeneralAuditLogs.mockRejectedValue(new Error('审计服务不可用'))
    await act(async () => {
      root.render(createElement(App, null, createElement(GeneralAuditLogClient, { category: 'operations' })))
    })
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
    expect(host.textContent).toContain('审计日志加载失败')
    expect(host.textContent?.replace(/\s/g, '')).toContain('重试')
  })
})
