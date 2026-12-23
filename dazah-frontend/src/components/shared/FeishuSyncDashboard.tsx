'use client'

import { useViewState, view } from '@/components/shared/PageViewState'
import { useRef, useState } from 'react'
import { updateSource } from '@/actions/feishu-sync'
import { announceSyncChange, Frequency, useSyncChanges } from './SourceSchedule'
import SourceSettings from './SourceSettings'
import Link from 'next/link'
import { QueryClient, QueryClientProvider, useQueries } from '@tanstack/react-query'
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { App, Button, Switch, Card, Drawer, Empty, Flex, Input, Select, Space, Spin, Table, Tabs, Tag, Tooltip, Typography } from 'antd'
import {
  authorizedPages, businessLink, latestRecord, matchingSources, readSources, rowKey, states,
  syncAccess, intervalName, type Change, type Domain, type Observation, type Source,
} from '@/lib/feishu-sync-dashboard'
import { useAuthStore, type AuthUser } from '@/stores/auth'

const clock = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
const stamp = (value?: string | null) => value ? clock.format(new Date(value)) : '—'
const resultNames = { success: '成功', failed: '失败', archived: '已归档', unchanged: '无变化' }

function SyncDetails({ source, close }: { source: Source; close: () => void }) {
  return (
    <Drawer open onClose={close} title={`${source.name} · ${source.category}`} size={820}>
      {source.next_due && <Typography.Paragraph>下次定时同步　{stamp(source.next_due)}</Typography.Paragraph>}
      {!!source.history?.length && <>
        <Typography.Title level={5}>执行与设置记录</Typography.Title>
        <Table<Observation> dataSource={source.history} rowKey={record => record.label + record.at}
          size="small" pagination={{ pageSize: 8, hideOnSinglePage: true }} scroll={{ x: 680 }}
          columns={[
            { title: '时间', width: 152, render: (_, r) => stamp(r.at) },
            { title: '操作', dataIndex: 'label', width: 94 },
            { title: '结果', render: (_, r) => <Typography.Text type={r.issue ? 'danger' : undefined}>
              {r.issue ?? r.detail ?? (r.rows == null ? '成功' : `成功 · ${r.rows} 行`)}
            </Typography.Text> },
            { title: '耗时', width: 84, render: (_, r) => r.duration_ms ? (r.duration_ms / 1000).toFixed(1) + ' 秒' : '—' },
            { title: '操作人', dataIndex: 'actor', width: 100 },
          ]} />
      </>}
      {!!source.records?.length && <>
      <Typography.Title level={5}>
        {source.page === 'equipment:inspection' ? '各表最近一次同步' :
          source.page === 'equipment:maintenance' ? '最近一次同步' : '最近记录'}
      </Typography.Title>
      <Table<Observation> dataSource={source.records} rowKey={record => record.label + record.at}
        size="small" pagination={{ pageSize: 10, hideOnSinglePage: true }} scroll={{ x: 480 }}
        columns={[
          { title: '时间', width: 152, render: (_, record) => stamp(record.at) },
          { title: '来源', dataIndex: 'label', width: 100 },
          { title: '结果', render: (_, record) => <Typography.Text type={record.issue ? 'danger' : undefined}>
            {record.issue ?? resultNames[record.result]}
          </Typography.Text> },
          { title: '行数', width: 80, align: 'right', render: (_, record) => record.rows?.toLocaleString() ?? '—' },
        ]} />
      </>}
    </Drawer>
  )
}

function ScopedDashboard({ domain, user, extra }: { domain: Domain; user: AuthUser; extra?: React.ReactNode }) {
  const [client] = useState(() => new QueryClient())
  return <QueryClientProvider client={client}><Dashboard domain={domain} user={user} extra={extra} /></QueryClientProvider>
}

function Dashboard({ domain, user, extra }: { domain: Domain; user: AuthUser; extra?: React.ReactNode }) {
  const equipment = domain === 'equipment'
  const pages = authorizedPages(domain, user)
  const queries = useQueries({ queries: pages.map(([page]) => ({
    queryKey: ['feishu-overview', domain, page, user.id, user.grant_version],
    queryFn: ({ signal }: { signal: AbortSignal }) => readSources(page, signal),
    retry: false, refetchOnWindowFocus: true, refetchInterval: 60000,
  })) })
  const { modal, message } = App.useApp()
  const [checked, setChecked] = useState<React.Key[]>([])
  const [busy, setBusy] = useState<string[]>([])
  const pending = useRef(new Set<string>())
  const [page, setPage] = useViewState<number>('page', 1, view.page)
  const [text, setText] = useViewState<string>('search', '', view.text)
  const [category, setCategory] = useViewState<string | undefined>('business', undefined, view.text)
  const [filter, setFilter] = useViewState<string>('sync', 'all', view.choice(['all', ...Object.keys(states)]))
  const [detail, setDetail] = useState<string>()
  const loading = queries.some(query => query.isFetching)
  const errors = pages.filter((_, i) => queries[i].isError).map(([, name]) => name)
  const rows = queries.flatMap(query => query.isError ? [] : query.data ?? [])
  const selected = rows.find(row => rowKey(row) === detail)
  const matched = matchingSources(rows, category, text)
  const counts = (key: string) => matched.filter(row => row.state === key).length
  const tabs = [{ key: 'all', label: `全部 (${matched.length})` },
    ...Object.entries(states).filter(([key]) => counts(key) || filter === key)
      .map(([key, [label]]) => ({ key, label: `${label} (${counts(key)})` })),
  ]
  const filtered = filter === 'all' ? matched : matched.filter(row => row.state === filter)
  const reset = () => { setPage(1); setFilter('all'); setText(''); setCategory(undefined); setChecked([]) }
  const refresh = (page: string) => queries[pages.findIndex(([key]) => key === page)]?.refetch()
  useSyncChanges(page => { void refresh(page) })
  const canSelect = (row: Source) => syncAccess(user, row).edit || syncAccess(user, row).run
  const selection = filtered.filter(row => checked.includes(rowKey(row)) && canSelect(row))
  const working = (row: Source) => busy.includes(rowKey(row))
  const change = async (targets: Source[], action: Change | 'run') => {
    if (targets.some(row => pending.current.has(rowKey(row)))) return
    targets.forEach(row => pending.current.add(rowKey(row)))
    setBusy([...pending.current])
    const failures: string[] = []
    let success = action === 'run' ? '同步完成' : '同步设置已保存'
    try {
      for (const row of targets) {
        try {
          const result = await updateSource(row.page, row.code, action)
          if (!result.ok) failures.push(`${row.name} · ${row.category}　${result.message}`)
          else if (targets.length === 1) success = result.message
        } catch {
          failures.push(`${row.name} · ${row.category}　结果未确认，请刷新核对`)
        }
      }
      const affected = [...new Set(targets.map(row => row.page))]
      affected.forEach(announceSyncChange)
      await Promise.all(affected.map(refresh))
      if (failures.length) modal.error({
        title: `成功 ${targets.length - failures.length} 项，失败 ${failures.length} 项`,
        content: failures.map(text => <div key={text}>{text}</div>),
      })
      else message.success(success)
      setChecked([])
    } finally {
      targets.forEach(row => pending.current.delete(rowKey(row)))
      setBusy([...pending.current])
    }
  }
  const confirm = (targets: Source[], action: Change | 'run', title: string) => modal.confirm({
    title: `${title}（${targets.length} 项）`,
    content: <div style={{ maxHeight: '42vh', overflowY: 'auto' }}>
      {targets.length < selection.length && title.startsWith('批量') &&
        <Typography.Paragraph>跳过 {selection.length - targets.length} 项不支持该操作或无操作权限的数据源。</Typography.Paragraph>}
      {targets.map(row => <div key={rowKey(row)}>{row.name} · {row.category}</div>)}
    </div>,
    okText: '确认', cancelText: '取消', onOk: () => change(targets, action),
  })
  const editable = selection.filter(row => syncAccess(user, row).edit)
  const timed = editable.filter(row => !row.event_only)
  const runnable = selection.filter(row => syncAccess(user, row).run)
  return (
    <Card title="飞书同步管理" extra={<Space>{extra}
      <Button icon={<ReloadOutlined />} loading={loading}
        onClick={() => queries.forEach(query => { void query.refetch() })}>刷新状态</Button>
    </Space>}>
      <Flex gap="small" align="center" wrap>
        <Select aria-label="业务类型" placeholder="全部业务" allowClear style={{ width: 150 }}
          value={category} options={Array.from(new Set(rows.map(row => row.category)), value => ({ value, label: value }))}
          onChange={value => { setPage(1); setCategory(value); setChecked([]) }} />
        <Input allowClear prefix={<SearchOutlined />} style={{ width: 230, maxWidth: '100%' }}
          value={text} placeholder={equipment ? '车间名称或编号' : '产品名称、代号或业务'}
          onChange={event => { setPage(1); setText(event.target.value); setChecked([]) }} />
        <Button onClick={reset}>重置</Button>
        {filtered.some(canSelect) && <Button type="link" disabled={!!busy.length}
          onClick={() => setChecked(filtered.filter(canSelect).map(rowKey))}>全选筛选结果</Button>}
        {!!selection.length && <Space wrap>
          <Typography.Text>已选 {selection.length} 项</Typography.Text>
          <Button disabled={!!busy.length || !editable.length} onClick={() => confirm(editable, { enabled: true }, '批量开启自动同步')}>批量开启</Button>
          <Button disabled={!!busy.length || !editable.length} onClick={() => confirm(editable, { enabled: false }, '批量关闭自动同步')}>批量关闭</Button>
          <Frequency disabled={!!busy.length || !timed.length}
            onChange={value => confirm(timed, value, value.minutes ? '批量设为每 ' + intervalName(value.minutes) : '批量设为每天 ' + value.daily_at)} />
          <Button disabled={!!busy.length || !runnable.length} onClick={() => confirm(runnable, 'run', '批量立即同步')}>批量同步</Button>
          <Button type="link" onClick={() => setChecked([])}>取消选择</Button>
        </Space>}
      </Flex>
      <Tabs activeKey={filter} onChange={key => { setPage(1); setFilter(key); setChecked([]) }} items={tabs} />
      {errors.length > 0 && <Typography.Paragraph type="danger" role="status">
        {errors.join('、')}的状态加载失败，请刷新重试。
      </Typography.Paragraph>}
      <Table<Source> rowKey={rowKey} loading={loading && !rows.length} size="middle" scroll={{ x: 1240 }}
        rowSelection={filtered.some(canSelect) ? {
          selectedRowKeys: checked, onChange: setChecked, columnWidth: 42,
          getCheckboxProps: row => ({ disabled: !canSelect(row) || working(row) }),
        } : undefined}
        dataSource={filtered} pagination={{ current: page, onChange: setPage, pageSize: 12, hideOnSinglePage: true, showSizeChanger: false }}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={
          !pages.length ? '暂无可查询的业务权限' : errors.length && !rows.length ? '暂时无法读取同步状态' :
            rows.length ? '没有符合条件的数据源' : '当前授权范围内暂无数据源'
        } /> }}
        columns={[
          { title: equipment ? '车间' : '数据来源', width: equipment ? 132 : 164, render: (_, row) =>
            <Typography.Text strong>{row.name}</Typography.Text> },
          { title: '业务', dataIndex: 'category', width: equipment ? 72 : 102 },
          { title: '状态', width: 100, render: (_, row) =>
            <Tag color={states[row.state][1]}>{states[row.state][0]}</Tag> },
          { title: '自动同步', width: 94, render: (_, row) => <Switch
            aria-label={row.name + row.category + '自动同步'} checked={row.automatic}
            disabled={!syncAccess(user, row).edit || working(row)}
            onChange={enabled => void change([row], { enabled })} /> },
          { title: '同步频率', width: 146, render: (_, row) =>
            row.state === 'missing' || row.state === 'disabled' ? '—' :
              <Frequency row={row} disabled={!syncAccess(user, row).edit || working(row)}
                onChange={value => void change([row], value)} /> },
          { title: '最近记录时间', width: 160, render: (_, row) => stamp(latestRecord(row)?.at) },
          { title: '最近结果', render: (_, row) => {
            if (row.issue) return (
              <Tooltip title={row.issue}>
                <Typography.Text type={row.state === 'failed' ? 'danger' : 'warning'}>
                  {row.issue.replace(/^检修记录 · /, '').split('，')[0]}
                </Typography.Text>
              </Tooltip>
            )
            const record = latestRecord(row)
            if (!record) return <Typography.Text type="secondary">{row.state === 'configured' ? '暂无同步记录' : '—'}</Typography.Text>
            if (row.page === 'equipment:inspection') return '3 张表同步成功'
            if (row.page === 'production:plan:scheduling' && record.detail) return record.detail
            return [record.label, resultNames[record.result], record.rows == null ? null : `${record.rows.toLocaleString()} 行`].filter(Boolean).join(' · ')
          } },
          { title: '操作', width: 298, fixed: 'end', render: (_, row) =>
            <Space size={8}>
              {syncAccess(user, row).run && <Button size="small" type="link" loading={working(row)}
                onClick={() => confirm([row], 'run', '立即同步')}>立即同步</Button>}
              <Button type="link" style={{ padding: 0 }} disabled={!row.records?.length && !row.history?.length}
                onClick={() => setDetail(rowKey(row))}>查看记录</Button>
              {syncAccess(user, row).settings && !working(row) && <SourceSettings row={row} refresh={() => void refresh(row.page)} />}
              <Link href={businessLink(row)} prefetch={false}>前往业务页</Link>
            </Space> },
        ]} />
      {selected && <SyncDetails source={selected} close={() => setDetail(undefined)} />}
    </Card>
  )
}

export default function FeishuSyncDashboard({ domain, extra }: { domain: Domain; extra?: React.ReactNode }) {
  const user = useAuthStore(state => state.user)
  if (!user) return <Spin />
  return <ScopedDashboard key={JSON.stringify([domain, user.id, user.role, user.grant_version, user.page_permissions])}
    domain={domain} user={user} extra={extra} />
}
