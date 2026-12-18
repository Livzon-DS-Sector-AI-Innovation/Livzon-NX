'use client'

import { useEffect, useState } from 'react'
import { Button, Empty, Input, Select, Space, Spin, Table, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import { getMvWorkbookSnapshot } from '@/actions/production'
import PlatformNotice from '@/components/shared/PlatformNotice'
import type { Fa450Snapshot } from '@/lib/fa450-source'
import { compareMvVersions, type MvChange } from '@/lib/mv-version-diff'

const time = (v: string) => dayjs(v).format('YYYY-MM-DD HH:mm:ss')
const colors = { updated: 'success', failed: 'error', unchanged: 'default' }
const results = { updated: '生成新版本', failed: '同步失败', unchanged: '无变化' }

export function MvSyncLog({ snapshot, refresh, loading }: {
  snapshot: Fa450Snapshot | null
  refresh: () => void
  loading: boolean
}) {
  const runs = snapshot?.sync_runs || []
  return <>
    <div className="flex items-center justify-between gap-2 mb-3">
      <Typography.Text type="secondary">当前原表最近 30 次同步</Typography.Text>
      <Button size="small" onClick={refresh} loading={loading}>刷新记录</Button>
    </div>
    <Table size="small" rowKey="started_at" dataSource={runs} loading={loading}
      locale={{ emptyText: '暂无运行记录，下一次同步后显示' }}
      pagination={{ pageSize: 6, hideOnSinglePage: true, showSizeChanger: false }}
      scroll={{ x: 550 }}
      columns={[
        { title: '完成时间', width: 165, render: (_, run) => time(run.completed_at) },
        { title: '触发', width: 68, render: (_, run) => run.trigger === 'manual' ? '手动' : '定时' },
        { title: '结果', render: (_, run) => <>
          <Tag color={colors[run.outcome]}>{results[run.outcome]}</Tag>
          {run.error && <div className="mt-1 break-all">{run.error}</div>}
        </> },
        { title: '记录数', width: 74, align: 'right', render: (_, run) => run.outcome === 'failed' ? '—' : run.row_count },
      ]} />
  </>
}

export function MvVersionDiff({ snapshot, read = getMvWorkbookSnapshot }: {
  snapshot: Fa450Snapshot
  read?: typeof getMvWorkbookSnapshot
}) {
  const versions = snapshot.versions || []
  const targetIndex = versions.findIndex(v => v.version === snapshot.version)
  const earlier = targetIndex < 0 ? [] : versions.slice(targetIndex + 1)
  const [choice, setChoice] = useState<string>()
  const base = earlier.find(v => v.version === choice) || earlier[0]
  const [diff, setDiff] = useState<ReturnType<typeof compareMvVersions>>()
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<MvChange['type']>()
  const [retry, setRetry] = useState(0)
  const baseline = base?.version
  useEffect(() => {
    if (!baseline) return
    let active = true
    read(baseline).then(result => {
      if (!active) return
      if (result.code === 200 && result.data?.version === baseline) setDiff(compareMvVersions(result.data, snapshot))
      else setError(result.message || '所选版本不可用，请刷新记录')
    }).catch(() => { if (active) setError('读取版本失败，请检查连接后重试') })
    return () => { active = false }
  }, [baseline, read, retry, snapshot])
  if (!base) return <Empty description="当前版本没有更早的记录，请选择较新的同步版本" />
  const changes = diff?.changes || []
  const needle = query.toLowerCase().trim()
  const matched = changes.filter(row => [row.batch, row.sheet, row.field].some(x => x.toLowerCase().includes(needle)))
  const visible = matched.filter(row => !filter || row.type === filter)
  const types = ['新增', '修改', '清空'] as const
  return <Space orientation="vertical" size={12} style={{ width: '100%' }}>
    <Space wrap>
      <Typography.Text type="secondary">基准版本</Typography.Text>
      <Select aria-label="基准版本" style={{ width: 196 }} value={baseline}
        onChange={id => { setChoice(id); setError(''); setDiff(undefined); setFilter(undefined) }} options={earlier.map(v => ({ value: v.version, label: time(v.synced_at) }))} />
      <Typography.Text>→ {time(versions[targetIndex].synced_at)}</Typography.Text>
    </Space>
    {error ? <PlatformNotice type="error" title={error} showRulesLink={false}
      action={<Button size="small" onClick={() => { setError(''); setRetry(n => n + 1) }}>重试</Button>} /> : !diff ? <Spin /> : <>
      {diff.headers.length > 0 && <PlatformNotice type="warning" title={'工作表或表头有变化 · ' + diff.headers.join('、')} showRulesLink={false} />}
      {diff.ambiguous > 0 && <PlatformNotice type="warning" title="同表同批有多行且无法唯一匹配，差异按清空和新增列出，请核对行号。" showRulesLink={false} />}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Space wrap size={4}>
          <Button size="small" type={!filter ? 'primary' : 'default'} onClick={() => setFilter(undefined)}>全部 {matched.length}</Button>
          {types.map(type => <Button key={type} size="small" type={filter === type ? 'primary' : 'default'}
            onClick={() => setFilter(type)}>{type} {matched.filter(row => row.type === type).length}</Button>)}
        </Space>
        <Input allowClear style={{ width: 210 }} value={query} onChange={e => { setQuery(e.target.value); setFilter(undefined) }} placeholder="搜索批号、工作表、字段" />
      </div>
      <Table<MvChange> rowKey={r => JSON.stringify([r.batch, r.sheet, r.column, r.oldRow, r.newRow])}
        size="small" dataSource={visible} pagination={{ pageSize: 6, hideOnSinglePage: true, showSizeChanger: false, showTotal: n => '共 ' + n + ' 项' }}
        scroll={{ x: 675 }} locale={{ emptyText: changes.length ? '没有符合筛选条件的差异' : '两个版本的显示值相同' }}
        columns={[
          { title: '类型', width: 65, render: (_, r) => <Tag color={r.type === '新增' ? 'success' : r.type === '修改' ? 'processing' : 'warning'}>{r.type}</Tag> },
          { title: '批号 / 工作表', width: 148, render: (_, r) => <><div>{r.batch}</div><Typography.Text type="secondary">{r.sheet} · {r.column}{r.newRow ?? r.oldRow}{!r.newRow && '（原行）'}</Typography.Text></> },
          { title: '字段', dataIndex: 'field', width: 180 },
          { title: '原值', render: (_, r) => <div className="break-all">{r.before || '—'}</div> },
          { title: '新值', render: (_, r) => <div className="break-all">{r.after || '—'}</div> },
        ]} />
      <Typography.Text type="secondary">按工作表和批号比较单元格显示值。空白和“—”均视为未填，0 计入有效值。</Typography.Text>
    </>}
  </Space>
}
