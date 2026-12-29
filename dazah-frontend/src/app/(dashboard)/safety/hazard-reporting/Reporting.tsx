'use client'

import { useState, type CSSProperties } from 'react'
import { App, Button, Descriptions, Drawer, Empty, Image, Input, Result, Select, Space, Spin, Table, Tabs, Tag, Timeline, Typography, theme, type TableColumnsType } from 'antd'
import { ApartmentOutlined, FileTextOutlined, ReloadOutlined, TableOutlined, UnorderedListOutlined } from '@ant-design/icons'
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { useListUrlState } from '@/lib/useListUrlState'
import { apiV1 } from '@/lib/api-path'
import { getUserErrorMessage, UserFacingError } from '@/lib/user-error'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { base, ledgerSheet, pageKey, sheets, type Ledger, type Detail, type Designer, type Row } from './reportingConfig'
import { ledgerColumns } from './LedgerColumns'
import { retryRecord } from './actions'
import WorkflowEditor from './WorkflowEditor'
import css from './reporting.module.css'

const phases = ['待配置核查','待核查','待分配','待派单','待整改','待复核','待核奖','待通知','未通过','已闭环']
const options = (values: string[]) => values.map(value => ({ value, label: value }))
const time = (text: string) => new Date(text).toLocaleString('zh-CN', { hour12: false })

async function read<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(apiV1(base + path), {
    signal, cache: 'no-store', headers: { 'X-Dazah-Page-Key': pageKey },
  })
  if (!response.ok) throw new UserFacingError(getUserErrorMessage(undefined, '读取失败', response.status))
  const payload: { data: T } = await response.json()
  return payload.data
}

function Failure({ error, retry }: { error: Error, retry: () => void }) {
  return <Result status="warning" title={getUserErrorMessage(error, '读取失败')} extra={<Button onClick={retry}>重新加载</Button>} />
}

type Selection = Pick<Row, 'id' | 'receipt_index'>

function revealReceipt(node: HTMLElement | null) {
  node?.scrollIntoView?.({ block: 'nearest' })
}

function RecordDrawer({ id, receipt_index, close, manager }: Selection & { close: () => void, manager: boolean }) {
  const client = useQueryClient()
  const { message, modal } = App.useApp()
  const [pending, setPending] = useState(false)
  const query = useQuery({ queryKey: [base, 'detail', id], retry: false,
    queryFn: ({ signal }) => read<Detail>('/records/' + id, signal) })
  const r = query.data
  const restore = r?.phase === '待配置核查' || r?.phase === '待分配'
  const action = restore ? '恢复分配' : '重试失败通知'
  function retry() {
    modal.confirm({
      title: action, okText: '确认' + action, cancelText: '取消',
      content: '上报单 ' + id.slice(0,8) + (restore ? ' 将按最新车间分工重新分配并发送办理卡片。' : ' 将重新向原接收人发送失败的通知。'),
      async onOk() {
        setPending(true)
        try {
          unwrapServerActionResult(await retryRecord(id))
          await client.invalidateQueries({ queryKey: [base] })
          message.success('已加入通知队列')
        } catch (error) {
          message.error(getActionErrorMessage(error, action))
        } finally { setPending(false) }
      },
    })
  }
  return <Drawer open title={'上报详情 · ' + id.slice(0,8)} size="large" onClose={close}
    extra={<Space><Button icon={<ReloadOutlined />} aria-label="刷新详情" onClick={() => query.refetch()} />
      {manager && r && (restore || r.failed > 0) && <Button type="primary" loading={pending} onClick={retry}>{action}</Button>}</Space>}>
    {query.isPending ? <Spin /> : query.isError ? <Failure error={query.error} retry={query.refetch} /> : r && <>
      <Descriptions size="small" column={{ xs: 1, sm: 2 }} bordered items={[
        { label: '办理状态', children: <><Tag color="blue">{r.phase}</Tag>{r.mode}{r.round_no > 0 && ' · 第 ' + r.round_no + ' 轮'}</> },
        { label: '隐患等级', children: r.level + '隐患' },
        { label: '发生地点', children: r.workshop + ' · ' + r.place, span: 'filled' },
        { label: '隐患描述', children: r.description, span: 'filled' },
        { label: '上报人', children: r.reporter },
        { label: '上报时间', children: time(r.reported_at) },
        { label: '上报人所在车间', children: r.reporter_department || '—' },
        { label: '上报人所在岗位', children: r.reporter_position || '—' },
        { label: '初次核查分支', children: r.initial.join('、') || '—' },
        { label: '原核查人', children: r.checker || '—' },
        { label: '整改人员', children: r.workers.join('、') || '—' },
        { label: '预计整改日期', children: r.due || '—' },
        { label: '当前办理人', children: r.pending.join('、') || '—' },
        { label: '核定金额', children: r.amount === null ? '—' : r.amount + ' 元' },
        { label: '整改单', children: r.order || '—', span: 'filled' },
        { label: '奖励单', children: r.award || '—', span: 'filled' },
      ]} />
      <Tabs items={[
        { key: 'history', label: '处理记录', children: <Image.PreviewGroup><Timeline items={r.activity.map((a, i) => ({
          title: <strong ref={i === receipt_index ? revealReceipt : undefined}>
            {i === receipt_index && <Tag color="blue">当前回执</Tag>}{a.round_no ? '第 ' + a.round_no + ' 轮 · ' : ''}{a.action}
          </strong>,
          content: <div className={css.history}>
            <Typography.Text type="secondary">{time(a.at)} · {a.actor}</Typography.Text>
            {a.remark && <div>{a.remark}</div>}
            {a.measures && <><div>整改措施　{a.measures}</div><div>期间控制　{a.control}</div></>}
            <Space wrap>{a.photos?.map(photo => <Image key={photo} width={108} height={80} style={{ objectFit: 'cover' }}
              alt={a.action} src={apiV1(base + '/records/' + id + '/photos/' + photo)} />)}</Space>
            {a.task_id && <Typography.Text type="secondary">任务码　{a.task_id}</Typography.Text>}
            {a.receipt_id && <Typography.Text type="secondary">回执号　{a.receipt_id}</Typography.Text>}
            {a.receipt && !a.task_id && !a.receipt_id && <Typography.Text type="secondary">回执 / 任务码　{a.receipt}</Typography.Text>}
          </div>,
        }))} /></Image.PreviewGroup> },
        { key: 'messages', label: '飞书通知（' + r.deliveries.length + '）', children: <Table size="small" pagination={false}
          dataSource={r.deliveries.map((d, key) => ({ ...d, key }))} columns={[
            { title: '节点', dataIndex: 'title' }, { title: '接收人', dataIndex: 'recipient' },
            { title: '发送状态', dataIndex: 'status', render: (status, d) => <div>{status}{d.error && <div><Typography.Text type="danger">{d.error}</Typography.Text></div>}</div> },
            { title: '发送时间', dataIndex: 'sent_at', render: v => v ? time(v) : '—' },
          ]} /> },
      ]} />
    </>}
  </Drawer>
}

export default function Reporting() {
  const [client] = useState(() => new QueryClient())
  return <QueryClientProvider client={client}><ReportingContent /></QueryClientProvider>
}

function ReportingContent() {
  const { token: t } = theme.useToken()
  const { modal } = App.useApp()
  const { params, page, pageSize, setListQuery } = useListUrlState()
  const [dirty, setDirty] = useState(false)
  const [detail, setDetail] = useState<Selection | null>(null)
  const sheet = ledgerSheet(params.get('sheet'))
  const mode = params.get('mode') || ''
  const phase = params.get('phase') || ''
  const keyword = params.get('keyword') || ''
  const size = Math.min(pageSize, 100)
  const search = new URLSearchParams({ sheet: sheet.key, keyword, phase, mode, page: String(page), size: String(size) }).toString()
  const ledger = useQuery({ queryKey: [base, 'list', search], retry: false,
    queryFn: ({ signal }) => read<Ledger>('?' + search, signal) })
  const canManage = !!ledger.data?.can_manage
  const active = canManage && params.get('view') === 'flow' ? 'flow' : 'list'
  const config = useQuery<Designer>({ queryKey: [base, 'config'], enabled: active === 'flow' && !dirty, retry: false,
    refetchInterval: q => q.state.data?.flow.apps?.length && !q.state.data.bot_connected ? 15000 : false,
    refetchOnWindowFocus: !dirty, queryFn: ({ signal }) => read<Designer>('/config', signal) })
  function change(view: string) {
    const go = () => { setDirty(false); setListQuery({ view: view === 'flow' ? view : null }) }
    if (dirty) modal.confirm({ title: '放弃未保存的流程修改？', okText: '放弃修改', cancelText: '继续编辑', onOk: go })
    else go()
  }
  const columns: TableColumnsType<Row> = [
    { title: '序号', width: 62, fixed: 'start', align: 'center', render: (_, row, index) => <div className={css.index}>
      {(page - 1) * size + index + 1}
      {row.mode === '测试' && <span>测试</span>}
    </div> },
    ...ledgerColumns(sheet.key),
    { title: '当前办理人', width: 155, ellipsis: true, render: (_, row) => row.pending?.join('、') || '—' },
    { title: '详情', width: 108, fixed: 'end', align: 'center', render: (_, row) => <div className={css.inspect}>
      <Button size="small" type="link" aria-label={'查看详情 · ' + row.id.slice(0, 8) + (row.receipt_row?.round_no ? ' · 第 ' + row.receipt_row.round_no + ' 轮' : '')}
        onClick={() => setDetail({ id: row.id, receipt_index: row.receipt_index })}>
        {row.receipt_row ? (row.receipt_row.round_no ? '第 ' + row.receipt_row.round_no + ' 轮' : '查看回执') : row.phase}
      </Button>
      {sheet.key === 'dispatch' && row.receipt_row?.action === '回执不采纳' && <Typography.Text type="danger">未采纳</Typography.Text>}
      {!!row.failed && <Typography.Text type="danger">{row.failed} 条发送失败</Typography.Text>}
    </div> },
  ]
  const empty = keyword || phase || mode ? '没有符合筛选条件的记录'
    : sheet.key === 'reports' ? '暂无隐患上报记录' : '暂无' + sheet.label
  return <section className={css.page} style={{
    '--bg': t.colorBgContainer, '--soft': t.colorFillQuaternary, '--line': t.colorBorderSecondary,
    '--text': t.colorText, '--muted': t.colorTextSecondary, '--accent': t.colorPrimary,
    '--tint': t.colorPrimaryBg, '--green': t.colorSuccess, '--amber': t.colorWarning,
    '--purple': t.purple, '--red': t.colorError,
  } as CSSProperties}>
    <div className={css.pageHeading}>
    <Typography.Title level={4} style={{ margin: 0 }}>隐患台账上报</Typography.Title>
    {canManage && <Tabs size="small" activeKey={active} onChange={change} items={[
      { key: 'list', label: '台账', icon: <UnorderedListOutlined /> },
      { key: 'flow', label: '流程配置', icon: <ApartmentOutlined /> },
    ]} />}
    </div>
    {active === 'flow' ? config.isPending ? <Spin /> : config.isError ?
      <Failure error={config.error} retry={config.refetch} /> : <WorkflowEditor key={config.data.flow.version} model={config.data} onDirty={setDirty} /> :
      <div className={css.ledger}>
        <nav className={css.sheets} aria-label="隐患台账数据表">
          {sheets.map(({ key, label }, i) => <button key={key} type="button" aria-pressed={sheet.key === key}
            onClick={() => { if (sheet.key !== key) setListQuery({ sheet: key, phase: null }, true) }}>
            {i < 3 ? <TableOutlined /> : <FileTextOutlined />}{label}
          </button>)}
        </nav>
        <Space wrap>
          <Input.Search key={keyword} allowClear defaultValue={keyword} maxLength={120} style={{ width: 264 }}
            placeholder="车间、位置、隐患描述" onSearch={v => setListQuery({ keyword: v.trim() }, true)} />
          <Select aria-label="原单状态" placeholder="全部原单状态" allowClear style={{ width: 148 }} options={options(phases)} value={phase || undefined}
            onChange={v => setListQuery({ phase: v }, true)} />
          <Select aria-label="运行模式" placeholder="全部模式" allowClear style={{ width: 120 }} options={options(['正式','测试'])} value={mode || undefined}
            onChange={v => setListQuery({ mode: v }, true)} />
          <Button icon={<ReloadOutlined />} loading={ledger.isFetching} onClick={() => ledger.refetch()}>刷新</Button>
        </Space>
        {ledger.isError ? <Failure error={ledger.error} retry={ledger.refetch} /> :
          <Table<Row> key={sheet.key} className={css.sheetGrid} bordered size="small" tableLayout="fixed"
            rowKey={row => row.id + '-' + (row.receipt_index ?? 'case')} loading={ledger.isFetching}
            dataSource={ledger.data?.items} columns={columns}
            scroll={{ x: columns.reduce((total, col) => total + Number(col.width ?? 150), 0),
              y: ledger.data?.items.length ? 'max(245px, calc(100dvh - 462px))' : undefined }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={empty} /> }}
            pagination={{ current: page, pageSize: size, total: ledger.data?.total, showSizeChanger: true,
              showTotal: total => '共 ' + total + ' 条', onChange: (p, s) => setListQuery({ page: s === size ? p : 1, page_size: s }) }}
          />}
      </div>}
    {detail && <RecordDrawer {...detail} close={() => setDetail(null)} manager={canManage} />}
  </section>
}
