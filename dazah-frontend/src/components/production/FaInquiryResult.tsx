'use client'

import { useState } from 'react'
import { App, Button, Collapse, Flex, Select, Table, Tag, Typography, theme } from 'antd'
import { CopyOutlined, DownloadOutlined, LinkOutlined } from '@ant-design/icons'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import { insightKey, insightPath, type InsightScope, INSIGHTS_PAGE_KEY } from '@/lib/production-workbench'
import type { components } from '@/types/generated/schema'
import ProductionConfirmButton from './ProductionConfirmButton'
import styles from './FaInquiry.module.css'

type S = components['schemas']
type Result = S['InquiryTable']
type Row = S['InquiryRow']
type Plan = S['InquiryPlan']
type Props = {
  scope?: InsightScope
  item: S['InquiryItem']
  thread: string
  exportable: boolean
  transfer?: (sequence: number, batch: string) => Promise<boolean>
  library: () => void
}

const kg = (value?: number | null) => value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: 6 })
const defaultScope: InsightScope = { workshop:'103', product:'FA',stage:'fermentation' }
function sourceLink({product, workshop}: InsightScope, key: Result['source'], row?: Row) {
  const history = '/production/anomalies?product='+product+'&all=1'
  const root = '/production/batches/workshop/'
  const batch = row?.batch ? '&batch=' + encodeURIComponent(row.batch) : ''
  switch (key) {
    case 'photo': return '/production/shift-log/quality'
    case 'daily': return '/production/daily-report?product='+product + (row?.day ? '&day=' + row.day : '')
    case 'equipment': return '/equipment?module=summary'
    case 'schedule': return '/production/scheduling?product='+product
    case 'flow':
    case 'inbound': return '/production?product=FL'
    case 'extract_plan':
    case 'reported': return '/production/plan'
    case 'finished': return '/warehouse/product/inbound-ledger'
    case 'confirmed':
    case 'unconfirmed': return '/warehouse/product/inbound-detail'
    case 'receipts': return root + (product==='FA'?'203':product==='DR'?'201-3/crude-extraction':'201-2/crude-extraction')
    case 'statin':
    case 'ledger':
    case 'fa450':
      if(product==='FA') return root+'103/phenylalanine'+(batch?'?'+batch.slice(1):'')
      if(product==='MV'||product==='LV') return root+'103/lovastatin?product='+product+batch
      if(workshop==='unassigned') return history+batch
      return root+workshop+'?product='+product+batch
    case 'archive': return history + batch + (batch ? '&archive=1' : '')
    default: return history + batch
  }
}

function Detail({ scope=defaultScope, table, plan, item, transfer, library }: Props & { table: Result; plan: Plan }) {
  const { token } = theme.useToken()
  const numbers = table.stats.total != null
  const isOutput = table.source === 'output'
  const aggregate = ['extract_plan', 'reported', 'finished'].includes(table.source)
  const warehouse = ['finished', 'confirmed', 'unconfirmed', 'inbound'].includes(table.source)
  const quantity = table.source === 'receipts' ? '产品量' : warehouse ? '入库量' :
    table.source === 'extract_plan' ? '计划量' : table.source === 'reported' ? '实际完成量' : '产量'
  const [metric, setMetric] = useState<Plan['metric']>(numbers ? plan.metric : 'count')
  const chart = table.groups.map(group => metric === 'count' ? group.count : metric === 'average' ? group.average : group.total)
  const byCategory = plan.group === 'tank' || plan.group === 'type' || plan.order !== 'recent'
  const evidence = table.rows.map((r,i) => ({ ...r, key: i }))
  const truncated = table.stats.count > table.rows.length || table.group_count > table.groups.length
  return <div className={styles.detail}>
    <Flex justify="space-between" align="center" wrap gap={8}>
      <Typography.Text strong>{table.comparison && '对比期 · '}{table.name}　{table.stats.label}</Typography.Text>
      {table.source === 'experience'
        ? <Button type="link" size="small" onClick={library}>生产经验库</Button>
        : <Button type="link" size="small" icon={<LinkOutlined />} target="_blank" rel="noreferrer"
            href={sourceLink(scope,table.source, table.rows.length === 1 ? table.rows[0] : undefined)}>查看来源</Button>}
    </Flex>
    <Typography.Text type="secondary">{table.note}</Typography.Text>
    {chart.length > 1 && <>
      {numbers && <Flex justify="end"><Select size="small" aria-label="图表指标" value={metric} onChange={setMetric}
        options={[{value:'sum',label:'合计 (kg)'},{value:'average',label:'均值 (kg)'},{value:'count',label:'记录数'}]} /></Flex>}
      <ThemedSeriesChart style={{ width: '100%', height: 220 }} option={{
        animation: false, tooltip: { trigger: 'axis', renderMode: 'richText' },
        grid: { left: 12, right: 14, top: 30, bottom: chart.length > 15 ? 48 : 12, containLabel: true },
        xAxis: { type: 'category', data: table.groups.map(g => g.label), axisLabel: { hideOverlap: true } },
        yAxis: { type: 'value', name: metric === 'count' ? '条' : 'kg', scale: !byCategory, splitNumber: 3 },
        dataZoom: chart.length > 15 ? [{type:'slider', height:18, bottom:8, start:0, end:100}] : [],
        series: [{ type: byCategory ? 'bar' : 'line', data: chart, symbolSize: 6, barMaxWidth: 36,
          itemStyle: { color: table.comparison ? token.colorInfo : token.colorPrimary } }],
      }} />
    </>}
    {truncated && <Typography.Text type="secondary">合计按全部匹配结果计算。此快照展示 {table.rows.length}/{table.stats.count} 条明细，{table.groups.length}/{table.group_count} 个分组，可缩小范围继续查询。</Typography.Text>}
    {evidence.length > 0 && <Collapse size="small" defaultActiveKey={evidence.length <= 5 ? ['detail'] : []}
      items={[{ key:'detail', label:'查看明细（' + evidence.length + ' 条）', children:
        <Table size="small" dataSource={evidence} scroll={{ x: 650 }} pagination={evidence.length > 8 ? {pageSize:8,showSizeChanger:false,simple:true} : false}
          columns={[
            { title:'日期',dataIndex:'day',render:(day:string) => day || '—' },
            ...(aggregate ? [] : [{ title:'批号',dataIndex:'batch',render:(batch:string,row:Row) =>
              batch && ['archive','anomaly','changes','output','missing','ledger','fa450','statin','receipts'].includes(table.source)
                ? <a href={sourceLink(scope,table.source,row)} target="_blank" rel="noreferrer">{batch}</a> : batch || '—' }]),
            ...(aggregate || warehouse ? [] : [{ title:'罐号',dataIndex:'tank',render:(s:string)=>s || '—' }]),
            { title:'类型',dataIndex:'kind' },
            ...(numbers ? [{ title:quantity + ' (kg)',dataIndex:'kg',render:(v:number|null)=>kg(v) }] : []),
            ...(evidence.some(row=>row.detail) ? [{ title:'说明',dataIndex:'detail',render:(s:string)=>s || '—' }] : []),
            ...(isOutput && transfer ? [{ title:'操作', key:'review', render:(_:unknown,row:Row) => row.day &&
              <ProductionConfirmButton size="small" type="link" title="转入人工核查"
                description={'将 ' + row.batch + ' 的放罐日期和登记产量共享到本车间的待核查列表。个人对话仍仅自己可见。'}
                onConfirm={()=>transfer(item.sequence,row.batch)}>转核查</ProductionConfirmButton> }] : []),
          ]} />
      }]} />}
  </div>
}

export default function FaInquiryResult(props: Props) {
  const { item, thread, exportable, scope=defaultScope } = props
  const { answer, sequence } = item
  const { plan } = answer
  const { message } = App.useApp()
  const conditions = [...plan.batches ?? [],...plan.tanks ?? [],
    plan.stage && {seed:'种子',seed2:'二级种子',ferment:'发酵',turn:'倒罐',dump:'放罐'}[plan.stage],
    plan.latest && ({ recent:'最近',highest:'最高',lowest:'最低' }[plan.order] + plan.latest + ' 条'),
    '按' + ({day:'日',month:'月',year:'年',batch:'批号',tank:'罐号',type:'类型'}[plan.group]) + '分组',
  ].filter(Boolean).join(' · ')
  async function download() {
    try {
      const response = await fetch(insightPath(insightKey(scope))+'/dialogues/' + thread + '/export?sequence=' + sequence, {
        cache:'no-store',headers:{'X-Dazah-Page-Key':INSIGHTS_PAGE_KEY},
      })
      if (!response.ok || !response.headers.get('content-type')?.includes('spreadsheetml')) throw new Error()
      const link=document.createElement('a')
      link.href=URL.createObjectURL(await response.blob())
      link.download=scope.product+'-'+scope.stage+'-问数-' + sequence + '.xlsx'
      link.click()
      setTimeout(()=>URL.revokeObjectURL(link.href),1000)
    } catch { message.error('无法导出，请检查权限后再试') }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText([conditions,answer.summary,answer.interpretation,
        ...answer.tables.map(t=>t.name + ' ' + t.stats.label)].join('\n'))
      message.success('已复制回答')
    } catch { message.error('复制失败，请手动选择文字复制') }
  }
  return <article className={styles.turn}>
    <div className={styles.question}>{item.question}</div>
    <Flex gap={8} wrap align="center">
      <Tag color="purple">{plan.report ? '问数报告' : '台账统计'}</Tag>
      <Typography.Text type="secondary">{conditions}　{new Date(item.created_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})}</Typography.Text>
    </Flex>
    <div className={styles.summary}>{answer.summary}</div>
    {answer.interpretation && <div className={styles.text}><Typography.Text strong>AI 解读　</Typography.Text>{answer.interpretation}</div>}
    {answer.tables.map(table=><Detail {...props} key={table.source+String(table.comparison)} table={table} plan={plan} />)}
    <Flex gap={8} wrap>
      <Button size="small" type="text" icon={<CopyOutlined />} onClick={copy}>复制回答</Button>
      {exportable && <Button size="small" type="text" icon={<DownloadOutlined />} onClick={download}>导出 Excel</Button>}
    </Flex>
  </article>
}
