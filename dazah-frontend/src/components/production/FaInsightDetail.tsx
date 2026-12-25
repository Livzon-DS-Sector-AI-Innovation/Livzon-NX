'use client'

import { insightKey, insightLabel, insightPath } from '@/lib/production-workbench'
import { useState } from 'react'
import { App, Button, Collapse, Descriptions, Divider, Flex, Input, Modal, Radio, Space, Tag, Typography, theme } from 'antd'
import { BulbOutlined, DownloadOutlined, EditOutlined, MessageOutlined } from '@ant-design/icons'
import { analyzeFaInsight, approveFaInsight, reviewFaInsight } from '@/actions/production-insights'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { INSIGHTS_PAGE_KEY, INSIGHT_QUESTION_LIMIT } from '@/lib/production-workbench'
import type { components } from '@/types/generated/schema'
import ThemedSeriesChart from '@/components/shared/ThemedSeriesChart'
import ProductionConfirmButton from './ProductionConfirmButton'

type Schema = components['schemas']
type Props = {
  data: Schema['Workbench']
  item: Schema['Insight']
  busy: boolean
  setBusy: (value: boolean) => void
  isCurrent: boolean
  onChange: (tab: 'current' | 'history' | 'library', digest: string) => void
  refresh: () => Promise<void>
}

const outcomes: Schema['Review']['outcome'][] = ['确认异常','数据填报错误','正常生产波动','暂时无法确认','误报']
const formatKg = (value: number) => value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })

function Evidence({ signal }: { signal: Schema['Signal'] }) {
  const { token } = theme.useToken()
  const points = signal.points ?? []
  const value = points[0]?.kg
  return <>
    {points.length > 1 && <ThemedSeriesChart style={{ height: 205, width: '100%' }} option={{
      animation: false, grid: { top: 36, left: 10, right: 15, bottom: 12, containLabel: true },
      tooltip: { trigger: 'axis', renderMode: 'richText' },
      xAxis: { type: 'category', data: points.map(p => p.day.slice(5) + '\n' + p.batch), axisLabel: { hideOverlap: true } },
      yAxis: { type: 'value', scale: true, name: 'kg', splitNumber: 3 },
      series: [{ name: '登记产量（kg）', type: 'line', symbolSize: 7, data: points.map(p => p.kg),
        label: { show: true, formatter: ({value}: {value: number}) => formatKg(value) }, labelLayout: { hideOverlap: true },
        itemStyle: { color: token.colorPrimary }, areaStyle: { opacity: 0.06 } }],
    }} />}
    {points.length === 1 && value != null && <Descriptions size="small" column={{ xs: 1, sm: 2 }} items={[
      { key: 'kg', label: '登记产量', children: formatKg(value) + ' kg' },
      { key: 'baseline', label: '参考中位数', children: signal.baseline == null ? '可比记录不足' : formatKg(signal.baseline) + ' kg' },
    ]} />}
    <div>
      <Typography.Text strong>核查依据</Typography.Text>
      <ol style={{ margin: '6px 0 0', paddingInlineStart: 22, color: token.colorTextSecondary, lineHeight: 1.9 }}>
        {signal.evidence.map((v,i) => <li key={i}>{v}</li>)}
      </ol>
    </div>
  </>
}

function Assessment({ finding }: { finding: Schema['Finding'] }) {
  return <div>
    <Typography.Paragraph style={{ margin: '6px 0' }}>{finding.assessment}</Typography.Paragraph>
    <Typography.Text strong>建议核查　</Typography.Text>{finding.check}
    <div><Typography.Text type="secondary">引用依据　{finding.citations.map(i => '['+i+']').join(' ')}</Typography.Text></div>
  </div>
}

export default function FaInsightDetail({ data, item, isCurrent, onChange, busy, setBusy, refresh }: Props) {
  const { token } = theme.useToken()
  const { message } = App.useApp()
  const signal = item.signal
  const ref = { digest: item.digest, revision: item.revision }
  const canAnalyze = data.can_operate && data.model_status === 'bound'
  const [asking,setAsking] = useState(false)
  const [question,setQuestion] = useState('')
  const [reply,setReply] = useState<{ question: string; finding: Schema['Finding'] }>()
  const [editing,setEditing] = useState(false)
  const [outcome,setOutcome] = useState<Schema['Review']['outcome']>('暂时无法确认')
  const [reason,setReason] = useState('')
  const [action,setAction] = useState('')
  const [confirming,setConfirming] = useState(false)
  const [loading,setLoading] = useState('')
  const related = data.library.filter(peer => peer.digest !== item.digest &&
    peer.signal.kind === signal.kind && peer.signal.source === signal.source)

  async function run(label: string, task: () => Promise<void>) {
    if (busy) return false
    setBusy(true)
    setLoading(label)
    try {
      await task()
      return true
    } catch (error) {
      message.error(getActionErrorMessage(error, label))
      return false
    } finally {
      setBusy(false)
      setLoading('')
    }
  }

  function analyze(followUp = false) {
    const text = followUp ? question.trim() : ''
    if (!canAnalyze || (followUp && (!item.analysis || !text))) return
    return run('AI 分析', async () => {
      const result = unwrapServerActionResult(await analyzeFaInsight({ ...ref, question: text }, insightKey(data)))
      if (text) {
        setReply({ question: text, finding: result.finding })
        setQuestion('')
      } else { await refresh(); message.success('分析结果已保存') }
    })
  }

  function review() {
    if (!reason.trim() || (outcome !== '暂时无法确认' && !action.trim())) {
      message.warning('请填写核实情况和处理结果，待补查时处理结果可留空')
      return
    }
    if (!confirming) { setConfirming(true); return }
    void run('保存核查', async () => {
      unwrapServerActionResult(await reviewFaInsight({ ...ref, review: { outcome, reason, action } }, insightKey(data)))
      message.success('核查已保存')
      setEditing(false)
      onChange('history', item.digest)
    })
  }

  async function approve() {
    return run('复核入库', async () => {
      unwrapServerActionResult(await approveFaInsight(ref, insightKey(data)))
      message.success('已加入当前工段生产经验库')
      onChange('library', item.digest)
    })
  }

  async function download() {
    await run('导出分析记录', async () => {
      const search = new URLSearchParams({ digest: item.digest, revision: String(item.revision) })
      const response = await fetch(insightPath(insightKey(data)) + '/export?' + search, {
        cache: 'no-store', headers: { 'X-Dazah-Page-Key': INSIGHTS_PAGE_KEY },
      })
      if (!response.ok || !response.headers.get('content-type')?.includes('spreadsheetml')) {
        message.error(response.status === 403 ? '无权导出该记录' : '导出失败，请刷新后重试')
        return
      }
      const link = document.createElement('a')
      link.href = URL.createObjectURL(await response.blob())
      link.download = data.product + '-' + data.stage + '-' + signal.target + '-' + signal.day + '.xlsx'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    })
  }

  return <Flex vertical gap={16}>
    <Flex justify="space-between" align="center" gap={8} wrap>
      <div>
        <Typography.Title level={5} style={{ margin: 0 }}>{signal.target} · {signal.title}</Typography.Title>
        <Typography.Text type="secondary">{signal.day}　·　{signal.kind}</Typography.Text>
      </div>
      {item.revision > 0 && data.can_export && <Button icon={<DownloadOutlined />} disabled={busy} onClick={() => void download()}>导出</Button>}
    </Flex>
    <Evidence signal={signal} />
    {(item.reviews ?? []).map((r,i) => <div key={i} style={{ padding: 14, background: token.colorFillQuaternary, borderRadius: token.borderRadiusLG }}>
      <Space wrap><Tag color="blue">{r.outcome}</Tag><Typography.Text type="secondary">{r.author}　{r.at.slice(0,16).replace('T',' ')}</Typography.Text></Space>
      <div style={{marginTop: 8}}>核实情况　{r.reason}</div>
      {r.action && <div>处理结果　{r.action}</div>}
    </div>)}
    {item.approver && <Typography.Text type="success">{item.approver} 已复核入库　{item.approved_at?.slice(0,16).replace('T',' ')}</Typography.Text>}
    {(isCurrent || item.analysis) && <div>
      <Flex justify="space-between" align="center" gap={8} wrap>
        <Typography.Text strong style={{ color: token.colorPrimary }}><BulbOutlined /> AI 分析</Typography.Text>
        {item.analyzed_at && <Typography.Text type="secondary">{item.analyzed_at.slice(0,16).replace('T',' ')}　·　辅助判断</Typography.Text>}
      </Flex>
      {item.analysis ? <Assessment finding={item.analysis} /> :
        <Typography.Text type="secondary">{!data.can_operate ? '尚未生成分析，当前账号仅可查看。' : canAnalyze ?
          '内部模型按当前事项的批号、罐号、日期和产量原值分析，参考已复核的同类结论。' :
          'AI 分析已暂停，可继续填写核查结果。请联系系统管理员检查生产智能分析模型绑定。'}</Typography.Text>}
    </div>}
    <Collapse size="small" items={[{ key: 'related', label: '同类案例（本页经验库）', children: related.length ?
      related.map(peer => <p key={peer.digest}><Button type="link" onClick={() => onChange('library',peer.digest)}>{peer.signal.target}</Button>
        {peer.reviews?.at(-1)?.action}</p>) : <Typography.Text type="secondary">暂无同类已复核记录</Typography.Text> }]} />
    <Divider style={{margin:0}} />
    <Flex gap={10} wrap justify="space-between">
      {item.analysis && data.can_operate && <Button disabled={busy || !canAnalyze} icon={<MessageOutlined />} onClick={() => setAsking(!asking)}>{asking ? '收起追问' : '继续追问'}</Button>}
      {!item.analysis && isCurrent && data.can_operate && <Button icon={<BulbOutlined />} loading={loading==='AI 分析'} disabled={busy || !canAnalyze} onClick={() => void analyze()}>生成 AI 分析</Button>}
      {isCurrent && data.can_operate && <Button type="primary" icon={<EditOutlined />} disabled={busy} onClick={() => setEditing(true)}>{item.state === 'pending' ? '补充核查' : '填写核查结果'}</Button>}
      {item.state === 'review' && (data.can_approve ? <ProductionConfirmButton type="primary" title="复核并加入生产经验库？"
        description={'将 ' + signal.target + ' 的核查结果收录到当前产品和工段的经验库。'} onConfirm={approve} disabled={busy}>复核入库</ProductionConfirmButton> : <Tag>等待复核</Tag>)}
    </Flex>
    {asking && canAnalyze && <Flex vertical gap={10}>
      {reply && <div aria-live="polite" style={{ overflowWrap: 'anywhere' }}>
        <Typography.Text strong>{reply.question}</Typography.Text>
        <Assessment finding={reply.finding} />
      </div>}
      <Flex wrap gap={8}>
        {['核对依据？', '下一步查哪些单据？', '同类案例有什么参考价值？'].map(label =>
          <Button key={label} size="small" disabled={busy} onClick={() => setQuestion(label)}>{label}</Button>
        )}
      </Flex>
      <Input.TextArea autoFocus aria-label="追问内容" value={question} disabled={busy}
        rows={3} maxLength={INSIGHT_QUESTION_LIMIT} showCount
        placeholder="直接输入问题，或点上方快捷问题后修改"
        onChange={event => setQuestion(event.target.value)} />
      <Flex align="center" justify="space-between" wrap gap={10} style={{ marginTop: 12 }}>
        <Typography.Text type="secondary" style={{ fontSize: token.fontSizeSM, flex: '1 1 220px' }}>
          追问原文和当前事项数据将发送至集团内部模型。请勿输入个人信息或密钥。
        </Typography.Text>
        <Button type="primary" disabled={busy || !question.trim()} loading={loading === 'AI 分析'}
          onClick={() => void analyze(true)}>提交追问</Button>
      </Flex>
    </Flex>}
    <Modal open={editing} title={signal.target + (confirming ? ' · 确认保存核查？' : ' · 填写核查结果')}
      onOk={review} onCancel={() => { if (!busy) {setEditing(false);setConfirming(false)} }}
      okText={confirming ? '确认保存' : '下一步'} confirmLoading={busy}>
      {confirming ? <Flex vertical gap={12}>
        <strong>{insightLabel(data)} · {data.product} · {outcome}</strong>
        <div>核实情况　{reason}</div><div>处理结果　{action || '待补查'}</div>
        <Typography.Text type="secondary">{outcome==='暂时无法确认' ? '保留待补查事项。' : ['确认异常','数据填报错误'].includes(outcome) ? '提交后等待复核入库。' : '提交后本项核查结束。'}原始台账保持不变。</Typography.Text>
        <Button disabled={busy} onClick={() => setConfirming(false)}>返回修改</Button>
      </Flex> : <Flex vertical gap={14}>
        <Radio.Group options={outcomes} value={outcome} onChange={e => setOutcome(e.target.value)} />
        <label>核实情况<Input.TextArea value={reason} onChange={e=>setReason(e.target.value)} rows={3} maxLength={500} showCount /></label>
        <label>处理措施及结果{outcome==='暂时无法确认' && '（选填）'}<Input.TextArea value={action} onChange={e=>setAction(e.target.value)} rows={3} maxLength={500} showCount /></label>
      </Flex>}
    </Modal>
  </Flex>
}
