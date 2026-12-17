'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { useCallback, useEffect, useState } from 'react'
import { Button, Card, Col, Collapse, Row, Select, Space, Statistic, Table, Tabs, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { ReloadOutlined } from '@ant-design/icons'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { getAgentModuleCoverage, type AgentModuleCoverage, type AgentModuleCoverageView } from '@/actions/settings'

const states = { not_integrated: '未接入', partial: '部分覆盖', integrated: '页面已覆盖', disabled: '全部停用' }
const toolStates = { enabled: '已启用', disabled: '已停用', excluded: '未开放' }
const webModes = { query: '可查询', confirmed_write: '确认后执行', human_only: '需人工处理', unsupported: '对话不可调用' }
const percent = (value: number | null) => value == null ? '不适用' : `${value}%`

type CoverageTool = AgentModuleCoverage['tools'][number]

function ToolDetails({ tools }: { tools: CoverageTool[] }) {
  return <Table rowKey="operation" size="small" dataSource={tools}
    pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 760 }} locale={{ emptyText: '该模块尚未声明工具' }} columns={[
      { title: '业务能力', dataIndex: 'summary' },
      { title: '操作标识', dataIndex: 'operation', ellipsis: true },
      { title: '目录状态', dataIndex: 'state', width: 100, render: (state: keyof typeof toolStates) => <Tag>{toolStates[state]}</Tag> },
      { title: 'Web 助手', width: 140, render: (_, tool) => (
        <Tag>{tool.state === 'disabled' && (tool.web_mode === 'query' || tool.web_mode === 'confirmed_write') ? '已停用' : webModes[tool.web_mode]}</Tag>
      ) },
      { title: '限制与原因', render: (_, tool) => tool.web_reason || '—' },
    ]} />
}

const qualityStates = { complete: '完整', partial: '部分完整', invalid: '异常', no_data: '无数据', unavailable: '不可用' }
const qualitySubjects = { plan: '生产计划', electricity: '用电量', forecast: '用电预测', error: '预测误差' }

function ModuleDetails({ moduleInfo }: { moduleInfo: AgentModuleCoverage }) {
  const [onlyMissing, setOnlyMissing] = useState(false)
  const scenarios = moduleInfo.scenarios ?? []
  const assessments = moduleInfo.quality ?? []
  return <Tabs items={[
    { key: 'pages', label: '页面覆盖', children: <>
      <Select aria-label="页面覆盖筛选" className="mb-3 min-w-40" value={onlyMissing ? 'missing' : 'all'}
        onChange={(value) => setOnlyMissing(value === 'missing')}
        options={[{ value: 'all', label: '全部业务页面' }, { value: 'missing', label: '仅看缺少只读查询' }]} />
      <Table rowKey="page_key" size="small" dataSource={moduleInfo.pages.filter((page) => !onlyMissing || page.query_count === 0)}
        pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 650 }}
        locale={{ emptyText: onlyMissing ? '没有未覆盖页面' : '该模块暂无有效业务页面' }} columns={[
          { title: '业务页面', dataIndex: 'page_name' },
          { title: '可用查询与缺口', width: 270, render: (_, page) => page.gap
            ? `${page.priority} · ${page.gap}` : page.queries?.join('、') || '—' },
          { title: '页面路径', dataIndex: 'route_path', ellipsis: true },
          { title: '注册工具', dataIndex: 'registered_count', width: 100 },
          { title: '启用工具', dataIndex: 'enabled_count', width: 100 },
          { title: 'Web 可用工具', dataIndex: 'web_enabled_count', width: 125 },
          { title: 'Web 覆盖', width: 110, render: (_, page) => <Tag>{page.web_enabled_count > 0 ? '已覆盖' : '未覆盖'}</Tag> },
        ]} />
    </> },
    { key: 'scenarios', label: '业务场景', children: moduleInfo.prerequisite || <Table
      rowKey="operation" size="small" dataSource={scenarios} pagination={false} scroll={{ x: 850 }}
      locale={{ emptyText: '暂未登记业务场景' }} columns={[
        { title: '可回答的问题', dataIndex: 'question', width: 220 },
        { title: '能力', width: 90, render: (_, item) => item.available ? item.statistics ? '统计分析' : '查询' : '未开放' },
        { title: '来源页面', render: (_, item) => item.source_pages.map(key =>
          moduleInfo.pages.find(page => page.page_key === key)?.page_name ?? key).join('、') || '—' },
        { title: '筛选参数', render: (_, item) => item.filters.join('、') || '—' },
        { title: '口径与限制', render: (_, item) => item.limitation || '—' },
      ]} /> },
    { key: 'quality', label: '数据质量', children: <Table rowKey="kind" size="small"
      dataSource={assessments} pagination={false} scroll={{ x: 680 }} locale={{ emptyText: '未评估' }}
      columns={[
        { title: '最近评估指标', render: (_, item) => qualitySubjects[item.kind] },
        { title: '月份', render: (_, item) => item.month.slice(0, 7) },
        { title: '质量', render: (_, item) => qualityStates[item.status] },
        { title: '有效 / 应有', render: (_, item) => `${item.valid} / ${item.expected}` },
        { title: '缺口', render: (_, item) => item.issues.join('、') || '—' },
        { title: '评估时间', render: (_, item) => new Date(item.assessed_at).toLocaleString('zh-CN') },
      ]} /> },
    { key: 'tools', label: '工具明细', children: <ToolDetails tools={moduleInfo.tools} /> },
  ]} />
}

export default function AgentModuleCoverageClient() {
  const [data, setData] = useState<AgentModuleCoverageView | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [state, setState] = useState<string>('all')
  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try { setData(await getAgentModuleCoverage()) }
    catch (cause) { setData(null); setError(getUserErrorMessage(cause instanceof Error ? cause.message : '模块接入情况读取失败', '模块接入情况读取失败')) }
    finally { setLoading(false) }
  }, [])
  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0)
    return () => window.clearTimeout(timer)
  }, [load])
  const columns: ColumnsType<AgentModuleCoverage> = [
    { title: '业务模块', dataIndex: 'module_name', width: 130 },
    { title: '工具接入状态', dataIndex: 'state', width: 130, render: (value: keyof typeof states) => <Tag>{states[value]}</Tag> },
    { title: '可用场景', width: 150, render: (_, item) => item.prerequisite ||
      `${item.scenarios?.filter(s => s.available).length ?? 0}/${item.scenarios?.length ?? 0}` },
    { title: '最近数据质量', width: 140, render: (_, item) => item.quality?.map(q =>
      `${qualitySubjects[q.kind]} · ${qualityStates[q.status]}`).join('、') || '未评估' },
    { title: '覆盖率', dataIndex: 'coverage_percent', width: 100, render: percent },
    { title: '页面覆盖', width: 120, render: (_, item) => `${item.covered_pages}/${item.total_pages}` },
    { title: '注册工具', dataIndex: 'registered_count', width: 100 },
    { title: '启用工具', dataIndex: 'enabled_count', width: 100 },
    { title: '未开放工具', dataIndex: 'excluded_count', width: 110 },
    { title: 'Web 可用工具', dataIndex: 'web_enabled_count', width: 120 },
    { title: 'Web 覆盖页面', dataIndex: 'web_enabled_pages', width: 120 },
  ]
  return <Space orientation="vertical" size={16} className="w-full">
    <PlatformNotice type="info" title="覆盖率按业务页面的工具绑定统计，不代表页面全部功能均可由助手执行。"
      description="页面覆盖率按注册绑定计算。Web 可用工具须已启用，并符合普通对话的查询或确认规则。实际调用仍受账号权限、数据范围和当轮上下文约束。系统设置不计入业务覆盖率。" />
    {error && <PlatformNotice type="error" title="模块接入情况读取失败" description={error} action={<Button onClick={() => void load()}>重试</Button>} />}
    {data && <Row gutter={[16, 16]}>
      <Col xs={24} sm={12} lg={6}><Card className="h-full"><Statistic title="已接入模块" value={`${data.modules.filter((item) => item.registered_count > 0).length}/${data.modules.length}`} /></Card></Col>
      <Col xs={24} sm={12} lg={6}><Card className="h-full"><Statistic title="已注册工具（含个人基础）" value={data.registered_count} /><div>目录启用 {data.enabled_count} 项 · Web 可用 {data.web_enabled_count} 项</div></Card></Col>
      <Col xs={24} sm={12} lg={6}><Card className="h-full"><Statistic title="业务页面覆盖率" value={percent(data.coverage_percent ?? null)} /><div>{data.covered_pages}/{data.total_pages} 页 · Web 覆盖 {data.web_enabled_pages} 页</div></Card></Col>
      <Col xs={24} sm={12} lg={6}><Card className="h-full"><Statistic title="未开放工具（含设置类）" value={data.excluded_count} /><div>个人基础工具 {data.personal_count} 项</div></Card></Col>
    </Row>}
    <Card title="模块能力接入" extra={<Button icon={<ReloadOutlined />} loading={loading} onClick={() => void load()}>刷新接入情况</Button>}>
      <Select aria-label="模块接入状态筛选" className="mb-4 min-w-40" value={state} onChange={setState}
        options={[{ value: 'all', label: '全部模块' }, ...Object.entries(states).map(([value, label]) => ({ value, label }))]} />
      {data && <div className="mb-3 text-xs text-[var(--color-text-secondary)]">具备可用场景的模块 {data.modules.filter(item => item.scenarios?.some(s => s.available)).length}/{data.modules.length} · {new Date(data.generated_at).toLocaleString()}</div>}
      <Table rowKey="module_code" columns={columns} loading={loading} scroll={{ x: 1400 }} pagination={false}
        dataSource={data?.modules.filter((item) => state === 'all' || item.state === state) ?? []}
        locale={{ emptyText: error ? '读取失败，请重试' : '暂无符合条件的模块' }}
        expandable={{ expandedRowRender: (item) => <ModuleDetails moduleInfo={item} /> }} />
    </Card>
    {data && <Collapse items={[{ key: 'personal', label: '个人基础工具', children: <ToolDetails tools={data.personal_tools} /> }]} />}
  </Space>
}
