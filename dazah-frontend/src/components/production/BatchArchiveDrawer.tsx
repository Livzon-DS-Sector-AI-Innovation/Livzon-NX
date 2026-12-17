'use client'

import { useEffect, useRef, useState } from 'react'
import Link from 'next/link'
import { App, Button, Descriptions, Drawer, Empty, Flex, Form, Image, Input, Modal, Select, Spin, Table, Tabs, Tag, Typography } from 'antd'
import { confirmBatchArchive } from '@/actions/production'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { getUserErrorMessage } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Schemas = components['schemas']
const root = '/api/v1/production/batch-archives'
const headers = { 'X-Dazah-Page-Key': 'production:anomalies' }
const stageNames: Record<string, string> = { seed: '种子', fermentation: '发酵', both: '种子及发酵' }
const impactNames = { delayed: '延期', moved: '换罐', reduced: '减批', cancelled: '取消', none: '无影响' }
const display = (value: string | number | null | undefined) => value == null || value === '' ? '—' : value
const localTime = (value: string) => new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short',
}).format(new Date(value))

function impactText(item: Schemas['ImpactOut']) {
  const loss = item.loss_kg == null ? '损失待核对' : `损失 ${item.loss_kg} kg`
  return [impactNames[item.outcome], loss, item.note, item.confirmed_by].join(' · ')
}

function changeStatus(change: Schemas['ScheduleDailyChange']) {
  return change.restored ? '已恢复' : change.dismissed ? '不用处理' : change.explained ? '已说明' : '未补录原因'
}

function planText(time?: string | null, tank?: string | null) {
  return [time?.replace('T', ' '), tank].filter(Boolean).join(' ') || '—'
}

function archiveFields(content: Schemas['BatchContent']) {
  const { batch, photos, downtime } = content
  return {
    '实际罐号': batch.actual_tanks?.join('、') || '—',
    '实际进罐': display(batch.inoculated_at),
    '实际放罐': display(batch.dumped_at),
    '放罐产量（kg）': display(batch.yield_kg),
    '产量来源': display(batch.yield_source),
    '核对事项': display(batch.review_reason),
    '关联批号': batch.members.join('、') || '—',
    '飞书放罐日期': display(batch.source_date),
    '飞书产量（kg）': display(batch.source_kg),
    '排产安排': batch.events.map(item => [item.stage_label, item.batch_no, item.date, item.planned_time, item.tank_no].filter(Boolean).join(' ')).join('\n') || '—',
    '排产变动': batch.changes.map(item => [item.event_date, item.batch_no, item.stage_label, item.change_label,
      planText(item.old_at, item.tank_no), '→', planText(item.new_at, item.new_tank_no), changeStatus(item)].join(' ')).join('\n') || '—',
    '异常记录': batch.anomalies.map(item => [item.event_date, item.batch_no, item.stage_label, item.tank_no, item.anomaly_type_label, item.reason, item.remark, item.void_reason].filter(Boolean).join(' ')).join('\n') || '—',
    '质控原图': photos.map(item => `第 ${item.sheet_number} 页 V${item.version} · ${item.original_filename}`).join('\n') || '—',
    '设备停机': downtime.map(item => [item.equipment_name, localTime(item.started_at), item.ended_at ? localTime(item.ended_at) : '停机中', item.reason,
      ...(item.impacts ?? []).map(impactText)].join(' · ')).join('\n') || '—',
  }
}

async function responseError(response: Response, fallback: string) {
  const payload: { message?: string } | null = await response.json().catch(() => null)
  return new Error(payload?.message || fallback)
}

function PhotoViewer({ photo, onClose }: { photo: Schemas['ArchivePhoto']; onClose: () => void }) {
  const [source, setSource] = useState<string>()
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    let url: string | undefined
    const path = `/api/v1/production/ipc-photo-batches/${photo.batch_id}/photos/${photo.id}/image`
    void fetch(path, { headers: { 'X-Dazah-Page-Key': 'production:shift-log:shift-log-quality' }, signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw await responseError(response, '原图不可访问')
        const blob = await response.blob()
        if (controller.signal.aborted) return
        url = URL.createObjectURL(blob)
        setSource(url)
      })
      .catch(reason => { if (!controller.signal.aborted) setError(getUserErrorMessage(reason, '原图加载失败')) })
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url) }
  }, [photo])
  return <Modal open title={`质控原图 · 第 ${photo.sheet_number} 页 V${photo.version}`} onCancel={onClose} footer={null} width={960}>
    {error ? <Empty description={error} /> : source
      ? <Image src={source} alt={photo.original_filename} style={{ maxHeight: '70vh', objectFit: 'contain' }} />
      : <Spin />}
  </Modal>
}

export default function BatchArchiveDrawer({ product, batch, onClose }: { product: string; batch: string; onClose: () => void }) {
  const { canOperate, canExport } = usePagePermissions('production:anomalies')
  const { message } = App.useApp()
  const [form] = Form.useForm<{ reason?: string; missing_reason?: string }>()
  const [data, setData] = useState<Schemas['BatchArchive']>()
  const [version, setVersion] = useState<number>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [retry, setRetry] = useState(0)
  const [photo, setPhoto] = useState<Schemas['ArchivePhoto']>()
  const [comparison, setComparison] = useState<{ name: string; before: string | number; after: string | number }[]>()
  const [comparing, setComparing] = useState(false)
  const comparisonRequest = useRef<AbortController | null>(null)
  const params = new URLSearchParams({ product, batch_no: batch, ...(version ? { version: String(version) } : {}) }).toString()
  useEffect(() => {
    const controller = new AbortController()
    void fetch(root + '?' + params, { headers, signal: controller.signal }).then(async response => {
      if (!response.ok) throw await responseError(response, '批次档案加载失败')
      const result: { data: Schemas['BatchArchive'] } = await response.json()
      if (!controller.signal.aborted) { setData(result.data); setLoading(false); setError('') }
    }).catch(cause => {
      if (!controller.signal.aborted) { setError(getUserErrorMessage(cause, '批次档案加载失败')); setLoading(false) }
    })
    return () => {
      controller.abort()
      comparisonRequest.current?.abort()
    }
  }, [params, retry])
  const save = async () => {
    const values = await form.validateFields().catch(() => null)
    if (!data || !values) return
    setSaving(true)
    try {
      const result = await confirmBatchArchive({
        reason: values.reason ?? '', missing_reason: values.missing_reason ?? '',
        product, batch_no: batch, digest: data.digest, expected_version: data.versions[0]?.version ?? 0,
      })
      if (result.code !== 200 || !result.data) {
        message.error(getUserErrorMessage(result.message, '归档未完成', result.code))
        return
      }
      message.success(`批次档案 V${result.data.version} 已归档`)
      setData(result.data)
      setVersion(result.data.version ?? undefined)
      setConfirm(false)
    } catch (cause) { message.error(getUserErrorMessage(cause, '归档结果未确认，请刷新核对')) }
    finally { setSaving(false) }
  }
  const download = async () => {
    setExporting(true)
    try {
      const query = new URLSearchParams(params)
      if (data?.version) query.set('version', String(data.version))
      const response = await fetch(root + '/export?' + query, { headers })
      if (!response.ok) throw await responseError(response, 'PDF 导出失败')
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      const exportedVersion = data?.version ?? version
      link.download = `批次档案_${batch}_${exportedVersion ? 'V' + exportedVersion : '实时'}.pdf`
      link.click()
      globalThis.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (cause) { message.error(getUserErrorMessage(cause, 'PDF 导出失败')) }
    finally { setExporting(false) }
  }
  const comparePrevious = async () => {
    if (!data?.version || data.version < 2) return
    comparisonRequest.current?.abort()
    const controller = new AbortController()
    comparisonRequest.current = controller
    setComparing(true)
    try {
      const query = new URLSearchParams({ product, batch_no: batch, version: String(data.version - 1) })
      const response = await fetch(root + '?' + query, { headers, signal: controller.signal })
      if (!response.ok) throw await responseError(response, '上一版本加载失败')
      const previous: { data: Schemas['BatchArchive'] } = await response.json()
      if (controller.signal.aborted) return
      const before = archiveFields(previous.data.content)
      const after = archiveFields(data.content)
      setComparison(Object.entries(after).flatMap(([name, value]) => {
        const old = before[name as keyof typeof before]
        return old === value ? [] : [{ name, before: old, after: value }]
      }))
    } catch (cause) {
      if (!controller.signal.aborted) message.error(getUserErrorMessage(cause, '版本对比失败'))
    } finally {
      if (comparisonRequest.current === controller) setComparing(false)
    }
  }
  const current = data?.content.batch
  const displayedVersion = data?.version ?? version
  const saved = data?.versions.find(item => item.version === displayedVersion)
  const ready = !loading && !error && data && current
  return <Drawer open onClose={onClose} size="min(1120px, 100vw)" title={`生产批次电子档案 · ${batch}`} destroyOnHidden>
    {loading ? <Spin aria-label="正在加载批次档案" /> : error ? <Empty description={error}>
      <Button onClick={() => { setLoading(true); setRetry(value => value + 1) }}>重试</Button>
    </Empty> : ready && <Flex gap={16} vertical>
      <Flex align="center" gap={8} wrap>
        <Tag color={current.dumped_at ? 'success' : 'processing'}>{current.dumped_at ? '已放罐' : '待确认放罐'}</Tag>
        <Tag color={saved ? 'success' : 'default'}>{saved ? `归档 V${saved.version}` : '实时资料'}</Tag>
        <Select aria-label="档案版本" value={displayedVersion ?? 0} style={{ minWidth: 205 }} onChange={value => {
          if ((value || undefined) === version) return
          setLoading(true)
          setVersion(value || undefined)
        }}
          options={[{ value: 0, label: '实时资料' }, ...data.versions.map(item => ({ value: item.version, label: `V${item.version} · ${localTime(item.created_at)}` }))]} />
        <Button onClick={() => { setLoading(true); setRetry(value => value + 1) }}>刷新</Button>
        {canOperate && !displayedVersion && current.dumped_at && <Button type="primary" onClick={() => { form.resetFields(); setConfirm(true) }}>
          {data.versions.length ? '修订归档' : '确认归档'}
        </Button>}
        {canExport && <Button loading={exporting} onClick={() => void download()}>导出 PDF</Button>}
        {saved && saved.version > 1 && <Button loading={comparing} onClick={() => void comparePrevious()}>与上一版对比</Button>}
        {product === 'LV' && <Link href={'/production/batches/workshop/103/lovastatin?' + new URLSearchParams({ batch, compare: '1' })}>工艺参数对比</Link>}
      </Flex>
      <Descriptions size="small" bordered column={{ xs: 1, sm: 2, xl: 3 }} items={[
        { key: 'tank', label: '实际使用设备', children: current.actual_tanks?.join('、') || '—' },
        { key: 'in', label: '实际进罐', children: display(current.inoculated_at) },
        { key: 'out', label: '实际放罐', children: display(current.dumped_at) },
        { key: 'yield', label: current.members.length > 1 ? '合录产量（kg）' : '实际放罐产量（kg）', children: display(current.yield_kg) },
        { key: 'source', label: '产量来源', children: display(current.yield_source) },
        { key: 'pending', label: '待核对', children: data.missing.join('、') || '—' },
      ]} />
      <Tabs items={[
        { key: 'schedule', label: '排产与实绩', children: <Flex vertical gap={12}>
          {!!current.members.length && <Typography.Text>关联批号　{current.members.join('、')}</Typography.Text>}
          {current.review_reason && <Typography.Text type="warning">{current.review_reason}</Typography.Text>}
          <Table size="small" rowKey={r => [r.stage, r.batch_no, r.date, r.planned_time, r.tank_no].join('/')}
            pagination={false} dataSource={current.events} locale={{ emptyText: '暂无关联排产' }}
            columns={[{ title: '工段', dataIndex: 'stage_label' }, { title: '批号', dataIndex: 'batch_no' }, { title: '日期', dataIndex: 'date' }, { title: '计划时间', dataIndex: 'planned_time' }, { title: '计划罐号', dataIndex: 'tank_no' }]} />
          <Table size="small" rowKey="id" dataSource={current.changes} pagination={false} locale={{ emptyText: '暂无排产变动' }}
            columns={[{ title: '变动', render: (_, row) => [row.batch_no, row.stage_label, row.change_label].join(' · ') },
              { title: '原安排', render: (_, row) => planText(row.old_at, row.tank_no) },
              { title: '调整后', render: (_, row) => planText(row.new_at, row.new_tank_no) },
              { title: '处理状态', render: (_, row) => changeStatus(row) }]} />
        </Flex> },
        { key: 'photos', label: '质控与原图', children: <Table size="small" rowKey="id" dataSource={data.content.photos} pagination={false}
          locale={{ emptyText: '暂无可查看的质控原图' }}
          columns={[{ title: '页码', dataIndex: 'sheet_number' }, { title: '工段', render: (_, row) => stageNames[row.stage] ?? row.stage },
            { title: '版本', render: (_, row) => 'V' + row.version }, { title: '原图', render: (_, row) => <Button type="link" onClick={() => setPhoto(row)}>{row.original_filename}</Button> }]} /> },
        { key: 'events', label: '异常与设备', children: <Flex vertical gap={12}>
          <Table size="small" rowKey="id" dataSource={current.anomalies} pagination={false} locale={{ emptyText: '暂无异常记录' }}
            columns={[{ title: '异常类型', dataIndex: 'anomaly_type_label' }, { title: '发生日期', dataIndex: 'event_date' }, { title: '原因', dataIndex: 'reason' }]} />
          <Table size="small" rowKey="id" dataSource={data.content.downtime} pagination={false} locale={{ emptyText: '暂无可查看的设备停机记录' }}
            columns={[{ title: '设备', render: (_, row) => <Link href={'/equipment?' + new URLSearchParams({
              module: 'summary', downtime: row.id, month: new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date(row.started_at)).slice(0, 7) + '-01',
            })}>{row.equipment_name}</Link> }, { title: '停机时间', render: (_, row) => localTime(row.started_at) },
            { title: '恢复时间', render: (_, row) => row.ended_at ? localTime(row.ended_at) : '停机中' },
            { title: '停机原因', dataIndex: 'reason' },
            { title: '对本批影响', render: (_, row) => (row.impacts ?? []).map(impactText).join('、') }]} />
        </Flex> },
        { key: 'versions', label: '归档版本', children: <Table size="small" rowKey="version" dataSource={data.versions} pagination={false}
          locale={{ emptyText: '尚未归档' }}
          columns={[{ title: '版本', render: (_, row) => <Button type="link" disabled={row.version === displayedVersion} onClick={() => { setLoading(true); setVersion(row.version) }}>V{row.version}</Button> },
            { title: '归档时间', render: (_, row) => localTime(row.created_at) }, { title: '操作人', dataIndex: 'author' },
            { title: '原因', dataIndex: 'reason' }, { title: '缺项说明', dataIndex: 'missing_reason' }]} /> },
      ]} />
    </Flex>}
    {photo && <PhotoViewer photo={photo} onClose={() => setPhoto(undefined)} />}
    {comparison && <Modal open title={`批次档案版本对比 · ${batch}`} onCancel={() => setComparison(undefined)} footer={null} width={900}>
      <Table rowKey="name" size="small" pagination={false} dataSource={comparison} locale={{ emptyText: '可见字段无变化' }}
        columns={[{ title: '字段', dataIndex: 'name' },
          { title: '上一版', render: (_, row) => <Typography.Text style={{ whiteSpace: 'pre-line' }}>{row.before}</Typography.Text> },
          { title: '当前版', render: (_, row) => <Typography.Text style={{ whiteSpace: 'pre-line' }}>{row.after}</Typography.Text> }]} />
    </Modal>}
    <Modal open={confirm} title={`归档确认 · ${batch}`} onCancel={() => setConfirm(false)} onOk={save}
      okText="保存归档版本" confirmLoading={saving} cancelButtonProps={{ disabled: saving }}
      mask={{ closable: !saving }} closable={!saving} keyboard={!saving}>
      <Form form={form} layout="vertical">
        {!!data?.versions.length && <Form.Item name="reason" label="修订原因" rules={[{ required: true, whitespace: true }]}>
          <Input.TextArea maxLength={500} />
        </Form.Item>}
        {!!data?.missing.length && <Form.Item name="missing_reason" label={'缺项说明 · ' + data.missing.join('、')}
          rules={[{ required: true, whitespace: true }]}><Input.TextArea maxLength={500} /></Form.Item>}
        <Typography.Text>本次会保存当前批次资料和关联记录的版本。</Typography.Text>
      </Form>
    </Modal>
  </Drawer>
}
