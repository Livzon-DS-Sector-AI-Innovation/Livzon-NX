'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { useCallback, useEffect, useState } from 'react'
import {
  AuditOutlined,
  CloudServerOutlined,
  ReloadOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  ToolOutlined,
} from '@ant-design/icons'
import { App, Button, Card, Descriptions, Divider, Drawer, Empty, Input, List, Pagination, Select, Space, Statistic, Switch, Table, Tag, Typography } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import type { ColumnsType } from 'antd/es/table'
import {
  exportAgentTrace,
  getAgentCapabilityImpacts,
  getAgentConfirmations,
  getAgentDeliveries,
  getAgentRuntimeOverview,
  getAgentToolCatalog,
  getAgentToolCatalogPage,
  getAgentTrace,
  setAgentToolEnabled,
  type AgentConfirmationGovernanceItem,
  type AgentToolCatalogEntry,
  type AgentTraceResult,
  type AgentRuntimeOverview,
} from '@/actions/settings'
import MemoryGovernanceClient from './MemoryGovernanceClient'
import AgentModuleCoverageClient from './AgentModuleCoverageClient'
import SettingsSegmentedNav from './SettingsSegmentedNav'
import SettingsSubnav from './SettingsSubnav'

const { Text, Title } = Typography

export const agentManagementTabKeys = [
  'overview',
  'module-coverage',
  'tools',
  'authorizations',
  'trace',
] as const

const statusLabels: Record<string, string> = {
  active: '有效',
  suspended: '暂停',
  revoked: '已撤销',
  pending: '待处理',
  executed: '已执行',
  rejected: '已拒绝',
  expired: '已过期',
  failed: '失败',
  connected: '已连接',
  inactive: '未启用',
  starting: '连接中',
  restarting: '重启中',
  retry: '等待重试',
  sent: '已发送',
  delivered: '已送达',
  recorded: '已记录',
  unknown: '未知',
}

const traceEventLabels: Record<string, string> = {
  tool_call: '工具调用',
  inbound_message: '收到消息',
  assistant_response: '助手回复',
  confirmation: '业务确认',
  domain_event: '业务事件',
  delivery: '消息投递',
  capability_search: '能力发现',
  audit_receipt: '审计收据',
}

const channelLabels: Record<string, string> = {
  feishu: '飞书',
  web: '网页',
}

function statusTag(status: string) {
  const color = status === 'active' || status === 'connected' || status === 'executed'
    ? 'green'
    : status === 'failed' || status === 'revoked'
      ? 'red'
      : status === 'pending' || status === 'starting' || status === 'restarting'
        ? 'orange'
        : 'default'
  return <Tag color={color}>{statusLabels[status] || status}</Tag>
}

function formatDate(value?: string | null) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

function downloadTextFile(filename: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function Overview({ health, loading, refreshErrors, refreshedAt, onNavigate }: {
  health: AgentRuntimeOverview | null
  loading: boolean
  refreshErrors: string[]
  refreshedAt: string | null
  onNavigate: (key: string, traceId?: string) => void
}) {
  const unavailable = loading ? "加载中" : "未获取"
  const metrics = health?.execution_metrics
  return (
    <Space orientation="vertical" size={16} className="w-full">
      <Text type="secondary">最近刷新 {formatDate(refreshedAt)}</Text>
      {refreshErrors.length > 0 && <Alert type="error" showIcon title="运行数据加载失败" />}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Card><Statistic title="排队中" value={health?.queued_runs ?? unavailable} /></Card>
        <Card><Statistic title="执行中" value={health?.running_runs ?? unavailable} /></Card>
        <Card><Statistic title="待确认" value={health?.pending_confirmations ?? unavailable} /></Card>
      </div>
      {metrics && <Descriptions title="最近 7 天助手执行情况" size="small" column={{ xs: 1, md: 2 }} items={[
        { key: "completion", label: "任务完成率", children: metrics.completion_pct == null ? "—" : `${metrics.completion_pct}%` },
        { key: "handoff", label: "人工接管率", children: metrics.handoff_pct == null ? "—" : `${metrics.handoff_pct}%` },
        { key: "duplicates", label: "重复成功写入", children: metrics.duplicate_successful_writes },
        { key: "failed", label: "失败工具调用", children: metrics.failed_tool_calls },
      ]} />}
      {health?.latest_error_trace_id && (
        <Button type="link" onClick={() => onNavigate("trace", health.latest_error_trace_id || undefined)}>
          查看最近失败链路
        </Button>
      )}
    </Space>
  )
}

function ToolGovernance() {
  const { message, modal } = App.useApp()
  const [items, setItems] = useState<AgentToolCatalogEntry[]>([])
  const [moduleOptions, setModuleOptions] = useState<string[]>([])
  const [selected, setSelected] = useState<AgentToolCatalogEntry | null>(null)
  const [impacts, setImpacts] = useState<Array<Record<string, unknown>>>([])
  const [page, setPage] = useState(1)
  const [total, setTotal] = useState(0)
  const [keyword, setKeyword] = useState('')
  const [module, setModule] = useState<string>()
  const [risk, setRisk] = useState<string>()
  const [status, setStatus] = useState<string>()
  const [loading, setLoading] = useState(false)
  const selectedOutputSchemaSource = selected?.output_schema?.['x-dazah-schema-source']
  const selectedOutputSchemaIsInferred = selectedOutputSchemaSource === 'return_annotation'

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [catalog, impactRows] = await Promise.all([
        getAgentToolCatalogPage({ page, pageSize: 20, keyword, module, riskLevel: risk, status }),
        getAgentCapabilityImpacts(),
      ])
      setItems(catalog.items)
      setTotal(catalog.total)
      setImpacts(impactRows)
    } finally {
      setLoading(false)
    }
  }, [keyword, module, page, risk, status])

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0)
    return () => window.clearTimeout(timer)
  }, [load])
  useEffect(() => {
    let active = true
    void getAgentToolCatalog().then((catalog) => {
      if (!active) return
      setModuleOptions(
        Array.from(new Set(catalog.map((item) => item.module || 'platform'))).sort(),
      )
    })
    return () => {
      active = false
    }
  }, [])

  const toggle = (item: AgentToolCatalogEntry, enabled: boolean) => {
    const affected = impacts.filter((impact) => impact.operation === item.operation)
    modal.confirm({
      title: enabled ? '启用 Agent 能力' : '紧急禁用 Agent 能力',
      content: enabled
        ? `确认启用 ${item.operation}。`
        : `禁用后模型、Skill 和自动化均不能调用该能力。当前识别到 ${affected.length} 个自动化影响项。`,
      okButtonProps: { danger: !enabled },
      async onOk() {
        await setAgentToolEnabled(item.operation, enabled)
        message.success(enabled ? '能力已启用' : '能力已禁用')
        await load()
      },
    })
  }

  const columns: ColumnsType<AgentToolCatalogEntry> = [
    { title: 'Operation', dataIndex: 'operation', width: 250, ellipsis: true },
    { title: '摘要', dataIndex: 'summary', width: 280, ellipsis: true },
    { title: '模块', dataIndex: 'module', width: 110, render: (value) => value || 'platform' },
    { title: '版本', dataIndex: 'version', width: 90 },
    { title: '读写', dataIndex: 'write', width: 80, render: (value) => value ? <Tag color="orange">写</Tag> : <Tag>读</Tag> },
    { title: '风险', dataIndex: 'risk_level', width: 90, render: (value) => <Tag color={value === 'high' ? 'red' : value === 'medium' ? 'orange' : 'blue'}>{value}</Tag> },
    { title: '确认', dataIndex: 'confirmation_required', width: 80, render: (value) => value ? '需要' : '无需' },
    { title: '状态', dataIndex: 'status', width: 90, render: statusTag },
    {
      title: '操作',
      fixed: 'right',
      width: 150,
      render: (_, item) => (
        <Space>
          <Button type="link" onClick={() => setSelected(item)}>详情</Button>
          <Switch checked={item.status === 'active'} onChange={(value) => toggle(item, value)} />
        </Space>
      ),
    },
  ]

  return (
    <Card title="企业能力目录与策略">
      <MemoryGovernanceClient />
      <Divider />
      <Space className="mb-4" wrap>
        <Input.Search placeholder="搜索 operation 或摘要" allowClear style={{ width: 280 }} onSearch={(value) => { setPage(1); setKeyword(value) }} />
        <Select aria-label="模块" allowClear placeholder="模块" style={{ width: 140 }} options={moduleOptions.map((value) => ({ value }))} onChange={(value) => { setPage(1); setModule(value) }} />
        <Select allowClear placeholder="风险" style={{ width: 120 }} options={['low', 'medium', 'high'].map((value) => ({ value }))} onChange={(value) => { setPage(1); setRisk(value) }} />
        <Select allowClear placeholder="状态" style={{ width: 120 }} options={[{ value: 'active', label: '有效' }, { value: 'disabled', label: '停用' }]} onChange={(value) => { setPage(1); setStatus(value) }} />
      </Space>
      <Table rowKey="operation" columns={columns} dataSource={items} loading={loading} pagination={false} scroll={{ x: 1350 }} />
      <Pagination className="mt-4 text-right" current={page} pageSize={20} total={total} onChange={setPage} />
      <Drawer title={selected?.operation || '能力详情'} size={680} open={!!selected} onClose={() => setSelected(null)}>
        {selected && (
          <Space orientation="vertical" className="w-full">
            <Descriptions column={1} size="small" bordered>
              <Descriptions.Item label="摘要">{selected.summary}</Descriptions.Item>
              <Descriptions.Item label="模块">{selected.module || 'platform'}</Descriptions.Item>
              <Descriptions.Item label="版本">{selected.version}</Descriptions.Item>
              <Descriptions.Item label="状态">{statusTag(selected.status)}</Descriptions.Item>
              <Descriptions.Item label="读写">{selected.write ? <Tag color="orange">写</Tag> : <Tag>读</Tag>}</Descriptions.Item>
              <Descriptions.Item label="风险"><Tag color={selected.risk_level === 'high' ? 'red' : selected.risk_level === 'medium' ? 'orange' : 'blue'}>{selected.risk_level}</Tag></Descriptions.Item>
              <Descriptions.Item label="人工确认">{selected.confirmation_required ? '需要' : '无需'}</Descriptions.Item>
              <Descriptions.Item label="权限键">{selected.permission_key || '—'}</Descriptions.Item>
              <Descriptions.Item label="超时">{selected.timeout_seconds} 秒</Descriptions.Item>
              <Descriptions.Item label="幂等">{selected.idempotent ? '是' : '否'}</Descriptions.Item>
              <Descriptions.Item label="受影响自动化">{impacts.filter((item) => item.operation === selected.operation).length}</Descriptions.Item>
            </Descriptions>
            <Title level={5}>输入数据结构</Title>
            <pre className="max-h-72 overflow-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify(selected.input_schema, null, 2)}</pre>
            <Space>
              <Title level={5} className="!mb-0">输出数据结构</Title>
              <Tag color={selectedOutputSchemaIsInferred ? 'gold' : 'green'}>
                {selectedOutputSchemaIsInferred ? '通用契约 · 待细化' : '字段级契约'}
              </Tag>
            </Space>
            {selectedOutputSchemaIsInferred && (
              <Alert
                type="warning"
                showIcon
                title="当前数据结构由处理程序的返回类型推导，仅保证容器类型；字段级输出仍需由业务模块补充。"
              />
            )}
            <pre className="max-h-72 overflow-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify(selected.output_schema, null, 2)}</pre>
          </Space>
        )}
      </Drawer>
    </Card>
  )
}

function AuthorizationConfirmation() {
  const [confirmations, setConfirmations] = useState<AgentConfirmationGovernanceItem[]>([])
  const [confirmationStatus, setConfirmationStatus] = useState<string>()

  const loadConfirmations = useCallback(async () => {
    const result = await getAgentConfirmations({ pageSize: 50, status: confirmationStatus })
    setConfirmations(result.items)
  }, [confirmationStatus])
  useEffect(() => {
    const timer = window.setTimeout(() => void loadConfirmations(), 0)
    return () => window.clearTimeout(timer)
  }, [loadConfirmations])

  const confirmationColumns: ColumnsType<AgentConfirmationGovernanceItem> = [
    { title: '摘要', dataIndex: 'summary', ellipsis: true },
    { title: 'Operation', dataIndex: 'operation', width: 230, ellipsis: true },
    { title: '风险', dataIndex: 'risk_level', width: 90, render: (value) => <Tag>{value}</Tag> },
    { title: '状态', dataIndex: 'status', width: 100, render: statusTag },
    { title: '创建时间', dataIndex: 'created_at', width: 180, render: formatDate },
    { title: '过期时间', dataIndex: 'expires_at', width: 180, render: formatDate },
  ]

  return (
    <Space orientation="vertical" size={16} className="w-full">
      <Card title="业务确认记录">
        <Select
          allowClear
          placeholder="状态"
          style={{ width: 140 }}
          options={['pending', 'executed', 'rejected', 'expired', 'failed'].map((value) => ({ value, label: statusLabels[value] }))}
          onChange={setConfirmationStatus}
          className="mb-4"
        />
        <Table rowKey="id" columns={confirmationColumns} dataSource={confirmations} scroll={{ x: 1050 }} />
      </Card>
    </Space>
  )
}

function TraceDelivery({
  traceId,
  trace,
  onTraceIdChange,
  onQuery,
}: {
  traceId: string
  trace: AgentTraceResult | null
  onTraceIdChange: (value: string) => void
  onQuery: (traceId: string) => Promise<void>
}) {
  const { message } = App.useApp()
  const [deliveryStatus, setDeliveryStatus] = useState<string>()
  const [deliveries, setDeliveries] = useState<Array<Record<string, unknown>>>([])
  const [deliveryLoading, setDeliveryLoading] = useState(false)
  const [deliveryError, setDeliveryError] = useState<string>()

  const loadDeliveries = useCallback(async () => {
    setDeliveryLoading(true)
    setDeliveryError(undefined)
    try {
      const result = await getAgentDeliveries(deliveryStatus)
      const source = Array.isArray(result) ? result : Array.isArray(result.items) ? result.items : []
      setDeliveries(source as Array<Record<string, unknown>>)
    } catch (error) {
      const detail = error instanceof Error ? error.message : '加载投递队列失败'
      setDeliveryError(detail)
      message.error(detail)
    } finally {
      setDeliveryLoading(false)
    }
  }, [deliveryStatus, message])
  useEffect(() => {
    const timer = window.setTimeout(() => void loadDeliveries(), 0)
    return () => window.clearTimeout(timer)
  }, [loadDeliveries])

  const deliveryColumns: ColumnsType<Record<string, unknown>> = [
    { title: '投递编号', dataIndex: 'id', width: 230, ellipsis: true },
    { title: '运行编号', dataIndex: 'run_id', width: 230, ellipsis: true },
    { title: '渠道', dataIndex: 'channel', width: 90, render: (value) => channelLabels[String(value)] || String(value) },
    { title: '状态', dataIndex: 'status', width: 110, render: (value) => statusTag(String(value)) },
    { title: '尝试次数', dataIndex: 'attempt_count', width: 100 },
    { title: '错误码', dataIndex: 'last_error_code', width: 180, ellipsis: true },
    { title: '飞书消息 ID', dataIndex: 'external_message_id', width: 200, ellipsis: true },
  ]

  return (
    <Space orientation="vertical" size={16} className="w-full">
      <Card title="调用链路查询">
        <Space.Compact className="mb-4 w-full max-w-[720px]">
          <Input value={traceId} onChange={(event) => onTraceIdChange(event.target.value)} placeholder="输入调用链路编号或运行编号" />
          <Button
            type="primary"
            icon={<SearchOutlined />}
            disabled={!traceId.trim()}
            onClick={() => onQuery(traceId.trim())}
          >
            查询
          </Button>
        </Space.Compact>
        {trace ? (
          <>
            <Descriptions size="small" className="mb-4">
              <Descriptions.Item label="工具调用">{trace.counts.tool_calls}</Descriptions.Item>
              <Descriptions.Item label="会话事件">{trace.counts.messages}</Descriptions.Item>
              <Descriptions.Item label="确认">{trace.counts.confirmations}</Descriptions.Item>
              <Descriptions.Item label="领域事件">{trace.counts.domain_events}</Descriptions.Item>
              <Descriptions.Item label="投递">{trace.counts.deliveries}</Descriptions.Item>
              <Descriptions.Item label="能力发现">{trace.counts.capability_searches}</Descriptions.Item>
              <Descriptions.Item label="审计收据">{trace.counts.audit_receipts}</Descriptions.Item>
            </Descriptions>
            <Button
              className="mb-4"
              onClick={async () => {
                try {
                  const exported = await exportAgentTrace(trace.trace_id)
                  downloadTextFile(exported.filename, exported.content)
                  message.success('已导出脱敏链路诊断文件')
                } catch (error) {
                  message.error(getUserErrorMessage(error instanceof Error ? error.message : '调用链路导出失败'))
                }
              }}
            >
              导出安全诊断
            </Button>
            <List
              dataSource={trace.timeline}
              locale={{ emptyText: '该调用链路暂无事件' }}
              renderItem={(item) => (
                <List.Item>
                  <List.Item.Meta title={`${traceEventLabels[item.type] || item.type} · ${item.summary}`} description={`${formatDate(item.occurred_at)} · ${item.error_code || '无错误码'}`} />
                  {statusTag(item.status)}
                </List.Item>
              )}
            />
          </>
        ) : <Empty description="输入链路编号查询完整调用过程" />}
      </Card>
      <Card title="飞书投递队列">
        <Select
          allowClear
          placeholder="投递状态"
          style={{ width: 160 }}
          options={['pending', 'retry', 'sent', 'delivered', 'failed'].map((value) => ({ value, label: statusLabels[value] }))}
          onChange={setDeliveryStatus}
          className="mb-4"
        />
        <Table
          rowKey={(item) => String(item.id)}
          columns={deliveryColumns}
          dataSource={deliveries}
          loading={deliveryLoading}
          locale={{ emptyText: deliveryError || '暂无自动任务投递记录' }}
          scroll={{ x: 1150 }}
        />
      </Card>
    </Space>
  )
}

const agentSections = [
  { key: 'runtime', label: '运行与接入', views: ['overview', 'module-coverage'] },
  { key: 'identity', label: '身份与授权', views: ['authorizations'] },
  { key: 'capabilities', label: '能力与诊断', views: ['tools', 'trace'] },
] as const

export default function FeishuSettingsClient() {
  const { message } = App.useApp()
  const [activeKey, setActiveKey] = useState('overview')
  const activeSection = agentSections.find((item) => item.views.some((key) => key === activeKey)) ?? agentSections[0]
  const [health, setHealth] = useState<AgentRuntimeOverview | null>(null)
  const [traceQuery, setTraceQuery] = useState<{
    traceId: string
    result: AgentTraceResult | null
  }>({ traceId: '', result: null })
  const [loading, setLoading] = useState(true)
  const [refreshErrors, setRefreshErrors] = useState<string[]>([])
  const [refreshedAt, setRefreshedAt] = useState<string | null>(null)

  const queryTrace = useCallback(async (traceId: string) => {
    const normalizedTraceId = traceId.trim()
    if (!normalizedTraceId) return
    setTraceQuery({ traceId: normalizedTraceId, result: null })
    try {
      const result = await getAgentTrace(normalizedTraceId)
      setTraceQuery({ traceId: normalizedTraceId, result })
    } catch (error) {
      message.error(getUserErrorMessage(error instanceof Error ? error.message : '调用链路查询失败'))
    }
  }, [message])

  const loadOverview = useCallback(async () => {
    setLoading(true)
    const [healthResult] = await Promise.allSettled([getAgentRuntimeOverview()])
    const errors: string[] = []
    if (healthResult.status === 'fulfilled') setHealth(healthResult.value)
    else { setHealth(null); errors.push('任务状态') }
    setRefreshErrors(errors)
    if (errors.length === 0) setRefreshedAt(new Date().toISOString())
    setLoading(false)
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => void loadOverview(), 0)
    return () => window.clearTimeout(timer)
  }, [loadOverview])

  const items = [
    {
      key: 'overview',
      label: '运行总览',
      icon: <CloudServerOutlined />,
      children: <Overview health={health} loading={loading} refreshErrors={refreshErrors} refreshedAt={refreshedAt} onNavigate={(key, traceId) => { if (traceId) void queryTrace(traceId); setActiveKey(key) }} />,
    },
    {
      key: 'module-coverage',
      label: '模块能力接入',
      icon: <ToolOutlined />,
      children: <AgentModuleCoverageClient />,
    },
    {
      key: 'tools',
      label: '能力目录与策略',
      icon: <ToolOutlined />,
      children: <ToolGovernance />,
    },
    {
      key: 'authorizations',
      label: '授权与确认',
      icon: <SafetyCertificateOutlined />,
      children: <AuthorizationConfirmation />,
    },
    {
      key: 'trace',
      label: '调用链路与投递诊断',
      icon: <AuditOutlined />,
      children: (
        <TraceDelivery
          traceId={traceQuery.traceId}
          trace={traceQuery.result}
          onTraceIdChange={(traceId) => setTraceQuery({ traceId, result: null })}
          onQuery={queryTrace}
        />
      ),
    },
  ]

  return (
    <div className="w-full">
      <div className="mb-5">
        <SettingsSegmentedNav
          ariaLabel="Agent 管理分类"
          items={agentSections}
          activeKey={activeSection.key}
          onChange={(key) => setActiveKey(agentSections.find((item) => item.key === key)?.views[0] ?? agentSections[0].views[0])}
          panelId="agent-section-panel"
        />
      </div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <span aria-hidden="true" className="flex size-12 shrink-0 items-center justify-center rounded-[var(--rounded-lg)] border border-[var(--color-hairline-soft)] bg-[var(--color-canvas)] text-xl text-[var(--color-primary)]"><RobotOutlined /></span>
          <div>
            <h2 className="m-0 text-xl font-semibold text-[var(--color-ink-deep)]">Livzon Agent管理</h2>
          </div>
        </div>
        <Button loading={loading} icon={<ReloadOutlined />} onClick={() => void loadOverview()}>刷新运行状态</Button>
      </div>
      <div id="agent-section-panel" role="tabpanel" aria-labelledby={`agent-section-panel-tab-${activeSection.key}`}>
      <SettingsSubnav ariaLabel="Livzon Agent管理子导航" activeKey={activeKey} onChange={setActiveKey} items={items.filter((item) => activeSection.views.some((key) => key === item.key))} />
      </div>
    </div>
  )
}

export {
  AuthorizationConfirmation,
  Overview,
  ToolGovernance,
  TraceDelivery,
}
