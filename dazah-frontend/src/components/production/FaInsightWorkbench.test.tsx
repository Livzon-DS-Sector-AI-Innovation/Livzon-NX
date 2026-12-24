/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'
import { askFa } from '@/actions/production-inquiry'
import Page from '@/app/(dashboard)/production/insights/page'
import { analyzeFaInsight, reviewFaInsight, approveFaInsight } from '@/actions/production-insights'

vi.mock('@/actions/production-inquiry', () => ({
  askFa: vi.fn(), renameFa:vi.fn(),removeFa:vi.fn(),transferFa:vi.fn(),
}))
vi.mock('@/actions/production-insights', () => ({
  analyzeFaInsight: vi.fn(), reviewFaInsight: vi.fn(), approveFaInsight: vi.fn(),
}))
vi.mock('@/components/shared/ThemedSeriesChart', () => ({ default: () => <div>批次曲线</div> }))

const row = {
  digest: 'a'.repeat(64), state: 'open', revision: 0,
  signal: { target: 'FA12345', day: '2026-12-12', kind: '产量波动', title: '产量待核实',
    evidence: ['登记数据待核对'], source: 'production', points: [{ kg: 234.5, day: '2026-12-12', batch: 'FA12345' }] },
}
const board = {
  workshop: '103', product: 'FA', stage: 'fermentation', as_of: '2026-12-12', source_access: ['production'],
  current: [row], history: [], library: [], current_total: 1, total: 0, library_total: 0,
  model_status: 'bound', can_operate: true, can_approve: false, can_export: false, plan_available: true, output_count: 1,
}
const response = (extra: object = {}) => Response.json({ data: { ...board, ...extra } })
let root: Root
let host: HTMLDivElement
const request = vi.fn()
const render = async () => { await act(async () => root.render(<App><Page /></App>)) }
const waitText = async (text: string) => {
  await vi.waitFor(async () => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
    expect(document.body.textContent).toContain(text)
  }, { timeout: 3000 })
}
const click = async (label: string) => {
  const el = [...document.querySelectorAll<HTMLElement>('button,[role=tab]')]
    .find(node => node.textContent?.replace(/\s/g, '') === label.replace(/\s/g, ''))
  expect(el, label).toBeTruthy()
  await act(async () => { el!.click() })
}
const fill = async (el: HTMLTextAreaElement, value: string) => {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  setProductionAdminForTest()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  request.mockReset().mockImplementation(async () => response())
  vi.stubGlobal('fetch', request)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  clearProductionAuthForTest()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})
it('loads from the dashboard with no global query provider and clears evidence on sign out', async () => {
  await render()
  await waitText('登记数据待核对')
  expect(host.textContent).toContain('234.5 kg')
  expect(host.textContent).toContain('批号、罐号、日期和产量')
  expect(host.textContent).not.toMatch(/脱敏摘要|匿名证据/)
  expect(request).toHaveBeenCalledWith('/api/v1/production/insights/103/FA?current_page=1',
    expect.objectContaining({ cache: 'no-store', headers: { 'X-Dazah-Page-Key': 'production:insights' } }))
  expect(analyzeFaInsight).not.toHaveBeenCalled()
  await act(async () => clearProductionAuthForTest())
  expect(host.textContent).toContain('无权访问')
  expect(host.textContent).not.toContain('FA12345')
})

it('keeps the stage switch after refresh in the analysis header and hides it for single-stage products', async () => {
  request.mockImplementation(async (url: string) => url.includes('/unassigned/FL')
    ? response({ product: 'FL', workshop: 'unassigned', stage: 'premix', current: [], current_total: 0 })
    : response())
  await render()
  await waitText('FA12345')
  const header = host.querySelector('[role="group"][aria-label="分析概况"]')
  expect(header?.textContent).toContain('L-苯丙氨酸')
  expect([...header!.querySelectorAll('button')].map(button => button.textContent?.replace(/\s/g, '')))
    .toEqual(['刷新', '发酵', '提炼'])
  await click('氟苯尼考')
  await waitText('当前没有待核查事项')
  expect(host.querySelector('[aria-label="分析概况"]')?.textContent).toContain('氟苯尼考')
  expect(host.querySelector('[aria-label="选择工段"]')).toBeNull()
})

it('separates extraction totals, missing data and query choices without assigning a workshop', async () => {
  request.mockImplementation(async (url: string) => {
    if (url.includes('/dialogues')) return Response.json({ data: {
      available: ['extract_plan', 'reported', 'finished', 'confirmed', 'unconfirmed'], more: false, threads: [],
    } })
    if (url.includes('/pending-extract/TY')) return response({
      product: 'TY', workshop: 'pending-extract', stage: 'extraction', current: [], current_total: 0,
      extraction: { start:'2026-11-27', end:'2026-12-26', planned:300, reported:180, inbound:150,
        completion:50, gap:150, pending:null, last_inbound:'2026-12-08',
        ledger_synced:'2026-12-09T23:00:00Z', detail_synced:null, notices:['成品入库明细尚未同步'] },
    })
    return url.includes('/unassigned/TY') ? response({ product:'TY', workshop:'unassigned', current:[] }) : response()
  })
  await render()
  await waitText('FA12345')
  await click('L-色氨酸')
  await waitText('车间待确认 · 发酵')
  await click('提炼')
  await waitText('成品入库明细尚未同步')
  const afterStageChange = request.mock.calls.length
  await click('L-色氨酸')
  expect(request).toHaveBeenCalledTimes(afterStageChange)
  expect(host.textContent).toContain('车间待确认 · 提炼')
  expect(host.textContent).toContain('50%')
  expect(host.textContent).toContain('180 kg')
  expect(host.textContent).toContain('2026-12-10 07:00')
  expect(host.textContent).not.toMatch(/接收|FA12345|设备记录|待确认 0/)
  await click('智能问答')
  await waitText('查完成率')
  expect(host.textContent).not.toMatch(/查接收|发酵罐|放罐产量/)
  await click('发酵')
  await waitText('车间待确认 · 发酵')
  expect(host.textContent).not.toContain('查完成率')
})

it('clears the active product and its private dialogue when switching scope', async () => {
  request.mockImplementation(async (url: string) => {
    if (url.includes('/dialogues')) return Response.json({ data: {
      available: ['experience'], more: false, threads: url.includes('/103/FA/') ?
        [{ id: 'a', title: '苯丙专属问答', updated_at: '2026-12-01', revision: 1 }] : [],
    } })
    return url.includes('201-2-mc') ? response({ product: 'MC', workshop: '201-2-mc', stage: 'extraction', current: [] })
      : url.includes('/MC') ? response({ product: 'MC', workshop: '101-2', current: [] }) : response()
  })
  await render()
  await waitText('FA12345')
  await click('智能问答')
  await waitText('苯丙专属问答')
  await click('霉酚酸')
  await waitText('101-2 车间')
  expect(host.textContent).not.toContain('苯丙专属问答')
  expect(host.textContent).not.toContain('FA12345')
  await click('提炼')
  await waitText('查接收')
  expect(request.mock.calls.some(([url]) => url.includes('/201-2-mc/MC/dialogues'))).toBe(true)
})

it('scopes paginated private history and drops older titles when switching to premix', async () => {
  const base = '/api/v1/production/insights/101-2/LN/dialogues'
  const thread = { id: 'b', title: '林可历史查询', revision: 3, updated_at: '2026-01-02' }
  request.mockImplementation(async (url: string) => {
    if (url === base + '?page=1') return Response.json({ data: {
      threads: [{ ...thread, id: 'a', title: '林可近期查询' }], available: ['output'], more: true,
    } })
    if (url === base + '?page=2') return Response.json({ data: { threads: [thread], more: false } })
    if (url === base + '/b') return new Response(null, { status: 403 })
    if (url.includes('/dialogues')) return Response.json({ data: {
      threads: [], more: false, available: ['flow', 'inbound'],
    } })
    if (url.includes('/LN?')) return response({ product: 'LN', workshop: '101-2', current: [] })
    if (url.includes('/FL?')) return response({ product: 'FL', workshop: 'unassigned', stage: 'premix', current: [] })
    return response()
  })
  await render()
  await waitText('FA12345')
  await click('林可')
  await waitText('101-2 车间')
  await click('智能问答')
  await waitText('林可历史查询')
  expect(host.textContent).toContain('林可近期查询')
  expect(host.textContent).not.toMatch(/查漏报|写报告/)
  await click('林可历史查询')
  await waitText('对话已移除或权限已变更')
  expect(host.querySelector('textarea')).toBeNull()
  await click('氟苯尼考')
  await waitText('查入库')
  expect(host.textContent).toContain('查计划')
  expect(host.textContent).not.toMatch(/林可近期查询|林可历史查询|对话已移除/)
  expect(request.mock.calls.filter(([url]) => url.includes('/dialogues')).map(([url]) => url))
    .toEqual([base + '?page=1', base + '?page=2', base + '/b', '/api/v1/production/insights/unassigned/FL/dialogues?page=1'])
})

it('never requests a workspace without its grants', async () => {
  clearProductionAuthForTest()
  await render()
  expect(request).not.toHaveBeenCalled()
  expect(host.textContent).toContain('无权访问智能分析')
})

it.each([403, 500, 'scope'])('fails closed on error %s and allows retry', async failure => {
  request.mockResolvedValueOnce(typeof failure === 'number'
    ? new Response('private', { status: failure }) : response({ workshop: '203' }))
  await render()
  await waitText(failure === 500 ? '智能分析加载失败' : '无权访问当前分析')
  expect(host.textContent).not.toContain('FA12345')
  await click('重新加载')
  await waitText('登记数据待核对')
})

it('keeps the tab bar mounted and uses all three first pages from one response', async () => {
  await render()
  await waitText('登记数据待核对')
  const tabs = host.querySelector('[role="tablist"]')
  expect(tabs).toBeTruthy()
  request.mockImplementation(() => new Promise<Response>(() => {}))
  await click('分析记录')
  expect(host.querySelector('[role="tablist"]')).toBe(tabs)
  expect(host.textContent).toContain('暂无已保存的分析或核查记录')
  await click('生产经验库')
  expect(host.textContent).toContain('暂无已复核入库的经验')
  await click('主动分析 (1)')
  expect(host.textContent).toContain('登记数据待核对')
  expect(request).toHaveBeenCalledTimes(1)
})

it('keeps the controls in place but removes old evidence during a slow stage change', async () => {
  await render()
  await waitText('登记数据待核对')
  const stage = host.querySelector('[aria-label="选择工段"]')
  const tabs = host.querySelector('[role="tablist"]')
  let finish!: (response: Response) => void
  request.mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve }))
  await click('提炼')
  expect(host.querySelector('[aria-label="选择工段"]')).toBe(stage)
  expect(host.querySelector('[role="tablist"]')).toBe(tabs)
  expect(host.textContent).not.toContain('FA12345')
  expect(host.textContent).toContain('203 车间 · 提炼')
  finish(new Response(null, { status: 403 }))
  await waitText('无权访问当前分析')
  expect(host.textContent).not.toContain('FA12345')
})

it('shows the question workspace while history loads and drops its draft on product change', async () => {
  await render()
  await waitText('登记数据待核对')
  let finish!: (response: Response) => void
  request.mockImplementation(async (url: string) => {
    if (url.includes('/103/FA/dialogues')) return new Promise<Response>(resolve => { finish = resolve })
    if (url.includes('/dialogues')) return Response.json({ data: { available:['experience'], threads:[], more:false } })
    return response({ product:'MC', workshop:'101-2', current:[], current_total:0 })
  })
  await click('智能问答')
  const input = host.querySelector('textarea')
  expect(input).toBeTruthy()
  expect(host.textContent).toContain('新建对话')
  expect(host.textContent).not.toContain('暂无历史对话')
  await fill(input!, '只留在苯丙氨酸的草稿')
  finish(Response.json({ data:{ available:['output'], threads:[], more:false } }))
  await waitText('暂无历史对话')
  expect(host.querySelector('textarea')).toBe(input)
  expect(input!.value).toContain('草稿')
  await click('霉酚酸')
  await waitText('暂无历史对话')
  expect(host.querySelector('textarea')?.value).toBe('')
})

it('limits read-only access, supports selecting evidence and handles empty lists', async () => {
  const second = { ...row, digest: 'b'.repeat(64), signal: { ...row.signal, target: '301A',
    title: '连续下降', points: [...row.signal.points, ...row.signal.points] } }
  request.mockImplementation(async () => response({ can_operate: false, current: [row, second] }))
  await render()
  await waitText('仅可查看')
  expect(host.textContent).not.toMatch(/生成 AI 分析|填写核查结果|导出/)
  await act(async () => host.querySelectorAll<HTMLButtonElement>('[aria-label="分析事项"] button[aria-pressed]')[1].click())
  expect(host.textContent).toContain('批次曲线')
  await click('分析记录')
  await waitText('暂无已保存')
  await click('生产经验库')
  await waitText('暂无已复核')
})

it.each(['unbound', 'blocked'])('keeps local review but disables AI when %s', async model_status => {
  request.mockImplementation(async () => response({ model_status }))
  await render()
  await waitText('仅本地核查')
  const button = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('生成 AI 分析'))
  expect(button?.disabled).toBe(true)
  await click('填写核查结果')
  await waitText('核实情况')
  expect(analyzeFaInsight).not.toHaveBeenCalled()
})

const finding = { assessment: '需要核对单据', check: '核查原始记录', citations: [1] }
it('runs the requested analysis, reloads its saved version and follows up on that version', async () => {
  vi.mocked(analyzeFaInsight).mockResolvedValue({ ok: true, data: { finding, revision: 1 } })
  await render()
  await waitText('登记数据待核对')
  request.mockImplementation(async () => response({ current: [{ ...row, revision: 1, analysis: finding }] }))
  await click('生成 AI 分析')
  await waitText('需要核对单据')
  expect(analyzeFaInsight).toHaveBeenCalledWith({ digest: row.digest, revision: 0, question: '' }, '103/FA')
  await click('继续追问')
  const input = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="追问内容"]')!
  expect(input.value).toBe('')
  expect(input.maxLength).toBe(2000)
  const submit = [...host.querySelectorAll('button')].find(node => node.textContent === '提交追问')!
  expect(submit.disabled).toBe(true)
  await fill(input, '   ')
  expect(submit.disabled).toBe(true)
  for (const label of ['下一步查哪些单据？', '同类案例有什么参考价值？', '核对依据？']) {
    await click(label)
    expect(input.value).toBe(label)
  }
  expect(analyzeFaInsight).toHaveBeenCalledTimes(1)
  await click('提交追问')
  expect(input.value).toBe('')
  expect(analyzeFaInsight).toHaveBeenLastCalledWith({ digest: row.digest, revision: 1, question: '核对依据？' }, '103/FA')
  expect(host.textContent).toContain('核对依据？')
  await click('收起追问')
  expect(host.textContent).not.toContain('核对依据？')
})

it('keeps a rejected draft editable and clears it after a successful custom follow-up', async () => {
  request.mockImplementation(async () => response({ current: [{ ...row, revision: 1, analysis: finding }] }))
  vi.mocked(analyzeFaInsight)
    .mockResolvedValueOnce({ ok: false, message: '请围绕当前事项重新提问' })
    .mockResolvedValueOnce({ ok: true, data: { finding, revision: 1 } })
  await render()
  await waitText('继续追问')
  await click('继续追问')
  const input = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="追问内容"]')!
  await fill(input, '对比其他车间记录')
  await click('提交追问')
  await waitText('请围绕当前事项重新提问')
  expect(input.value).toBe('对比其他车间记录')
  await click('核对依据？')
  const question = '核对依据？我没听明白，按 3 点给我捋捋呗。\n' + 'MES 和台账对不上，可能是啥情况？'.repeat(15)
  await fill(input, '  ' + question + '  ')
  await click('提交追问')
  expect(analyzeFaInsight).toHaveBeenLastCalledWith({ digest: row.digest, revision: 1, question }, '103/FA')
  expect(host.textContent).toContain(question)
  expect(input.value).toBe('')
  await act(async () => clearProductionAuthForTest())
  expect(host.textContent).not.toContain(question)
  expect(host.querySelector('textarea')).toBeNull()
})

it('discards unfinished questions when switching records', async () => {
  const current = [row, { ...row, digest: 'b'.repeat(64), signal: { ...row.signal, target: 'FA12346' } }]
    .map(item => ({ ...item, revision: 1, analysis: finding }))
  request.mockImplementation(async () => response({ current }))
  await render()
  await waitText('继续追问')
  await click('继续追问')
  await fill(host.querySelector<HTMLTextAreaElement>('textarea[aria-label="追问内容"]')!, '这一批的依据是什么？')
  await act(async () => host.querySelectorAll<HTMLButtonElement>('[aria-label="分析事项"] button[aria-pressed]')[1].click())
  expect(host.querySelector('textarea')).toBeNull()
  await click('继续追问')
  expect(host.querySelector<HTMLTextAreaElement>('textarea[aria-label="追问内容"]')!.value).toBe('')
  expect(analyzeFaInsight).not.toHaveBeenCalled()
})

it.each([
  { can_operate: false, model_status: 'bound' },
  { can_operate: true, model_status: 'unbound' },
  { can_operate: true, model_status: 'blocked' },
])('disables follow-up on saved findings without access %j', async permissions => {
  request.mockImplementation(async () => response({ ...permissions, current: [{ ...row, revision: 1, analysis: finding }] }))
  await render()
  await waitText('需要核对单据')
  const toggle = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('继续追问'))
  if (permissions.can_operate) expect(toggle?.disabled).toBe(true)
  else expect(toggle).toBeUndefined()
  expect(host.querySelector('textarea')).toBeNull()
  expect(analyzeFaInsight).not.toHaveBeenCalled()
})

it('requires two steps for recording a pending check', async () => {
  vi.mocked(reviewFaInsight).mockResolvedValue({ ok: true, data: { ...row, state: 'pending',
    revision: 1, signal: { ...row.signal, kind: '产量波动', source: 'production' } } })
  await render()
  await waitText('登记数据待核对')
  await click('填写核查结果')
  await waitText('核实情况')
  await click('下一步')
  expect(reviewFaInsight).not.toHaveBeenCalled()
  await fill(document.querySelector('.ant-modal textarea')!, '待补充单据')
  await click('下一步')
  await waitText('确认保存核查')
  expect(reviewFaInsight).not.toHaveBeenCalled()
  await click('确认保存')
  expect(reviewFaInsight).toHaveBeenCalledWith({ digest: row.digest, revision: 0,
    review: { outcome: '暂时无法确认', reason: '待补充单据', action: '' } }, '103/FA')
})

it('requires approval and export grants for saved records', async () => {
  const review = { ...row, revision: 1, state: 'review' as const, signal: { ...row.signal, kind: '数据核对' as const,
    source: 'production' as const }, reviews: [{ author: '甲', outcome: '确认异常' as const,
      reason: '已确认', action: '修正登记', at: '2026-12-12T10:00:00' }] }
  request.mockImplementation(async () => response({ history: [review], total: 1 }))
  vi.mocked(approveFaInsight).mockResolvedValue({ ok: true, data: { ...review, state: 'accepted' } })
  await render()
  await waitText('登记数据待核对')
  await click('分析记录')
  await waitText('等待复核')
  expect(host.textContent).not.toMatch(/复核入库|导出/)
  request.mockImplementation(async () => response({ history: [review], total: 1, can_approve: true, can_export: true }))
  await click('刷新')
  await waitText('复核入库')
  await click('导出')
  expect(request.mock.calls.at(-1)?.[0]).toContain('/export?digest=' + row.digest + '&revision=1')
  await click('复核入库')
  await waitText('复核并加入')
  expect(approveFaInsight).not.toHaveBeenCalled()
  request.mockImplementation(async () => response({ library: [{ ...review, state: 'accepted' }], library_total: 1 }))
  await click('确认')
  await waitText('已复核 · 1')
  expect(approveFaInsight).toHaveBeenCalledWith({ digest: row.digest, revision: 1 }, '103/FA')
})

it('queries independently of the current issue, follows up using only the private thread and clears on sign out', async()=>{
  const thread={id:'1b8f22cc-146e-476d-a766-4b2fc0e3ae42',title:'我的月报',revision:1,updated_at:'2026-12-01T12:00:00Z'}
  const detail={day:'2025-05-01',batch:'FA10001',tank:'304A',kind:'已登记',kg:1234,detail:''}
  const stats={label:'2025-05',total:1234,count:1,average:1234}
  const answer={
    plan:{datasets:['output' as const],group:'day' as const,metric:'sum' as const,order:'recent' as const,report:false},
    summary:'去年五月的登记量',interpretation:'核对原表',
    tables:[{source:'output' as const,name:'放罐产量',comparison:false,note:'台账口径',stats,groups:[stats,stats],group_count:2,rows:[detail]}],
  }
  const dialogue={thread,more:false,turns:[{sequence:1,question:'去年五月',created_at:thread.updated_at,answer}]}
  const ask=vi.mocked(askFa)
  ask.mockResolvedValue({ok:true,data:dialogue})
  request.mockImplementation(async (url:string)=>url.includes('/dialogues?') ?
    Response.json({data:{threads:ask.mock.calls.length?[thread]:[],available:['output','schedule'],more:false}}):
    url.includes('/dialogues/')?Response.json({data:dialogue}):response({current:[],current_total:0}))
  await render()
  await waitText('智能问答')
  await click('智能问答')
  await waitText('想了解哪一批')
  expect(ask).not.toHaveBeenCalled()
  expect(host.textContent).not.toContain('近 90 天')
  const input = ()=>host.querySelector<HTMLTextAreaElement>('textarea:not([aria-hidden])')!
  await fill(input(),'去年五月')
  await click('发送')
  await waitText('去年五月的登记量')
  expect(ask).toHaveBeenCalledWith({question:'去年五月',revision:0,thread_id:undefined},'103/FA')
  expect(host.textContent).toContain('批次曲线')
  expect(host.textContent).toContain('转核查')
  expect(host.textContent).not.toContain('导出 Excel')
  expect(host.querySelector('a[href*="FA10001"]')).toBeTruthy()
  await fill(input(),'按罐看')
  await click('发送')
  expect(ask).toHaveBeenLastCalledWith({question:'按罐看',thread_id:thread.id,revision:1},'103/FA')
  await click('新建对话')
  expect(host.textContent).not.toContain('去年五月的登记量')
  await click('我的月报')
  await waitText('去年五月的登记量')
  await act(async()=>clearProductionAuthForTest())
  expect(host.textContent).not.toContain('FA10001')
})

it('keeps read-only and unbound workspaces from submitting',async()=>{
  request.mockImplementation(async(url:string)=>url.includes('/dialogues?')?
    Response.json({data:{threads:[],available:['output'],more:false}}):response({can_operate:false,model_status:'unbound'}))
  await render()
  await waitText('智能问答')
  await click('智能问答')
  await waitText('当前账号仅可查阅个人记录')
  expect(host.querySelector('textarea')).toBeNull()
  expect(askFa).not.toHaveBeenCalled()
})
