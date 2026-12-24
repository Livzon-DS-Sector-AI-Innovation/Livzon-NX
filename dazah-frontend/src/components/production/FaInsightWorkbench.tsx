'use client'

import { useState } from 'react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { BulbOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Empty, Flex, Pagination, Result, Select, Space, Spin, Tabs, Tag, Typography, theme } from 'antd'
import { useAuthStore } from '@/stores/auth'
import { canViewFaInsights, INSIGHTS_PAGE_KEY } from '@/lib/production-workbench'
import type { components } from '@/types/generated/schema'
import { useProductionPermissions } from './useProductionPermissions'
import FaInquiry from './FaInquiry'
import FaInsightDetail from './FaInsightDetail'
import styles from './FaInsights.module.css'

type Workbench = components['schemas']['Workbench']
type Tab = 'current' | 'history' | 'library'

const path = '/api/v1/production/insights/103/FA'
const tabNames = { current: '主动分析', ask: 'AI 问数', history: '分析记录', library: '生产经验库' }
const status = { open: '待核查', pending: '待补查', review: '待复核', closed: '已核查', accepted: '已入库' }
const sourceLabels = { production: '排产和产量', equipment: '设备记录', anomaly: '异常登记' }

async function load(tab: Tab, page: number, signal: AbortSignal): Promise<Workbench> {
  const key = { current: 'current_page', history: 'page', library: 'library_page' }[tab]
  const res = await fetch(path + '?' + key + '=' + page, {
    headers: { 'X-Dazah-Page-Key': INSIGHTS_PAGE_KEY }, cache: 'no-store', signal,
  })
  if (!res.ok) throw new Error(String(res.status))
  const { data }: { data: Workbench } = await res.json()
  if (data?.product !== 'FA' || data.workshop !== '103' || data.stage !== 'fermentation') {
    throw new Error('403')
  }
  return data
}

export default function FaInsightWorkbench() {
  const { authorizationKey } = useProductionPermissions(INSIGHTS_PAGE_KEY)
  const allowed = useAuthStore(state => canViewFaInsights(state.user))
  return allowed ? <ScopedBoard key={authorizationKey} />
    : <Result status="403" title="无权访问智能分析" subTitle="需要智能分析、103 车间苯丙氨酸和概览发酵数据的查询权限。" />
}

function ScopedBoard() {
  // 权限版本或账号变化时，整棵子树连同请求缓存一起替换。
  const [client] = useState(() => new QueryClient())
  return <QueryClientProvider client={client}><Board /></QueryClientProvider>
}

function Board() {
  const { token } = theme.useToken()
  const [asking, setAsking] = useState(false)
  const [tab, setTab] = useState<Tab>('current')
  const [page, setPage] = useState(1)
  const [kind, setKind] = useState<string>()
  const [selected, setSelected] = useState('')
  const [busy, setBusy] = useState(false)
  const query = useQuery({
    queryKey: ['production', '103', 'FA', 'insights', tab, page],
    queryFn: ({ signal }) => load(tab, page, signal), retry: false, gcTime: 0,
    refetchOnWindowFocus: !busy, refetchInterval: busy ? false : 120000,
  })
  const { data } = query
  if (query.isError) {
    const denied = ['401','403'].includes(query.error.message)
    return <Result status={denied ? '403' : 'error'} title={denied ? '无权访问当前分析' : '智能分析加载失败'}
      extra={<Button onClick={() => void query.refetch()}>重新加载</Button>} />
  }
  if (!data) return <Spin size="large" />
  const total = { current: data.current_total, history: data.total, library: data.library_total }[tab]
  const all = data[tab]
  const rows = all.filter(item => !kind || item.signal.kind === kind)
  const item = rows.find(row => row.digest === selected) ?? rows[0]
  const changeTab = (next: Tab, digest = '', nextPage = 1) => {
    setAsking(false)
    setKind(undefined)
    setPage(nextPage)
    setSelected(digest)
    setTab(next)
    if (next === tab && page === nextPage) void query.refetch()
  }

  return <div className={styles.board}>
    <Flex justify="space-between" align="center" wrap gap={12}>
      <Space wrap>
        <Typography.Title level={4} style={{ margin: 0 }}><BulbOutlined style={{ color: token.colorPrimary }} /> L-苯丙氨酸</Typography.Title>
        <Tag color="purple">103 车间 · 发酵</Tag>
        <Tag color={data.model_status === 'bound' ? 'green' : 'default'}>
          {data.model_status === 'bound' ? '已绑定内部模型 · 使用实际数据' :
            data.model_status === 'blocked' ? '内部模型已失效 · 仅本地核查' : '未绑定内部模型 · 仅本地核查'}
        </Tag>
      </Space>
      <Space wrap>
        {!asking && <Typography.Text type="secondary">近 90 天 · 截至 {data.as_of} · {data.output_count} 笔产量</Typography.Text>}
        {!asking && <Button icon={<ReloadOutlined />} loading={query.isFetching} disabled={busy} onClick={() => void query.refetch()}>刷新</Button>}
      </Space>
    </Flex>
    <Card styles={{ body: { padding: 0, overflow: 'hidden' } }}>
      <Tabs activeKey={asking ? 'ask' : tab} style={{ paddingInline: 16 }} tabBarStyle={{ marginBottom: 0 }}
        items={(['current','ask','history','library'] as const).map(key => ({
          label: key === 'current' ? tabNames[key] + ' (' + data.current_total + ')' : tabNames[key], key, disabled: busy,
        }))} onChange={key => key === 'ask' ? setAsking(true) : changeTab(key === 'library' ? 'library' : key === 'history' ? 'history' : 'current')} />
      {asking ? <FaInquiry data={data} busy={busy} setBusy={setBusy} open={changeTab} /> : <>
      <div className={styles.split} style={{ borderColor: token.colorBorderSecondary }}>
        <div className={styles.list} style={{ borderColor: token.colorBorderSecondary }}>
          <Flex align="center" justify="space-between" gap={8} wrap style={{ padding: 12, background: token.colorFillQuaternary }}>
            <Typography.Text strong>{tab === 'current' ? '待核查' : tab === 'history' ? '已记录' : '已复核'} · {total}</Typography.Text>
            <Select aria-label="筛选问题类型" allowClear disabled={busy} placeholder={total > 40 ? '本页类型' : '全部类型'} style={{ width: 118 }} size="small"
              value={kind} onChange={v => { setKind(v); setSelected('') }}
              options={Array.from(new Set(all.map(x => x.signal.kind)), value => ({ value, label: value }))} />
          </Flex>
          <div className={styles.scroll}>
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
        <div className={styles.detail}>
          {item ? <FaInsightDetail key={tab + item.digest + item.revision} data={data} item={item} busy={busy} setBusy={setBusy}
            isCurrent={tab === 'current' || (item.signal.kind === '问数核查' && ['pending','open'].includes(item.state))} onChange={changeTab} refresh={() => query.refetch().then(() => undefined)} />
            : <Empty description={kind ? '本页没有符合条件的记录' : tab === 'library' ? '暂无已复核入库的经验' :
              tab === 'history' ? '暂无已保存的分析或核查记录' : !data.plan_available ? '暂无可用排产，当前产量未发现待核查项' : '当前没有待核查事项'} />}
        </div>
      </div>
      <Flex wrap gap={8} style={{ borderTop: '1px solid '+token.colorBorderSecondary, padding: '10px 16px' }}>
        <Typography.Text type="secondary">分析来源　{data.source_access.map(k => sourceLabels[k]).join('、')}</Typography.Text>
        {!data.plan_available && <Tag color="orange">暂无可用排产，计划相关分析未执行</Tag>}
      </Flex>
      </>}
    </Card>
  </div>
}
