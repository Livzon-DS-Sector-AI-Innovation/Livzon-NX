'use client'

import { useRef, useState, type CSSProperties } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Empty, Flex, Input, Modal, Spin, Typography, theme } from 'antd'
import { BarChartOutlined, DeleteOutlined, EditOutlined, FileTextOutlined, HistoryOutlined, MessageOutlined, PlusOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import { askFa, removeFa, renameFa, transferFa } from '@/actions/production-inquiry'
import { insightKey, insightPath, INSIGHTS_PAGE_KEY, INSIGHT_QUESTION_LIMIT } from '@/lib/production-workbench'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'
import ProductionConfirmButton from './ProductionConfirmButton'
import { useProductionPermissions } from './useProductionPermissions'
import FaInquiryResult from './FaInquiryResult'
import styles from './FaInquiry.module.css'

type S = components['schemas']
type Props = {
  data: S['Workbench']
  busy: boolean
  setBusy: (busy: boolean) => void
  open: (tab: 'history'|'library', digest?: string) => void
}
const names: Record<S['InquiryTable']['source'], string> = {
  extract_plan:'提炼计划',reported:'计划表实际完成',finished:'成品入库总账',confirmed:'已确认入库明细',unconfirmed:'待确认入库明细',
  receipts:'提炼接收',statin:'飞书实绩',flow:'预混计划',inbound:'仓储确认入库',
  ledger:'发酵批次',output:'放罐产量',schedule:'排产',missing:'漏报',fa450:'450 实绩',anomaly:'异常',changes:'换表变动',
  daily:'日报',archive:'批次档案',equipment:'设备',photo:'照片归档',experience:'生产经验',
}
const fermentationStarters = [
  { label:'看产量', icon:<BarChartOutlined />, question:'最近 10 批的放罐产量是多少？按批号列出。' },
  { label:'查漏报', icon:<SearchOutlined />, question:'本月哪些批次已经到计划放罐时间，还没登记产量？' },
  { label:'做对比', icon:<HistoryOutlined />, question:'今年截至今天的放罐总产量与去年同期相比怎么样？按月对比。' },
  { label:'写报告', icon:<FileTextOutlined />, question:'汇总本月放罐产量和到期未填批次，整理成一份简短的月报。' },
]

async function read<T>(base:string,suffix:string,signal:AbortSignal): Promise<T> {
  const response = await fetch(base+suffix,{ signal,cache:'no-store',headers:{'X-Dazah-Page-Key':INSIGHTS_PAGE_KEY} })
  if (!response.ok) throw new Error(String(response.status))
  const payload: {data:T} = await response.json()
  return payload.data
}

async function list(base:string,signal:AbortSignal) {
  let page = 1
  const result = await read<S['InquiryHistory']>(base,'?page=1',signal)
  while (result.more) {
    const next = await read<S['InquiryHistory']>(base,'?page='+ ++page,signal)
    result.threads.push(...next.threads)
    result.more=next.more
  }
  return result
}

function dateGroup(time:string) {
  const day = (millis:number) => Math.floor((millis+8*3600000)/86400000)
  const diff = day(Date.now())-day(Date.parse(time))
  return diff===0 ? '今天' : diff === 1 ? '昨天' : diff < 7 ? '最近 7 天' : '更早'
}

export default function FaInquiry({data,busy,setBusy,open}:Props) {
  const {token}=theme.useToken()
  const scope=insightKey(data)
  const base=insightPath(scope)+'/dialogues'
  const starters=data.stage==='extraction' ? [
    {label:'查完成率',icon:<BarChartOutlined />,question:'本期提炼计划、计划表实际完成量和成品入库总账分别是多少？入库完成率和计划缺口是多少？'},
    {label:'看入库趋势',icon:<HistoryOutlined />,question:'按月统计今年成品入库总量，与去年同期对比。'},
    {label:'查待确认',icon:<SearchOutlined />,question:'本期还有哪些未确认的成品入库明细？按批号列出。'},
    ...(data.workshop === 'pending-extract' ? [] : [{label:'查接收',icon:<SearchOutlined />,question:'最近 10 条提炼接收记录有哪些？按批号列出。'}]),
  ] : data.stage==='premix' ? [
    {label:'查计划',icon:<SearchOutlined />,question:'列出最近 10 批预混剂生产计划。'},
    {label:'查入库',icon:<BarChartOutlined />,question:'按月统计仓储已确认入库的数量。'},
  ] : data.product==='LN' ? fermentationStarters.filter(x=>x.label==='看产量'||x.label==='做对比') : fermentationStarters
  const {canDelete}=useProductionPermissions(INSIGHTS_PAGE_KEY)
  const {message}=App.useApp()
  const client=useQueryClient()
  const [selected,setSelected]=useState('')
  const [before,setBefore]=useState<number>()
  const [draft,setDraft]=useState('')
  const [search,setSearch]=useState('')
  const [title,setTitle]=useState<string>()
  const [sending,setSending]=useState(false)
  const lock=useRef(false)
  const stream=useRef<HTMLDivElement>(null)
  const history=useQuery({queryKey:[base],queryFn:({signal})=>list(base,signal),retry:false,gcTime:0,refetchInterval:busy?false:120000})
  const threads = history.data?.threads ?? []
  const known=threads.some(row=>row.id===selected)
  const current=useQuery({
    queryKey:[base,selected,before],enabled:!!selected && known && !history.isError,
    queryFn:({signal})=>read<S['InquiryDialogue']>(base,'/'+selected+(before?'?before='+before:''),signal),
    retry:false,gcTime:0,refetchInterval:busy?false:120000,
  })
  const dialogue=known && !current.isError ? current.data : undefined
  const thread=dialogue?.thread
  const canAsk=data.can_operate && data.model_status==='bound' && (!selected || !!thread) && !before
  const visible=threads.filter(row=>row.title.toLowerCase().includes(search.trim().toLowerCase()))
  const choose=(key:string)=>{
    setSelected(key)
    setBefore(undefined)
    setDraft('')
    setTitle(undefined)
  }
  async function run(label:string,task:()=>Promise<void>){
    if(lock.current) return false
    lock.current=true
    setBusy(true)
    try{
      await task()
      return true
    } catch(error) {
      message.error(getActionErrorMessage(error,label))
      await history.refetch()
      return false
    } finally {
      lock.current=false
      setBusy(false)
    }
  }
  async function ask(){
    const question=draft.trim()
    if(!question || !canAsk || !history.data || busy) return
    await run('智能问答',async()=>{
      setSending(true)
      const result=unwrapServerActionResult(await askFa({question,thread_id:thread?.id,revision:thread?.revision??0},scope))
      client.setQueryData([base,result.thread.id,undefined],result)
      setSearch('')
      choose(result.thread.id)
      await history.refetch()
      requestAnimationFrame(()=>{if(stream.current) stream.current.scrollTop=stream.current.scrollHeight})
    })
    setSending(false)
  }
  async function rename(){
    if(!thread || !title?.trim()) return
    await run('重命名',async()=>{
      unwrapServerActionResult(await renameFa(thread.id,{title,revision:thread.revision},scope))
      setTitle(undefined)
      await Promise.all([history.refetch(),current.refetch()])
    })
  }
  function remove(){
    if(!thread) return false
    return run('删除对话',async()=>{
      unwrapServerActionResult(await removeFa(thread.id,thread.revision,scope))
      choose('')
      await history.refetch()
    })
  }
  function transfer(sequence:number,batch:string){
    return run('转入核查',async()=>{
      const saved=unwrapServerActionResult(await transferFa(selected,{sequence,batch},scope))
      message.success('已关联核查记录')
      open('history',saved.digest)
    })
  }
  if(history.isError) return <div className={styles.error}>
    <Empty description="无法读取个人对话"><Button onClick={()=>void history.refetch()}>重新加载</Button></Empty>
  </div>

  const colors={
    '--line':token.colorBorderSecondary, '--soft':token.colorFillQuaternary,'--primary':token.colorPrimary,
    '--muted': token.colorTextSecondary,'--active':token.colorPrimaryBg,'--paper':token.colorBgContainer,
  } as CSSProperties
  return <div className={styles.workspace} style={colors}>
    <aside className={styles.aside}>
      <Button icon={<PlusOutlined />} type="primary" disabled={busy || !data.can_operate} onClick={()=>choose('')}>新建对话</Button>
      <Input prefix={<SearchOutlined />} placeholder="搜索我的对话" value={search} allowClear onChange={e=>setSearch(e.target.value)} />
      <div className={styles.threads} aria-busy={history.isPending}>
        {history.isPending && <Spin size="small" delay={200} />}
        {visible.map((h,i)=><div key={h.id}>
          {(!i || dateGroup(h.updated_at)!==dateGroup(visible[i-1].updated_at)) &&
            <div className={styles.group}>{dateGroup(h.updated_at)}</div>}
          <button title={h.title} disabled={busy} className={styles.thread} aria-current={selected===h.id}
            onClick={()=>choose(h.id)}><MessageOutlined /><span>{h.title}</span></button>
        </div>)}
        {history.data && !visible.length && <div className={styles.group}>{search?'没有匹配的对话':'暂无历史对话'}</div>}
      </div>
    </aside>
    <section className={styles.main}>
      {thread && <div className={styles.heading}>
        <Typography.Text strong ellipsis>{thread.title}</Typography.Text>
        {data.can_operate && <Flex>
          <Button type="text" icon={<EditOutlined />} title="重命名" aria-label="重命名" disabled={busy} onClick={()=>setTitle(thread.title)} />
          {canDelete && data.can_delete && <ProductionConfirmButton type="text" icon={<DeleteOutlined />} aria-label="删除对话" disabled={busy}
            title="删除此对话？" description="删除后将无法从个人历史中打开。已转入的核查和原台账保持不变。" onConfirm={remove} />}
        </Flex>}
      </div>}
      <div className={styles.stream} ref={stream} aria-live="polite">
        {!selected ? <div className={styles.welcome}>
          <div className={styles.mark}><BarChartOutlined /></div>
          <Typography.Title level={4}>想了解哪一批、哪一天的生产情况？</Typography.Title>
          <Typography.Text type="secondary">可以直接问，也可以从下面选一个问题继续修改。</Typography.Text>
          <div className={styles.starters}>
            {starters.map(({label,question,icon})=><button key={label} disabled={busy || !canAsk}
              onClick={()=>setDraft(question)}><strong>{icon}　{label}</strong><span>{question}</span></button>)}
          </div>
          <div className={styles.sources}>{history.data && '可查范围　' + history.data.available.map(x=>names[x]).join('、')}</div>
        </div> : current.isError || !known ? <Empty description="对话已移除或权限已变更" /> : !dialogue ? <Spin delay={200} /> :
          <>
            <Flex justify="center" gap={10}>
              {dialogue.more && <Button type="link" disabled={busy} onClick={()=>setBefore(dialogue.turns[0].sequence)}>更早的问答</Button>}
              {before && <Button type="link" onClick={()=>setBefore(undefined)}>回到最新</Button>}
            </Flex>
            {dialogue.turns.map(item=><FaInquiryResult key={selected+item.sequence} item={item} thread={selected}
              scope={data} exportable={data.can_export} transfer={data.can_operate && !busy?transfer:undefined} library={()=>open('library')} />)}
          </>}
        {sending && <Flex justify="center" gap={8}><Spin size="small" />正在查询台账…</Flex>}
      </div>
      {canAsk ? <div className={styles.composer}>
        <Input.TextArea value={draft} maxLength={INSIGHT_QUESTION_LIMIT} disabled={busy} variant="borderless"
          onChange={e=>setDraft(e.target.value)} placeholder={selected?'继续追问，例如「换成去年同期呢？」':data.stage === 'extraction' ? '输入问题，可指定日期或入库批号' : '输入问题，可指定日期、批号或罐号'}
          rows={2} onPressEnter={e=>{
            if(!e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault();void ask() }
          }} />
        <Flex align="center" justify="space-between" gap={6}>
          <Typography.Text type="secondary">Enter 发送　Shift + Enter 换行</Typography.Text>
          <Button type="primary" icon={<SendOutlined />} disabled={!draft.trim() || busy || !history.data} loading={sending} onClick={()=>void ask()}>发送</Button>
        </Flex>
      </div> : <div className={styles.sources}>{before?'返回最新问答后可继续提问':!data.can_operate?'当前账号仅可查阅个人记录':data.model_status!=='bound'?'绑定生产管理内部模型后可提问':'请选择可访问的对话'}</div>}
    </section>
    <Modal title="重命名对话" open={title!==undefined} onCancel={()=>setTitle(undefined)}
      okButtonProps={{disabled:!title?.trim()}} confirmLoading={busy} onOk={rename}>
      <Input aria-label="对话标题" maxLength={80} value={title} onChange={e=>setTitle(e.target.value)} onPressEnter={rename} />
    </Modal>
  </div>
}
