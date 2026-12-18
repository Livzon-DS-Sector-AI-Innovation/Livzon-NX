'use client'

import { useViewState, useSaveField, view } from '@/components/shared/PageViewState'
import { useEffect, useState } from 'react'
import Link from 'next/link'
import dayjs, { type Dayjs } from 'dayjs'
import { App, Button, DatePicker, Descriptions, Drawer, Empty, Flex, Form, Input, InputNumber, Modal, Select, Statistic, Table, Tag, Typography } from 'antd'
import { confirmDowntimeImpact, createDowntime, updateDowntime } from '@/actions/downtime'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { getUserErrorMessage } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'
import type { WorkshopSummary } from '@/types/equipment-workshops'

type Schemas = components['schemas']
type EventRow = Schemas['DowntimeOut']
type Impact = Schemas['ImpactOut']
type Equipment = Schemas['DowntimeEquipment']
export type RepairSeed = { id: string; workshop_code: string; equipment_text?: string | null; fault_desc?: string | null }

const root = '/api/v1/equipment/repair/downtime'
const outcomeLabels = { delayed: '延期', moved: '换罐', reduced: '减批', cancelled: '取消', none: '无影响' }
const productLabels = { FA: 'L-苯丙氨酸', LV: '洛伐他汀', MV: '美伐他汀', MC: '霉酚酸', DR: '多拉菌素', LN: '盐酸林可霉素', TY: 'L-色氨酸' }
const dateTime = (value?: string | null) => value ? new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
}).format(new Date(value)) : '—'

async function read<T>(suffix: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(root + suffix, { headers: { 'X-Dazah-Page-Key': 'equipment:summary' }, signal })
  const result: { data?: T; message?: string } = await response.json()
  if (!response.ok || result.data == null) throw new Error(result.message || '停机记录加载失败')
  return result.data
}

type EventForm = { workshop: string; equipment_id: string; started_at: Dayjs; ended_at?: Dayjs | null; reason: string }

function EventEditor({ workshops, seed, row, onClose, onSaved }: {
  workshops: readonly WorkshopSummary[]; seed?: RepairSeed; row?: EventRow; onClose: () => void; onSaved: (row: EventRow) => void
}) {
  const [form] = Form.useForm<EventForm>()
  const { message } = App.useApp()
  const workshop = Form.useWatch('workshop', form)
  const [search, setSearch] = useState(seed?.equipment_text ?? '')
  const [options, setOptions] = useState<Equipment[]>([])
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    if (!workshop || row) return
    const controller = new AbortController()
    const timer = globalThis.setTimeout(() => {
      setLoading(true)
      void read<Equipment[]>('/equipment?' + new URLSearchParams({ workshop, keyword: search }), controller.signal)
        .then(setOptions).catch(error => { if (!controller.signal.aborted) message.error(getUserErrorMessage(error, '设备搜索失败')) })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 180)
    return () => { globalThis.clearTimeout(timer); controller.abort() }
  }, [workshop, search, row, message])
  const save = async () => {
    const values = await form.validateFields().catch(() => null)
    if (!values) return
    setBusy(true)
    try {
      const input = { started_at: values.started_at.toISOString(), ended_at: values.ended_at?.toISOString() ?? null, reason: values.reason }
      const result = row ? await updateDowntime(row.id, { ...input, expected_revision: row.revision })
        : await createDowntime({ ...input, equipment_id: values.equipment_id, repair_id: seed?.id })
      if (!result.ok) { message.error(result.message); return }
      message.success(row ? '停机记录已更新' : '停机已登记')
      onSaved(result.data)
    } catch (error) { message.error(getUserErrorMessage(error, '未能确认停机记录保存结果')) }
    finally { setBusy(false) }
  }
  return <Modal open title={row ? '更新停机记录' : '登记设备停机'} onCancel={onClose} onOk={save}
    okText="保存停机记录" confirmLoading={busy} cancelButtonProps={{ disabled: busy }}
    mask={{ closable: !busy }} closable={!busy} keyboard={!busy}>
    <Form layout="vertical" form={form} initialValues={{
      workshop: row?.workshop_code ?? seed?.workshop_code, equipment_id: row?.equipment_id,
      started_at: row ? dayjs(row.started_at) : undefined, ended_at: row?.ended_at ? dayjs(row.ended_at) : undefined,
      reason: row?.reason ?? seed?.fault_desc ?? '',
    }}>
      <Form.Item label="车间" name="workshop" rules={[{ required: true }]}>
        <Select disabled={!!row || !!seed} onChange={() => { form.setFieldValue('equipment_id', undefined); setOptions([]); setSearch('') }}
          options={workshops.map(item => ({ label: item.name, value: item.code }))} />
      </Form.Item>
      <Form.Item label="设备" name="equipment_id" rules={[{ required: true }]}>
        <Select showSearch filterOption={false} loading={loading} disabled={!!row || !workshop}
          placeholder="输入设备名称或编号" onSearch={setSearch}
          options={row ? [{ value: row.equipment_id, label: row.equipment_name }]
            : options.map(item => ({ value: item.id, label: item.equipment_no + ' · ' + item.name }))} />
      </Form.Item>
      <Flex gap={12} wrap>
        <Form.Item label="实际停机时间" name="started_at" style={{ flex: '1 1 210px' }} rules={[
          { required: true, message: '请选择实际停机时间' },
          { validator: async (_, start?: Dayjs | null) => {
            if (start?.isAfter(dayjs())) throw new Error('停机时间不能晚于当前时间')
          } },
        ]}>
          <DatePicker showTime format="YYYY-MM-DD HH:mm" style={{ width: '100%' }} />
        </Form.Item>
        <Form.Item label="实际恢复生产时间" name="ended_at" dependencies={['started_at']} style={{ flex: '1 1 210px' }}
          rules={[{ validator: async (_, end?: Dayjs | null) => {
            if (!end) return
            if (end.isAfter(dayjs())) throw new Error('恢复时间不能晚于当前时间，尚未恢复请留空')
            const start = form.getFieldValue('started_at')
            if (start && !end.isAfter(start)) throw new Error('恢复时间必须晚于停机时间')
          } }]}>
          <DatePicker showTime format="YYYY-MM-DD HH:mm" placeholder="尚未恢复请留空" style={{ width: '100%' }} />
        </Form.Item>
      </Flex>
      <Form.Item label="停机原因" name="reason" rules={[{ required: true, whitespace: true }]}>
        <Input.TextArea rows={3} maxLength={500} />
      </Form.Item>
    </Form>
  </Modal>
}

function ImpactEditor({ event, onClose, onSaved }: {
  event: EventRow; onClose: () => void; onSaved: () => void
}) {
  const [form] = Form.useForm<Schemas['ImpactConfirmation']>()
  const outcome = Form.useWatch('outcome', form)
  const [selection, setSelection] = useState<string>()
  const [candidates, setCandidates] = useState<Schemas['BatchCandidate'][]>([])
  const [busy, setBusy] = useState(false)
  const { message } = App.useApp()
  useEffect(() => {
    const controller = new AbortController()
    void read<Schemas['BatchCandidate'][]>(`/${event.id}/candidates`, controller.signal)
      .then(setCandidates).catch(error => { if (!controller.signal.aborted) message.error(getUserErrorMessage(error, '候选批次加载失败')) })
    return () => controller.abort()
  }, [event.id, message])
  const save = async () => {
    const values = await form.validateFields().catch(() => null)
    if (!values) return
    setBusy(true)
    try {
      const result = await confirmDowntimeImpact(event.id, { ...values, loss_kg: values.outcome === 'none' ? 0 : values.loss_kg, expected_revision: event.revision })
      if (!result.ok) { message.error(result.message); return }
      message.success('生产影响已确认')
      onSaved()
    } catch (error) { message.error(getUserErrorMessage(error, '未能确认保存结果')) }
    finally { setBusy(false) }
  }
  const loadImpact = (product: string, batch: string) => {
    const existing = event.impacts?.find(item => item.product === product && item.batch_no === batch.trim().toUpperCase())
    form.setFieldsValue({ outcome: existing?.outcome, note: existing?.note ?? '', loss_kg: existing?.loss_kg ?? null })
  }
  const sources = [...new Map([...candidates, ...(event.impacts ?? [])].map(item => [item.product + '/' + item.batch_no, item])).values()]
  return <Modal open title={`确认生产影响 · ${event.equipment_name}`} onCancel={onClose} onOk={save}
    okText="确认该批影响" confirmLoading={busy} cancelButtonProps={{ disabled: busy }}
    mask={{ closable: !busy }} closable={!busy} keyboard={!busy}>
    <Form form={form} layout="vertical" onValuesChange={changed => {
      if ('batch_no' in changed || 'product' in changed) {
        setSelection(undefined)
        loadImpact(form.getFieldValue('product'), form.getFieldValue('batch_no') ?? '')
      } else if (changed.outcome === 'none') {
        form.setFieldValue('loss_kg', null)
      }
    }}>
      <Form.Item label="已有记录及候选批次">
        <Select value={selection} placeholder="选择候选，或在下方填写完整批号"
          options={sources.map(item => ({
            value: item.product + '/' + item.batch_no,
            label: item.batch_no + ('match' in item ? item.match === 'actual' ? ' · 实际时间重叠' : ' · 待核对' : ' · 已确认'),
          }))}
          onSelect={(key: string) => {
            const split = key.indexOf('/')
            const product = key.slice(0, split)
            const batch = key.slice(split + 1)
            setSelection(key)
            form.setFieldsValue({ product, batch_no: batch })
            loadImpact(product, batch)
          }} />
      </Form.Item>
      <Flex wrap gap={12}>
        <Form.Item label="产品" name="product" rules={[{ required: true }]}>
          <Select style={{ width: 150 }} options={Object.entries(productLabels).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item label="完整批号" name="batch_no" rules={[{ required: true, whitespace: true }]}><Input maxLength={64} /></Form.Item>
      </Flex>
      <Form.Item label="影响类型" name="outcome" rules={[{ required: true }]}>
        <Select options={Object.entries(outcomeLabels).map(([value, label]) => ({ value, label }))} />
      </Form.Item>
      <Form.Item label="确认放罐损失（kg）" name="loss_kg">
        <InputNumber min={0} precision={3} disabled={outcome === 'none'} placeholder="待核对可暂空" style={{ width: '100%' }} />
      </Form.Item>
      <Form.Item label="处理结果和损失依据" name="note" rules={[{ required: true, whitespace: true }]}>
        <Input.TextArea rows={3} maxLength={500} />
      </Form.Item>
    </Form>
  </Modal>
}

export default function DowntimePanel({ workshops, seed, eventId, initialMonth, onClose }: {
  workshops: readonly WorkshopSummary[]; seed?: RepairSeed; eventId?: string; initialMonth?: string; onClose: () => void
}) {
  const { canOperate } = usePagePermissions('equipment:summary')
  const { canOperate: canConfirmProduction } = usePagePermissions('production:anomalies')
  const [month, setMonth] = useViewState<dayjs.Dayjs>('lossMonth', initialMonth ? dayjs(initialMonth) : dayjs(), view.calendar)
  const [workshop, setWorkshop] = useViewState<string | undefined>('lossShop', undefined, view.text)
  const [equipmentFilter, setEquipmentFilter] = useViewState<string | undefined>('lossDevice', undefined, view.text)
  const [equipmentSearch, setEquipmentSearch] = useState('')
  const [equipmentChoices, setEquipmentChoices] = useState<Equipment[]>([])
  const [state, setState] = useViewState<string | undefined>('lossStatus', undefined, view.choice(['open', 'closed']))
  const [eventFilter, setEventFilter] = useState(eventId)
  useSaveField('downtime', eventFilter, true)
  const [page, setPage] = useViewState<number>('lossPage', 1, view.page)
  const [data, setData] = useState<Schemas['DowntimeList']>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [edit, setEdit] = useState<boolean | 'repair' | EventRow>(seed ? 'repair' : false)
  const [review, setReview] = useState<EventRow>()
  const [attempt, setAttempt] = useState(0)
  const date = month.startOf('month').format('YYYY-MM-DD')
  const refresh = () => setAttempt(value => value + 1)
  useEffect(() => {
    if (!workshop) return
    const controller = new AbortController()
    const timer = globalThis.setTimeout(() => {
      void read<Equipment[]>('/equipment?' + new URLSearchParams({ workshop, keyword: equipmentSearch }), controller.signal)
        .then(setEquipmentChoices)
        .catch(() => { if (!controller.signal.aborted) setEquipmentChoices([]) })
    }, 180)
    return () => { globalThis.clearTimeout(timer); controller.abort() }
  }, [equipmentSearch, workshop])
  useEffect(() => {
    const controller = new AbortController()
    const query = new URLSearchParams({ month: date, page: String(page) })
    if (workshop) query.set('workshop', workshop)
    if (equipmentFilter) query.set('equipment_id', equipmentFilter)
    if (state) query.set('state', state)
    if (eventFilter) query.set('event_id', eventFilter)
    void read<Schemas['DowntimeList']>('?' + query, controller.signal).then(value => {
      if (!controller.signal.aborted) { setData(value); setLoading(false); setError('') }
    }).catch(cause => {
      if (!controller.signal.aborted) { setLoading(false); setError(getUserErrorMessage(cause, '停机记录加载失败')) }
    })
    return () => controller.abort()
  }, [date, page, workshop, equipmentFilter, state, eventFilter, attempt])
  const load = () => setLoading(true)
  return <Drawer open title="设备停机与生产损失" size="min(1180px, 100vw)" onClose={onClose} destroyOnHidden
    extra={canOperate && <Button type="primary" onClick={() => setEdit(true)}>登记停机</Button>}>
    <Flex vertical gap={16}>
      <Flex gap={14} wrap align="center">
        <DatePicker aria-label="统计月份" allowClear={false} picker="month" value={month} onChange={value => {
          if (!value) return
          load()
          setMonth(value)
          setEventFilter(undefined)
          setPage(1)
        }} />
        <Select aria-label="车间" allowClear placeholder="全部车间" style={{ width: 170 }} value={workshop}
          onChange={value => {
            load()
            setWorkshop(value)
            setEquipmentFilter(undefined)
            setEquipmentChoices([])
            setEquipmentSearch('')
            setPage(1)
          }} options={workshops.map(item => ({ value: item.code, label: item.name }))} />
        <Select aria-label="设备筛选" allowClear showSearch filterOption={false} disabled={!workshop}
          placeholder="选车间后可按设备筛选" style={{ width: 190 }} value={equipmentFilter}
          onSearch={setEquipmentSearch}
          onChange={value => { load(); setEquipmentFilter(value); setPage(1) }}
          options={equipmentChoices.map(item => ({ value: item.id, label: item.equipment_no + ' · ' + item.name }))} />
        <Select aria-label="停机状态" allowClear placeholder="全部状态" style={{ width: 140 }} value={state}
          onChange={value => { load(); setState(value); setPage(1) }} options={[{ value: 'open', label: '停机中' }, { value: 'closed', label: '已恢复' }]} />
        {eventFilter && <Button onClick={() => { load(); setEventFilter(undefined) }}>查看本月全部停机</Button>}
        <Button onClick={() => { load(); refresh() }}>刷新</Button>
      </Flex>
      {error ? <Empty description={error} /> : <>
        <Flex gap={32} wrap>
          <Statistic title="停机事件" value={data?.event_count ?? '—'} />
          <Statistic title="设备停机小时" value={data ? (data.stopped_minutes / 60).toFixed(2) : '—'} />
          <Statistic title="确认受影响批次" value={data?.confirmed_batches ?? '—'} />
          <Statistic title="本月确认损失（kg）" value={data?.confirmed_loss_kg ?? '—'} />
          <Statistic title="损失待核对批次" value={data?.pending_losses ?? '—'} />
        </Flex>
        <Table size="small" rowKey="id" loading={loading} dataSource={data?.items ?? []} scroll={{ x: 850 }}
          pagination={{ current: page, total: data?.total ?? 0, pageSize: 20, showSizeChanger: false, onChange: value => { load(); setPage(value) } }}
          expandable={{ expandedRowRender: event => <Descriptions column={1} size="small" items={(event.impacts ?? []).map((impact: Impact) => ({
            key: impact.id,
            label: <Link href={'/production/anomalies?' + new URLSearchParams({ product: impact.product, batch: impact.batch_no, archive: '1' })}>{impact.batch_no}</Link>,
            children: `${outcomeLabels[impact.outcome]} · ${impact.loss_kg == null ? '损失待核对' : impact.loss_kg + ' kg'} · ${impact.note} · ${impact.confirmed_by}`,
          }))} />, rowExpandable: event => !!event.impacts?.length }}
          columns={[
            { title: '设备', dataIndex: 'equipment_name', render: (name, row) => <><Typography.Text strong>{name}</Typography.Text><br />{workshops.find(item => item.code === row.workshop_code)?.name ?? row.workshop_code}</> },
            { title: '停机时间', render: (_, row) => dateTime(row.started_at) },
            { title: '恢复时间', render: (_, row) => row.ended_at ? dateTime(row.ended_at) : <Tag color="warning">停机中</Tag> },
            { title: '原因', dataIndex: 'reason', ellipsis: true },
            { title: '处理批次', render: (_, row) => row.impacts?.length ?? 0 },
            { title: '操作', render: (_, row) => canOperate && <Flex gap={8} wrap>
              <Button size="small" onClick={() => setEdit(row)}>更新停机</Button>
              {canConfirmProduction && <Button size="small" onClick={() => setReview(row)}>确认批次影响</Button>}
            </Flex> },
          ]} />
      </>}
    </Flex>
    {edit && <EventEditor workshops={workshops} row={typeof edit === 'object' ? edit : undefined} seed={edit === 'repair' ? seed : undefined}
      onClose={() => setEdit(false)} onSaved={row => {
        setEdit(false)
        setMonth(dayjs(row.started_at))
        if (eventFilter !== row.id) setEventFilter(undefined)
        if (workshop && workshop !== row.workshop_code) setWorkshop(undefined)
        if (equipmentFilter !== row.equipment_id) setEquipmentFilter(undefined)
        if (state && state !== (row.ended_at ? 'closed' : 'open')) setState(undefined)
        setPage(1)
        load()
        refresh()
      }} />}
    {review && <ImpactEditor event={review} onClose={() => setReview(undefined)} onSaved={() => { setReview(undefined); load(); refresh() }} />}
  </Drawer>
}
