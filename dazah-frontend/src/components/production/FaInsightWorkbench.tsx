'use client'

import { useState } from 'react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { BulbOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Empty, Flex, Pagination, Result, Select, Space, Spin, Tabs, Tag, Typography, theme } from 'antd'
import { useSaveField, useViewFields } from '@/components/shared/PageViewState'
import { useAuthStore } from '@/stores/auth'
import { IPC_PHOTO_PRODUCTS } from '@/lib/production-overview-sections'
import { allowedInsights, insightKey, insightLabel, insightPath, INSIGHTS_PAGE_KEY, type InsightScope } from '@/lib/production-workbench'
import type { components } from '@/types/generated/schema'
import { useProductionPermissions } from './useProductionPermissions'
import FaInquiry from './FaInquiry'
import FaInsightDetail from './FaInsightDetail'
import styles from './FaInsights.module.css'

type Workbench = components['schemas']['Workbench']
type Tab = 'current' | 'history' | 'library'

const tabNames = { current: '主动分析', ask: '智能问答', history: '分析记录', library: '生产经验库' }
const status = { open: '待核查', pending: '待补查', review: '待复核', closed: '已核查', accepted: '已入库' }
const sourceLabels = { production: '排产和产量', equipment: '设备记录', anomaly: '异常登记' }

async function load(scope: InsightScope, tab: Tab, page: number, signal: AbortSignal): Promise<Workbench> {
  const key = { current: 'current_page', history: 'page', library: 'library_page' }[tab]
  const res = await fetch(insightPath(insightKey(scope)) + '?' + key + '=' + page, {
    headers: { 'X-Dazah-Page-Key': INSIGHTS_PAGE_KEY }, cache: 'no-store', signal,
  })
  if (!res.ok) throw new Error(String(res.status))
  const { data }: { data: Workbench } = await res.json()
  if (data?.product !== scope.product || data.workshop !== scope.workshop || data.stage !== scope.stage) {
    throw new Error('403')
  }
  return data
}

export default function FaInsightWorkbench() {
  const { authorizationKey } = useProductionPermissions(INSIGHTS_PAGE_KEY)
  const user = useAuthStore(state => state.user)
  const scopes = allowedInsights(user)
  return scopes.length ? <Selector key={authorizationKey} scopes={scopes} />
    : <Result status="403" title="无权访问智能分析" subTitle="需要智能分析及对应产品、车间和工段的查询权限。" />
}

function Selector({ scopes }: { scopes: InsightScope[] }) {
  // 账号或授权变化时，连同查询缓存一起重建。产品、工段切换只替换业务内容。
  const [client] = useState(() => new QueryClient())
  return <QueryClientProvider client={client}><Board scopes={scopes} /></QueryClientProvider>
}

function ExtractionSummary({ values }: { values: NonNullable<Workbench['extraction']> }) {
  const { token } = theme.useToken()
  const amount = (value: number | null, unit = ' kg') => value == null ? '—' :
    value.toLocaleString('zh-CN', { maximumFractionDigits: 6 }) + unit
  const time = (value: string | null) => value ? new Date(value).toLocaleString('sv-SE', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  }) : '—'
  const items = [
    ['提炼计划', amount(values.planned)], ['计划表实际完成', amount(values.reported)],
    ['入库总账', amount(values.inbound)], ['入库完成率', amount(values.completion, '%')],
    ['计划缺口', amount(values.gap)], ['待确认明细', amount(values.pending, ' 笔')],
  ]
  return <Flex vertical gap={8} role="group" aria-label="本期提炼情况"
    style={{ padding: '12px 16px', borderTop: '1px solid ' + token.colorBorderSecondary }}>
    <Flex wrap align="center" gap={16}>
      <Typography.Text strong>扎账周期　{values.start} 至 {values.end}</Typography.Text>
      {items.map(([name, value]) => <Space size={6} key={name}>
        <Typography.Text type="secondary">{name}</Typography.Text>
        <Typography.Text strong>{value}</Typography.Text>
      </Space>)}
    </Flex>
    <Flex wrap gap={12}>
      <Typography.Text type="secondary">最近入库 {values.last_inbound ?? '—'}</Typography.Text>
      <Typography.Text type="secondary">总账同步 {time(values.ledger_synced)}</Typography.Text>
      <Typography.Text type="secondary">明细同步 {time(values.detail_synced)}</Typography.Text>
      {values.notices.map(note => <Typography.Text key={note} type="secondary">{note}</Typography.Text>)}
    </Flex>
  </Flex>
}

function Board({ scopes }: { scopes: InsightScope[] }) {
  const fields = useViewFields()
  const [key, select] = useState(() => fields?.get('scope') ?? '103/FA')
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const scope = scopes.find(item => insightKey(item) === key) ?? scopes[0]
  const scopeKey = insightKey(scope)
  useSaveField('scope', scopeKey)
  const fermentation = scope.stage === 'fermentation'
  const pending = scope.workshop === 'pending-extract'
  const extractionSources = (pending ? '' : '提炼接收台账、') + '提炼计划、成品入库总账和明细'
  const source = fermentation ? sourceLabels.production : scope.stage === 'extraction' ? extractionSources : '预混计划和仓储入库'
  const countLabel = fermentation ? '笔产量' : scope.stage === 'extraction' ? '条接收记录' : '批已确认入库'
  const unavailable = fermentation ? '暂无可用排产，计划相关分析未执行' : scope.stage === 'extraction' ? '本期暂无有效提炼计划' : '仓储入库快照暂不可用，未核对实际入库'
  const { token } = theme.useToken()
  const [tab, setTab] = useState<Tab>('current')
  const [page, setPage] = useState(1)
  const [kind, setKind] = useState<string>()
  const [selected, setSelected] = useState('')
  function selectScope(next: InsightScope) {
    if (scope === next) return
    setPage(1)
    setKind(undefined)
    setSelected('')
    select(insightKey(next))
  }
  const stages = scopes.filter(item => item.product === scope.product)
  const stageSwitch = stages.length > 1 && <Space.Compact role="group" aria-label="选择工段">
    {stages.map(item => <Button key={item.stage} disabled={busy} aria-pressed={item === scope}
      type={item === scope ? 'primary' : 'default'} onClick={() => selectScope(item)}>
      {item.stage === 'fermentation' ? '发酵' : '提炼'}
    </Button>)}
  </Space.Compact>
  const products = <Flex gap={8} wrap role="group" aria-label="选择产品">
    {IPC_PHOTO_PRODUCTS.map(({ key: code, label }) => {
      const target = scopes.find(item => item.product === code)
      const active = code === scope.product
      return target && <Button key={code} style={{ flex: '1 0 118px' }} type={active ? 'primary' : 'default'}
        disabled={busy} aria-pressed={active} onClick={() => { if (!active) selectScope(target) }}>{label}</Button>
    })}
  </Flex>

  // 同一响应已包含主动分析、分析记录和经验库的第一页。
  const pageTab = page === 1 ? 'current' : tab
  const query = useQuery({
    queryKey: ['production', scopeKey, 'insights', pageTab, page],
    queryFn: ({ signal }) => load(scope, pageTab, page, signal), retry: false, gcTime: 0,
    refetchOnWindowFocus: !busy, refetchInterval: busy ? false : 120000,
  })
  const data = query.isError ? undefined : query.data
  const denied = query.isError && ['401','403'].includes(query.error.message)
  const header = <Flex className={styles.header} role="group" aria-label="分析概况" align="center" wrap gap={12}>
    <Space wrap>
      <Typography.Title level={4} style={{ margin: 0 }}><BulbOutlined style={{ color: token.colorPrimary }} /> {IPC_PHOTO_PRODUCTS.find(item => item.key === scope.product)?.label}</Typography.Title>
      <Tag color="purple">{insightLabel(scope)}</Tag>
      {data && <Tag color={data.model_status === 'bound' ? 'green' : 'default'}>
        {data.model_status === 'bound' ? '已绑定内部模型 · 使用实际数据' :
          data.model_status === 'blocked' ? '内部模型已失效 · 仅本地核查' : '未绑定内部模型 · 仅本地核查'}
      </Tag>}
    </Space>
    <Flex className={styles.controls} align="center" justify="flex-end" gap={8}>
      {data && !asking && <Typography.Text className={styles.date} type="secondary">近 90 天 · 截至 {data.as_of}{!pending && ' · ' + (scope.stage === 'premix' && !data.plan_available ? '入库情况待核对' : data.output_count + ' ' + countLabel)}</Typography.Text>}
      {!asking && !query.isError && <Button icon={<ReloadOutlined />} loading={query.isFetching && !!data} disabled={busy || !data} onClick={() => void query.refetch()}>刷新</Button>}
      {stageSwitch}
    </Flex>
  </Flex>
  const total = data ? { current: data.current_total, history: data.total, library: data.library_total }[tab] : 0
  const all = data?.[tab] ?? []
  const rows = all.filter(item => !kind || item.signal.kind === kind)
  const item = rows.find(row => row.digest === selected) ?? rows[0]
  const changeTab = (next: Tab, digest = '', nextPage = 1) => {
    setAsking(false)
    setKind(undefined)
    setPage(nextPage)
    setSelected(digest)
    setTab(next)
    // 保存核查或复核后要重新读取记录，即使目标页签共用同一份响应。
    if (digest && page === nextPage && (page === 1 || next === tab)) void query.refetch()
  }

  return <div className={styles.board}>
    {products}
    {header}
    <Card styles={{ body: { padding: 0, overflow: 'hidden' } }}>
      <Tabs activeKey={asking ? 'ask' : tab} style={{ paddingInline: 16 }} tabBarStyle={{ marginBottom: 0 }}
        items={(['current','ask','history','library'] as const).map(key => ({
          label: key === 'current' ? <span className={styles.currentTab}>{tabNames[key]}{data ? ' (' + data.current_total + ')' : ''}</span> : tabNames[key], key, disabled: busy,
        }))} onChange={key => key === 'ask' ? setAsking(true) : changeTab(key === 'library' ? 'library' : key === 'history' ? 'history' : 'current')} />
      {!data ? <div className={styles.pending} aria-busy={query.isPending}>
        {query.isError ? <Result status={denied ? '403' : 'error'} title={denied ? '无权访问当前分析' : '智能分析加载失败'}
          extra={<Button onClick={() => void query.refetch()}>重新加载</Button>} /> : <Spin delay={200} />}
      </div> : asking ? <FaInquiry key={scopeKey} data={data} busy={busy} setBusy={setBusy} open={changeTab} /> : <div className={styles.records} key={scopeKey + tab}>
      {tab === 'current' && data.extraction && <ExtractionSummary values={data.extraction} />}
      <div className={styles.split} style={{ borderColor: token.colorBorderSecondary }}>
        <div className={styles.list} style={{ borderColor: token.colorBorderSecondary }}>
          <Flex align="center" justify="space-between" gap={8} wrap style={{ padding: 12, background: token.colorFillQuaternary }}>
            <Typography.Text strong>{tab === 'current' ? '待核查' : tab === 'history' ? '已记录' : '已复核'} · {total}</Typography.Text>
            <Select aria-label="筛选问题类型" allowClear disabled={busy} placeholder={total > 40 ? '本页类型' : '全部类型'} style={{ width: 118 }} size="small"
              value={kind} onChange={v => { setKind(v); setSelected('') }}
              options={Array.from(new Set(all.map(x => x.signal.kind)), value => ({ value, label: value }))} />
          </Flex>
          <div className={styles.scroll} role="group" aria-label="分析事项">
            {rows.map(row => {
              const active = row.digest === item?.digest
              return <button type="button" key={row.digest} disabled={busy} aria-pressed={active} className={styles.issue}
                style={{ color: token.colorText, borderColor: token.colorBorderSecondary, background: active ? token.colorPrimaryBg : token.colorBgContainer,
                  boxShadow: active ? 'inset 3px 0 ' + token.colorPrimary : undefined }}
                onClick={() => setSelected(row.digest)}>
                <Flex justify="space-between" align="center" gap={8} wrap>
                  <Tag color={row.signal.kind === '计划风险' ? 'red' : row.signal.kind === '产量波动' ? 'orange' : 'blue'}>{row.signal.kind}</Tag>
                  <strong>{row.signal.target}</strong>
                </Flex>
                <Typography.Text strong style={{ color: active ? token.colorPrimary : token.colorText }}>{row.signal.title}</Typography.Text>
                <Flex justify="space-between" gap={6} wrap>
                  <Typography.Text type="secondary">{row.signal.day}</Typography.Text>
                  <Typography.Text type="secondary">{status[row.state]}</Typography.Text>
                </Flex>
              </button>
            })}
          </div>
          {total > 40 && <Pagination size="small" simple showSizeChanger={false} pageSize={40} total={total} current={page} disabled={busy}
            onChange={p => changeTab(tab, '', p)} style={{ padding: 10 }} />}
        </div>
        <div key={item?.digest} className={styles.detail}>
          {item ? <FaInsightDetail key={item.revision} data={data} item={item} busy={busy} setBusy={setBusy}
            isCurrent={tab === 'current' || (item.signal.kind === '问数核查' && ['pending','open'].includes(item.state))} onChange={changeTab} refresh={() => query.refetch().then(() => undefined)} />
            : <Empty description={kind ? '本页没有符合条件的记录' : tab === 'library' ? '暂无已复核入库的经验' :
              tab === 'history' ? '暂无已保存的分析或核查记录' : data.extraction && !data.plan_available && data.extraction.inbound == null && data.extraction.pending == null && !data.output_count ?
              '暂无可核对的提炼数据' : !data.plan_available && !data.extraction ? (fermentation ? '暂无可用排产，当前产量未发现待核查项' : unavailable) : '当前没有待核查事项'} />}
        </div>
      </div>
      <Flex wrap gap={8} style={{ borderTop: '1px solid '+token.colorBorderSecondary, padding: '10px 16px' }}>
        <Typography.Text type="secondary">分析来源　{data.source_access.map(k => k === 'production' ? source : sourceLabels[k]).join('、')}</Typography.Text>
        {!data.plan_available && !data.extraction && <Tag color="orange">{unavailable}</Tag>}
      </Flex>
      </div>}
    </Card>
  </div>
}
