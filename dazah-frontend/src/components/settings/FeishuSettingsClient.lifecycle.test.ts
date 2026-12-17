import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const lifecycle = vi.hoisted(() => ({
  effects: [] as Array<() => void | (() => void)>,
  setters: [] as Array<ReturnType<typeof vi.fn>>,
  stateIndex: 0,
  stateOverrides: new Map<number, unknown>(),
}))

const ui = vi.hoisted(() => ({
  form: {
    resetFields: vi.fn(),
    setFieldValue: vi.fn(),
    setFieldsValue: vi.fn(),
    validateFields: vi.fn(),
  },
  message: {
    error: vi.fn(),
    success: vi.fn(),
    warning: vi.fn(),
  },
  modal: { confirm: vi.fn() },
}))

const actions = vi.hoisted(() => ({
  createExternalIdentityBinding: vi.fn(),
  exportAgentTrace: vi.fn(),
  getAgentCapabilityImpacts: vi.fn(),
  getAgentConfirmations: vi.fn(),
  getAgentDeliveries: vi.fn(),
  getAgentRuntimeOverview: vi.fn(),
  getAgentToolCatalog: vi.fn(),
  getAgentToolCatalogPage: vi.fn(),
  getAgentTrace: vi.fn(),
  getExternalIdentityBindings: vi.fn(),
  getExternalIdentityConflicts: vi.fn(),
  getFeishuAuthorizations: vi.fn(),
  getLivzonFeishuConfig: vi.fn(),
  getLivzonFeishuGatewayStatus: vi.fn(),
  revokeFeishuAuthorization: vi.fn(),
  restartLivzonFeishuGateway: vi.fn(),
  saveLivzonFeishuConfig: vi.fn(),
  setAgentToolEnabled: vi.fn(),
  syncLivzonFeishuDirectory: vi.fn(),
  testLivzonFeishuConfig: vi.fn(),
  updateExternalIdentityBindingStatus: vi.fn(),
}))

const users = vi.hoisted(() => ({ getUsers: vi.fn() }))

vi.mock('react', async (importOriginal) => {
  const original = await importOriginal<typeof import('react')>()
  return {
    ...original,
    useCallback: vi.fn((callback) => callback),
    useEffect: vi.fn((effect: () => void | (() => void)) => {
      lifecycle.effects.push(effect)
    }),
    useState: vi.fn((initial: unknown) => {
      const index = lifecycle.stateIndex++
      const setter = vi.fn()
      lifecycle.setters.push(setter)
      return [
        lifecycle.stateOverrides.has(index)
          ? lifecycle.stateOverrides.get(index)
          : initial,
        setter,
      ]
    }),
  }
})

vi.mock('antd', () => {
  const Component = () => null
  const Descriptions = Object.assign(Component, { Item: Component })
  const Form = Object.assign(Component, {
    Item: Component,
    useForm: () => [ui.form],
  })
  const Input = Object.assign(Component, {
    Password: Component,
    Search: Component,
  })
  const ListItem = Object.assign(Component, { Meta: Component })
  const List = Object.assign(Component, { Item: ListItem })
  const Space = Object.assign(Component, { Compact: Component })
  return {
    Alert: Component,
    App: { useApp: () => ({ message: ui.message, modal: ui.modal }) },
    Button: Component,
    Card: Component,
    Col: Component,
    Descriptions,
    Divider: Component,
    Drawer: Component,
    Empty: Component,
    Form,
    Input,
    List,
    Pagination: Component,
    Row: Component,
    Select: Component,
    Space,
    Statistic: Component,
    Switch: Component,
    Table: Component,
    Tabs: Component,
    Tag: Component,
    Typography: { Text: Component, Title: Component },
  }
})

vi.mock('@/actions/settings', () => actions)
vi.mock('@/actions/users', () => users)

import FeishuSettingsClient, {
  AuthorizationConfirmation,
  Overview,
  ToolGovernance,
  TraceDelivery,
} from './FeishuSettingsClient'

interface ElementLike {
  props?: Record<string, unknown>
}

function walk(node: ReactNode | unknown): ElementLike[] {
  if (Array.isArray(node)) return node.flatMap(walk)
  if (typeof node !== 'object' || node === null) return []
  const element = node as ElementLike
  return [
    element,
    ...Object.values(element.props ?? {}).flatMap(walk),
  ]
}

function textOf(node: unknown): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (typeof node === 'object' && node !== null) {
    return textOf((node as ElementLike).props?.children)
  }
  return ''
}

function findButton(tree: unknown, text: string): ElementLike {
  const result = walk(tree).find(
    (element) =>
      typeof element.props?.onClick === 'function' && textOf(element).includes(text),
  )
  expect(result, `button ${text}`).toBeDefined()
  return result as ElementLike
}

function resetHooks(overrides: Record<number, unknown> = {}) {
  lifecycle.effects.length = 0
  lifecycle.setters.length = 0
  lifecycle.stateIndex = 0
  lifecycle.stateOverrides = new Map(
    Object.entries(overrides).map(([key, value]) => [Number(key), value]),
  )
}

function invokeEffects() {
  return lifecycle.effects.map((effect) => effect())
}

const config = {
  id: null,
  config_name: 'Livzon',
  app_id: 'cli_app',
  app_secret_configured: true,
  app_secret_masked: '***',
  tenant_id: 'tenant-a',
  gateway_enabled: true,
  allowed_group_chat_ids: ['oc_group'],
  require_group_mention: true,
  config_version: 3,
  is_active: true,
  updated_at: '2026-08-04T00:00:00Z',
  updated_by: 'admin',
}

const binding = {
  id: 'binding-1',
  tenant_id: 'tenant-a',
  platform: 'feishu' as const,
  app_fingerprint: 'cli_app',
  external_open_id: 'ou_user',
  local_user_id: '00000000-0000-0000-0000-000000000001',
  local_user_name: '张三',
  local_user_department: '质量部',
  source: 'admin' as const,
  status: 'active' as const,
  created_at: '2026-08-04T00:00:00Z',
  updated_at: '2026-08-04T00:00:00Z',
}

const tool = {
  operation: 'quality.create_deviation',
  module: 'quality',
  version: 'v1',
  summary: '创建偏差',
  status: 'active' as const,
  risk_level: 'high',
  write: true,
  confirmation_required: true,
  permission_key: 'quality:write',
  input_schema: { type: 'object' },
  output_schema: { type: 'object', 'x-dazah-schema-source': 'return_annotation' },
  timeout_seconds: 30,
  idempotent: false,
}

describe('FeishuSettingsClient governance lifecycle', () => {
  beforeEach(() => {
    resetHooks()
    vi.clearAllMocks()
    ui.form.validateFields.mockResolvedValue({
      app_id: ' cli_app ',
      app_secret: ' secret ',
      tenant_id: ' tenant-a ',
      gateway_enabled: true,
      allowed_group_chat_ids: ['oc_group'],
      require_group_mention: true,
    })
    actions.getLivzonFeishuConfig.mockResolvedValue(config)
    actions.getLivzonFeishuGatewayStatus.mockResolvedValue({
      gateway: 'connected',
      config_version: 3,
      gateway_reconnects: 1,
    })
    actions.getAgentRuntimeOverview.mockResolvedValue({
      pending_confirmations: 1,
      failed_deliveries: 0,
      latest_error_trace_id: 'trace-1',
      latest_error_at: '2026-08-04T00:00:00Z',
    })
    actions.getExternalIdentityBindings.mockResolvedValue({
      items: [binding], page: 1, page_size: 20, total: 1,
    })
    actions.getExternalIdentityConflicts.mockResolvedValue([])
    actions.getAgentToolCatalog.mockResolvedValue([tool])
    actions.getAgentToolCatalogPage.mockResolvedValue({
      items: [tool], page: 1, page_size: 20, total: 1,
    })
    actions.getAgentCapabilityImpacts.mockResolvedValue([
      { operation: tool.operation, automation_id: 'automation-1' },
    ])
    actions.getAgentConfirmations.mockResolvedValue({
      items: [], page: 1, page_size: 50, total: 0,
    })
    actions.getAgentDeliveries.mockResolvedValue({ items: [] })
    actions.getAgentTrace.mockResolvedValue({
      trace_id: 'trace-1',
      counts: { messages: 0, tool_calls: 1, confirmations: 0, domain_events: 0, deliveries: 0 },
      timeline: [],
    })
    actions.getFeishuAuthorizations.mockResolvedValue([])
    actions.saveLivzonFeishuConfig.mockResolvedValue(config)
    actions.restartLivzonFeishuGateway.mockResolvedValue({
      status: 'connected',
      message: '已恢复',
      previous_reconnects: 1,
      gateway_reconnects: 2,
      credential_version: 3,
      config_version: 3,
    })
    actions.testLivzonFeishuConfig.mockResolvedValue({
      status: 'ok', message: '诊断通过', steps: [{ name: 'token', status: 'ok' }],
    })
    actions.syncLivzonFeishuDirectory.mockResolvedValue({
      status: 'ok', message: '同步完成', bindings: { created: 1, existing: 0, conflicts: [] },
    })
    users.getUsers.mockResolvedValue({ items: [{ id: binding.local_user_id, name: '张三' }] })
    vi.stubGlobal('window', {
      setTimeout: (callback: () => void) => { callback(); return 1 },
      clearTimeout: vi.fn(),
    })
    vi.stubGlobal('URL', {
      createObjectURL: vi.fn(() => 'blob:test'),
      revokeObjectURL: vi.fn(),
    })
    vi.stubGlobal('document', {
      body: { appendChild: vi.fn() },
      createElement: vi.fn(() => ({
        click: vi.fn(),
        remove: vi.fn(),
        href: '',
        download: '',
      })),
    })
  })

  afterEach(() => vi.unstubAllGlobals())

  it('loads runtime status without contacting the retired channel', async () => {
    actions.getAgentRuntimeOverview.mockResolvedValue({ queued_runs: 2, running_runs: 1, pending_confirmations: 0 })
    const tree = FeishuSettingsClient()
    invokeEffects()
    await vi.waitFor(() => expect(actions.getAgentRuntimeOverview).toHaveBeenCalledOnce())
    expect(actions.getLivzonFeishuGatewayStatus).not.toHaveBeenCalled()
    expect(walk(tree).length).toBeGreaterThan(0)
  })

  it('renders tenant execution outcomes in the runtime overview', () => {
    const tree = Overview({
      health: {
        pending_confirmations: 1, failed_deliveries: 0,
        execution_metrics: {
          completion_pct: 75, handoff_pct: 25,
          duplicate_successful_writes: 0, failed_tool_calls: 2,
        },
      },
      loading: false, refreshErrors: [], refreshedAt: null, onNavigate: vi.fn(),
    })
    const outcome = walk(tree).find((node) => node.props?.title === '最近 7 天助手执行情况')
    expect(outcome?.props?.items).toHaveLength(4)
    expect(outcome?.props?.items).toEqual(expect.arrayContaining([
      expect.objectContaining({ label: '任务完成率', children: '75%' }),
      expect.objectContaining({ label: '重复成功写入', children: 0 }),
    ]))
  })

  it('loads tool governance and applies emergency policy changes', async () => {
    resetHooks({
      0: [tool],
      1: ['quality'],
      2: tool,
      3: [{ operation: tool.operation }],
      5: 1,
    })
    const tree = ToolGovernance()
    invokeEffects()
    await vi.waitFor(() => {
      expect(actions.getAgentToolCatalogPage).toHaveBeenCalled()
      expect(actions.getAgentToolCatalog).toHaveBeenCalled()
    })

    const table = walk(tree).find((element) => Array.isArray(element.props?.columns))
    const columns = table?.props?.columns as Array<Record<string, unknown>>
    for (const column of columns) {
      if (typeof column.render === 'function') {
        ;(column.render as (value: unknown, item: typeof tool) => unknown)(
          column.dataIndex === 'write' ? true : column.dataIndex === 'risk_level' ? 'high' : 'active',
          tool,
        )
      }
    }
    const operationTree = (columns.at(-1)?.render as (value: unknown, item: typeof tool) => unknown)(undefined, tool)
    const toggle = walk(operationTree).find((element) => typeof element.props?.onChange === 'function')
    ;(toggle?.props?.onChange as (enabled: boolean) => void)(false)
    await ui.modal.confirm.mock.calls.at(-1)?.[0].onOk()
    expect(actions.setAgentToolEnabled).toHaveBeenCalledWith(tool.operation, false)
  })

  it('loads archived confirmation records without fetching channel grants', async () => {
    AuthorizationConfirmation()
    invokeEffects()
    await vi.waitFor(() => expect(actions.getAgentConfirmations).toHaveBeenCalled())
    expect(actions.getFeishuAuthorizations).not.toHaveBeenCalled()
  })

  it('loads deliveries, queries trace data and exports safe diagnostics', async () => {
    const trace = {
      trace_id: 'trace-1',
      counts: {
        messages: 1,
        tool_calls: 1,
        confirmations: 1,
        domain_events: 1,
        deliveries: 1,
        capability_searches: 1,
        audit_receipts: 1,
      },
      timeline: [{
        type: 'tool', id: 'event-1', occurred_at: config.updated_at, status: 'executed',
        summary: '工具执行', error_code: null,
      }],
    }
    resetHooks({ 0: 'failed', 1: [{ id: 'delivery-1', status: 'failed' }], 2: false })
    actions.exportAgentTrace.mockResolvedValue({ filename: 'trace.json', content: '{}' })
    const onQuery = vi.fn().mockResolvedValue(undefined)
    const onTraceIdChange = vi.fn()
    const tree = TraceDelivery({
      traceId: 'trace-1',
      trace,
      onTraceIdChange,
      onQuery,
    })
    invokeEffects()
    await vi.waitFor(() => expect(actions.getAgentDeliveries).toHaveBeenCalledWith('failed'))

    await (findButton(tree, '查询').props?.onClick as () => Promise<void>)()
    await (findButton(tree, '导出安全诊断').props?.onClick as () => Promise<void>)()
    expect(onQuery).toHaveBeenCalledWith('trace-1')
    expect(actions.exportAgentTrace).toHaveBeenCalledWith('trace-1')
    expect(walk(tree).some(
      (element) => element.props?.title === '调用链路（Trace）用于定位故障',
    )).toBe(false)

    const traceInput = walk(tree).find(
      (element) => element.props?.placeholder === '输入调用链路编号或运行编号',
    )
    ;(traceInput?.props?.onChange as (event: { target: { value: string } }) => void)(
      { target: { value: 'trace-2' } },
    )
    expect(onTraceIdChange).toHaveBeenCalledWith('trace-2')

    const list = walk(tree).find((element) => typeof element.props?.renderItem === 'function')
    ;(list?.props?.renderItem as (item: typeof trace.timeline[number]) => unknown)(trace.timeline[0])
    const table = walk(tree).find((element) => Array.isArray(element.props?.columns))
    const columns = table?.props?.columns as Array<Record<string, unknown>>
    const channelColumn = columns.find((column) => column.dataIndex === 'channel')
    expect((channelColumn?.render as (value: string) => unknown)('feishu')).toBeDefined()
    expect((channelColumn?.render as (value: string) => unknown)('custom')).toBeDefined()
    const statusColumn = columns.find(
      (column) => column.dataIndex === 'status',
    )
    ;(statusColumn?.render as (value: string) => unknown)('failed')
    expect((table?.props?.rowKey as (item: { id: number }) => string)({ id: 7 })).toBe('7')
  })
})
