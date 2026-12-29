// @vitest-environment happy-dom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { configIssue, ledgerSheet, sheets, type Designer, type Flow } from './reportingConfig'
import { saveFlow, retryRecord, syncReportingPeople } from './actions'
import WorkflowEditor from './WorkflowEditor'
import Reporting from './Reporting'

const query = vi.hoisted(() => ({ search: '', setListQuery: vi.fn() }))
vi.mock('@/lib/useListUrlState', () => ({ useListUrlState: () => ({
  params: new URLSearchParams(query.search), page: 1, pageSize: 20, setListQuery: query.setListQuery,
}) }))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ 'Content-Type': 'application/json' }) }))
vi.mock('@/lib/server-api', () => ({ serverApiUrl: (path: string) => path }))

const uid = 'ed1eb85a-91a6-4d1d-9336-38c7b3988114'
const initial: Flow = {
  version: 0, mode: '停用', notify_on_rejection: false, rejection_message: '', testers: [], alerts: [], general: [], major: [], exceptions: [],
  settings: {}, additions: [], workshops: [{ name: '测试车间', checkers: [uid], leaders: [uid] }],
}

afterEach(() => {
  vi.unstubAllGlobals()
  query.search = ''
  query.setListQuery.mockClear()
})

describe('隐患台账上报', () => {
  it('页面独立提供查询上下文，普通查询人员仅看到台账', async () => {
    const request = vi.fn(async () => Response.json({ data: { total: 0, items: [], can_manage: false } }))
    vi.stubGlobal('fetch', request)
    const host = document.createElement('div')
    const root = createRoot(host)
    try {
      await act(async () => root.render(<App><Reporting /></App>))
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
      expect(request).toHaveBeenCalledTimes(1)
      expect(host.textContent).toContain('暂无隐患上报记录')
      expect(host.textContent).not.toContain('流程配置')
      for (const sheet of sheets) expect(host.textContent).toContain(sheet.label)
      expect(ledgerSheet('invalid').key).toBe('reports')
      expect(ledgerSheet(null).key).toBe('reports')
      const receipt = Array.from(host.querySelectorAll('button')).find(b => b.textContent === '整改复核回执')
      await act(async () => receipt?.click())
      expect(query.setListQuery).toHaveBeenCalledWith({ sheet: 'reviews', phase: null }, true)
    } finally { await act(async () => root.unmount()) }
  })
  it('从地址恢复回执表，按回执而非隐患编号区分多轮数据', async () => {
    query.search = 'sheet=reviews&mode=测试&keyword=东门'
    const items = ['退回补充', '复核通过'].map((action, index) => ({
      id: uid, phase: '待核奖', failed: 0, mode: '测试', round_no: 2, receipt_index: index + 3,
      receipt_row: { at: '2026-01-01T10:00:00Z', actor: '核查员', action, round_no: index + 1,
        remark: index ? '' : '补充照片', receipt_id: uid, task_id: uid, steps: [] },
    }))
    const request = vi.fn(async (path: string) => {
      if (path.endsWith('/records/' + uid)) {
        return Response.json({ data: {
          ...items[1], reported_at: '2026-01-01T09:00:00Z', pending: [], initial: [], workers: [], deliveries: [],
          activity: [...Array(3).fill({ action: '提交隐患', at: '2026-01-01T09:00:00Z' }), ...items.map(i => i.receipt_row)],
        } })
      }
      const params = new URL(path, 'http://test').searchParams
      expect(params.get('sheet')).toBe('reviews')
      expect(params.get('mode')).toBe('测试')
      expect(params.get('keyword')).toBe('东门')
      return Response.json({ data: { total: 2, items, can_manage: false } })
    })
    vi.stubGlobal('fetch', request)
    const host = document.createElement('div')
    const root = createRoot(host)
    try {
      await act(async () => root.render(<App><Reporting /></App>))
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
      expect(host.textContent).toContain('复核回执号')
      expect(host.textContent).toContain('补充照片')
      expect(host.textContent).toContain('符合要求')
      const rows = Array.from(host.querySelectorAll('tr[data-row-key]'), tr => tr.getAttribute('data-row-key'))
      expect(new Set(rows).size).toBe(2)
      expect(host.textContent).not.toContain('派单提交时间')
      const firstRound = host.querySelector<HTMLButtonElement>('button[aria-label$="第 1 轮"]')
      expect(firstRound).toBeTruthy()
      await act(async () => firstRound?.click())
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
      const titles = Array.from(document.body.querySelectorAll('strong'), title => title.textContent)
      expect(titles.filter(title => title?.includes('当前回执'))).toEqual(['当前回执第 1 轮 · 退回补充'])
    } finally { await act(async () => root.unmount()) }
  })
  it('回执加载失败时支持重试，不当成空台账', async () => {
    query.search = 'sheet=dispatch'
    const request = vi.fn().mockResolvedValueOnce(new Response('', { status: 500 }))
      .mockResolvedValueOnce(Response.json({ data: { total: 0, items: [], can_manage: false } }))
    vi.stubGlobal('fetch', request)
    const host = document.createElement('div')
    const root = createRoot(host)
    try {
      await act(async () => root.render(<App><Reporting /></App>))
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
      expect(host.textContent).not.toContain('暂无车间派单回执')
      await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent === '重新加载')?.click())
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
      expect(request).toHaveBeenCalledTimes(2)
      expect(host.textContent).toContain('暂无车间派单回执')
    } finally { await act(async () => root.unmount()) }
  })
  it('只允许指定测试人，启用正式流程前校验每个接收组', () => {
    expect(configIssue({ ...initial, mode: '测试' })).toContain('测试')
    expect(configIssue({ ...initial, mode: '测试', testers: [uid] })).toBe('')
    expect(configIssue({ ...initial, mode: '正式' })).toContain('提醒人')
    expect(configIssue({ ...initial, workshops: [...initial.workshops,...initial.workshops] })).toContain('车间')
  })
  it('保存初核反馈开关并保留已配置的通知，拒绝非布尔值', async () => {
    const flow: Flow = { ...initial, notify_on_rejection: true, additions: [
      { id: uid, after: '01.06', title: '历史通知', when: '全部', message: '提醒', copy_to: [uid] },
    ] }
    const request = vi.fn().mockResolvedValueOnce(Response.json({ data: { ...flow, version: 1 } }))
    vi.stubGlobal('fetch', request)
    expect(await saveFlow(flow)).toMatchObject({ ok: true, data: { notify_on_rejection: true, additions: flow.additions } })
    expect(JSON.parse(request.mock.calls[0][1].body)).toEqual(flow)
    expect((await saveFlow(Object.assign({}, flow, { notify_on_rejection: 'false' }))).ok).toBe(false)
    expect(request).toHaveBeenCalledTimes(1)
  })
  it('写入前校验，限制在当前页面，拒绝重复提交过期版本', async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json({ data: { ...initial, version: 1 } }))
      .mockResolvedValueOnce(new Response('', { status: 409 }))
    vi.stubGlobal('fetch', request)
    expect((await saveFlow({ ...initial, mode: '测试' })).ok).toBe(false)
    expect((await retryRecord('../records')).ok).toBe(false)
    expect(request).not.toHaveBeenCalled()
    expect(await saveFlow(initial)).toMatchObject({ ok: true, data: { version: 1 } })
    expect(request).toHaveBeenCalledWith('/safety/hazard-reporting/config', expect.objectContaining({
      method: 'PUT', headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'safety:risk-hazard:hazard-inspection:hazard-reporting' }),
    }))
    expect((await saveFlow(initial)).ok).toBe(false)
  })
  it('点击发送节点只展示配置，初核反馈可切换，旧通知可管理且无新增入口', async () => {
    const model: Designer = {
      bot_connected: false,
      flow: { ...initial, settings: { '01.06': { title: '发送核查卡片', message: '核对现场', copy_to: [] } },
        additions: [{ id: uid, title: '原有提醒', when: '全部', after: '01.06', message: '请知悉', copy_to: [uid] }] },
      people: [{ id: uid, name: '测试人员', department: '测试部门', employee_no: 'T01' }],
      stages: ['核查','建单','派单','整改','复核','核奖'],
      nodes: [
        { key: '01.01', title: '员工上报', kind: '触发', group: '', target: '上报人', rule: '隐患描述必填', paths: { 下一步: '01.06' } },
        { key: '01.06', title: '发送核查卡片', kind: '办理', group: '', target: '车间核查人', rule: '现场照片', paths: { 结束: '终止' } },
        { key: '01.07', title: '提醒检查核查分工', kind: '通知', group: '', target: '异常接收人', rule: '暂停核查', paths: { 结束: '终止' } },
        { key: '04.09', title: '通知原核查人复核', kind: '办理', group: '', target: '原核查人', rule: '比对前后照片', paths: { 完成: '04.10' } },
        { key: '04.11', title: '发送待复核进度', kind: '通知', group: '', target: '整改人员', rule: '通知本单整改名单', paths: { 完成: '05.01' } },
        { key: '05.07', title: '补充整改材料', kind: '办理', group: '退回补充', target: '整改人员', rule: '保留原措施', paths: { 重新提交: '04.01' } },
        { key: '05.11', title: '重新整改后提交', kind: '办理', group: '不符合要求', target: '整改人员', rule: '重填措施', paths: { 重新提交: '04.01' } },
      ],
    }
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    const client = new QueryClient()
    const changed = vi.fn()
    try {
      await act(async () => root.render(<QueryClientProvider client={client}><App><WorkflowEditor model={model} onDirty={changed} /></App></QueryClientProvider>))
      const node = host.querySelector<HTMLButtonElement>('button[data-point="01.06"]')
      expect(node?.textContent).toContain('初次核查')
      expect(host.textContent).not.toContain('隐患描述必填')
      expect(host.textContent).toContain('配置自建应用')
      expect(host.textContent).toContain('设置发送应用')
      expect(host.querySelector('details')?.open).toBe(false)
      await act(async () => host.querySelector<HTMLButtonElement>('button[data-point="01.07"]')?.click())
      expect(host.textContent).toContain('异常接收人 · 核查和派单共用')
      expect(host.querySelector('[aria-label="配置本流程发送应用"]')).toBeTruthy()
      await act(async () => host.querySelector<HTMLButtonElement>('button[data-point="01.01"]')?.click())
      expect(host.textContent).toContain('发起上报的员工')
      expect(host.textContent).not.toContain('私聊指令')
      expect(host.textContent).toContain('飞书卡片附言')
      await act(async () => host.querySelector<HTMLButtonElement>('button[data-point="04.11"]')?.click())
      expect(host.querySelector('aside')?.textContent).toContain('本单整改人员')
      expect(host.textContent).toContain('飞书卡片附言')
      expect(host.textContent).toContain('退回补充')
      expect(host.textContent).toContain('重新整改')
      expect(host.textContent).not.toContain('插入通知')
      expect(host.querySelector('[aria-label*="插入通知"]')).toBeNull()
      await act(async () => node?.click())
      expect(node?.getAttribute('aria-pressed')).toBe('true')
      expect(host.textContent).not.toContain('现场照片')
      const toggle = () => host.querySelector<HTMLButtonElement>('[role="switch"][aria-label="初核未通过时反馈上报人"]')
      expect(toggle()?.getAttribute('aria-checked')).toBe('false')
      await act(async () => toggle()?.click())
      expect(changed).toHaveBeenCalledWith(true)
      expect(toggle()?.getAttribute('aria-checked')).toBe('true')
      expect(host.textContent).toContain('必填原因')
      expect(host.querySelector('[aria-label="反馈附言"]')).toBeTruthy()
      expect(host.textContent).toContain('反馈上报人')
      await act(async () => host.querySelector<HTMLButtonElement>('button[data-point="04.09"]')?.click())
      expect(toggle()).toBeNull()
      expect(host.textContent).not.toContain('比对前后照片')
      expect(host.querySelector('aside')?.textContent).toContain('自动接收人原核查人')
      await act(async () => node?.click())
      expect(toggle()?.getAttribute('aria-checked')).toBe('true')
      await act(async () => toggle()?.click())
      expect(host.textContent).not.toContain('必填原因')
      expect(host.textContent).not.toContain('执行明细')
      expect(host.textContent).not.toContain('新增通知')
      expect(host.textContent).toContain('原有提醒')
      await act(async () => Array.from(host.querySelectorAll('button')).find(b => b.textContent === '原有提醒')?.click())
      expect(toggle()).toBeNull()
      expect(host.textContent).toContain('移除通知')
      await act(async () => node?.click())
      expect(toggle()?.getAttribute('aria-checked')).toBe('false')
      expect(host.textContent).not.toContain('移除通知')
    } finally {
      await act(async () => root.unmount())
      client.clear()
      host.remove()
    }
  })
  it('从已保存应用刷新名单，不丢草稿或回退到应用范围外的本地人选', async () => {
    const model: Designer = {
      bot_connected: true, flow: { ...initial, apps: [{ app_id: 'cli_scope', name: '台账机器人' }], workshops: [] },
      people: [{ id: uid, name: '未授权员工', employee_no: '', department: '' }], stages: [],
      nodes: [
        { key: '01.06', title: '初核', kind: '办理', group: '', target: '车间核查人', rule: '', paths: {} },
        { key: '02.06', title: '派单', kind: '办理', group: '', target: '车间负责人', rule: '', paths: {} },
      ],
    }
    const person = { id: uid, name: '授权员工', employee_no: 'A1', department: '车间甲' }
    const snapshot = { people: [person], visible: 1, importable: 0, can_import: false, revision: 'a'.repeat(64) }
    const request = vi.fn()
      .mockResolvedValueOnce(Response.json({ data: snapshot }))
      .mockResolvedValueOnce(Response.json({ data: { ...snapshot, visible: 2, importable: 1, can_import: true } }))
      .mockResolvedValueOnce(new Response(null, { status: 502 }))
      .mockResolvedValueOnce(Response.json({ detail: { error_code: 'HAZARD_DEPARTMENT_NAME_UNAVAILABLE' } }, { status: 422 }))
    vi.stubGlobal('fetch', request)
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    const client = new QueryClient()
    const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) })
    const button = (text: string) => Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes(text))
    try {
      await act(async () => root.render(<QueryClientProvider client={client}><App><WorkflowEditor model={model} onDirty={vi.fn()} /></App></QueryClientProvider>))
      await settle()
      expect(request.mock.calls[0][0]).toMatch(/hazard-reporting\/directory$/)
      expect(host.textContent).toContain('飞书可见 1 人 · 可选 1 人')
      expect(button('补齐')).toBeUndefined()
      expect(host.querySelector('[aria-label="车间核查人"]')).toBeTruthy()
      await act(async () => host.querySelector<HTMLButtonElement>('[role="switch"]')?.click())
      await act(async () => button('刷新人员')?.click())
      await settle()
      expect(host.querySelector('[role="switch"]')?.getAttribute('aria-checked')).toBe('true')
      expect(button('补齐 1 名未绑定员工')).toBeTruthy()
      await act(async () => host.querySelector<HTMLButtonElement>('[data-point="02.06"]')?.click())
      expect(host.querySelector('[aria-label="整改负责人"]')).toBeTruthy()
      await act(async () => button('刷新人员')?.click())
      await settle()
      expect(host.textContent).toContain('检查飞书通讯录权限')
      expect(host.textContent).not.toContain('未授权员工')
      expect(button('补齐')).toBeUndefined()
      await act(async () => button('刷新人员')?.click())
      await settle()
      expect(host.textContent).toContain('请在飞书开通「获取部门基本信息」')
      expect(request).toHaveBeenCalledTimes(4)
      expect(request.mock.calls.every(([, opts]) => !opts.method || opts.method === 'GET')).toBe(true)
    } finally {
      await act(async () => root.unmount())
      client.clear()
      host.remove()
    }
  })
  it('补齐员工只提交已核对的名单版本，拒绝无效或过期的版本', async () => {
    const revision = 'a'.repeat(64)
    const request = vi.fn().mockResolvedValueOnce(new Response(null, { status: 409 }))
      .mockResolvedValueOnce(Response.json({ data: { people: [{ id: uid }] } }))
    vi.stubGlobal('fetch', request)
    expect((await syncReportingPeople({ revision: '' })).ok).toBe(false)
    expect(request).not.toHaveBeenCalled()
    expect((await syncReportingPeople({ revision })).ok).toBe(false)
    expect((await syncReportingPeople({ revision })).ok).toBe(true)
    expect(request.mock.calls[1][0]).toMatch(/hazard-reporting\/directory\/sync$/)
    expect(request.mock.calls[1][1]).toMatchObject({ method: 'POST', body: JSON.stringify({ revision }) })
    expect(configIssue({ ...initial, workshops: [{ name: ' ', leaders: [uid], checkers: [] }] })).toContain('填写发生车间')
  })
  it('提交凭证仅走保存入口，拒绝把凭证关联给其他应用', async () => {
    const flow = { ...initial, apps: [{ app_id: 'cli_test', name: '台账机器人' }], rejection_message: '已收到反馈' }
    const request = vi.fn().mockResolvedValue(Response.json({ data: { ...flow, version: 1 } }))
    vi.stubGlobal('fetch', request)
    expect((await saveFlow(flow, { cli_other: 'mock-secret' })).ok).toBe(false)
    expect((await saveFlow(flow, { cli_test: ' ' })).ok).toBe(false)
    expect(request).not.toHaveBeenCalled()
    const result = await saveFlow(flow, { cli_test: 'mock-secret' })
    expect(result.ok).toBe(true)
    expect(JSON.stringify(result)).not.toContain('mock-secret')
    expect(JSON.parse(request.mock.calls[0][1].body)).toMatchObject({
      app_secret: 'mock-secret', rejection_message: '已收到反馈', apps: flow.apps,
    })
  })
})
