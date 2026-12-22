'use client'

import { authorizePageExport } from '@/actions/page-export'
import { useViewState, view, useSaveField, useViewFields } from '@/components/shared/PageViewState'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Avatar, Table, Button, Space, Input, Modal, Form, InputNumber,
  Card, Typography, DatePicker, App, Descriptions, Row, Col, Divider,
  Tooltip, Spin, Empty,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  SearchOutlined, EditOutlined, DeleteOutlined,
  DownloadOutlined, InfoCircleOutlined,
} from '@ant-design/icons'
import {
  getSeedCultures,
  updateSeedCulture, deleteSeedCulture, getPersonMonthly,
} from '@/actions/seed-culture'
import type { PersonMonthlyRow, SeedCulturePerson, SeedCultureRecord } from '@/types/seed-culture'
import SyncSettingsButton from '@/components/production/SyncSettingsButton'
import SeedCultureScheduleView from '@/components/production/SeedCultureScheduleView'
import SeedMaterialTraceModal from '@/components/production/SeedMaterialTraceModal'
import {
  PRODUCTION_PAGE_KEYS,
  useProductionPermissions,
} from '@/components/production/useProductionPermissions'
import { useRouter, useSearchParams } from 'next/navigation'
import { Suspense } from 'react'
import dayjs from 'dayjs'

const { Text } = Typography
const { TextArea } = Input

// 101一车间（菌种）：六个固定产品 Tab，每个产品均提供 台账/人员统计/菌种排产
// 三个视图入口。字段配置以林可（盐酸林可霉素）飞书位表为源（37 列，列名/顺序
// 照搬）；多拉菌素复用同一套字段（数据按产品名隔离，飞书多维表格在页内
// 「同步设置」里配置）；其余产品台账暂未接入各自位表，入口先开放（台账空态、
// 不渲染借用列，人员统计按基础环节、排产按未接入占位），待各自表格配置后重建字段。
const PRODUCTS: { key: string; label: string; productName: string }[] = [
  { key: 'doramectin', label: '多拉菌素', productName: '多拉菌素' },
  { key: 'lincomycin', label: '盐酸林可霉素', productName: '盐酸林可霉素' },
  { key: 'phenylalanine', label: '苯丙氨酸', productName: '苯丙氨酸' },
  { key: 'lovastatin', label: '洛伐他汀', productName: '洛伐他汀' },
  { key: 'mevastatin', label: '美伐他汀', productName: '美伐他汀' },
  { key: 'mycophenolate', label: '霉酚酸', productName: '霉酚酸' },
]

// 飞书位表列定义（顺序照搬源表；kind 决定渲染与表单控件）
type FieldKind = 'text' | 'number' | 'date' | 'datetime' | 'person'
const LINCOMYCIN_FIELDS: { dataIndex: string; title: string; kind: FieldKind; width: number }[] = [
  { dataIndex: 'batch_no', title: '摇瓶批号', kind: 'text', width: 110 },
  { dataIndex: 'prepare_date', title: '配置日期', kind: 'date', width: 100 },
  { dataIndex: 'glucose_batch', title: '葡萄糖/批号', kind: 'text', width: 110 },
  { dataIndex: 'corn_starch_batch', title: '玉米淀粉/批号', kind: 'text', width: 120 },
  { dataIndex: 'corn_syrup_batch', title: '玉米浆/批号', kind: 'text', width: 110 },
  { dataIndex: 'ammonium_sulfate_batch', title: '硫酸铵/批号', kind: 'text', width: 110 },
  { dataIndex: 'soybean_meal_batch', title: '黄豆饼粉/批号', kind: 'text', width: 120 },
  { dataIndex: 'calcium_carbonate_batch', title: '碳酸钙/批号', kind: 'text', width: 110 },
  { dataIndex: 'prepare_operator', title: '配制操作人/复核人', kind: 'person', width: 170 },
  { dataIndex: 'sterilization_operator', title: '种子消毒人员', kind: 'person', width: 170 },
  { dataIndex: 'ph_before_adjust', title: '调前PH', kind: 'number', width: 80 },
  { dataIndex: 'ph_after_adjust', title: '调后PH', kind: 'number', width: 80 },
  { dataIndex: 'ph_after_sterilization', title: '消后PH', kind: 'number', width: 80 },
  { dataIndex: 'reducing_sugar', title: '还原糖', kind: 'number', width: 80 },
  { dataIndex: 'total_sugar', title: '总糖', kind: 'number', width: 80 },
  { dataIndex: 'amino_nitrogen', title: '氨基氮', kind: 'number', width: 80 },
  { dataIndex: 'strain_tube_no', title: '冻管菌号', kind: 'text', width: 130 },
  { dataIndex: 'shaker_setup_operator', title: '上摇床摆东西人员', kind: 'person', width: 170 },
  { dataIndex: 'shaker_no', title: '摇床编号', kind: 'text', width: 90 },
  { dataIndex: 'shaker_start_date', title: '上摇床日期', kind: 'date', width: 100 },
  { dataIndex: 'inoculation_operator', title: '接种人员/复核人', kind: 'person', width: 170 },
  { dataIndex: 'tool_no', title: '用具编号', kind: 'text', width: 90 },
  { dataIndex: 'merge_time', title: '并瓶时间', kind: 'datetime', width: 130 },
  { dataIndex: 'merge_count', title: '并瓶数量(瓶）', kind: 'number', width: 110 },
  { dataIndex: 'merge_cycle', title: '并瓶周期', kind: 'text', width: 90 },
  { dataIndex: 'merge_ph', title: '并瓶PH', kind: 'number', width: 80 },
  { dataIndex: 'merge_bacteria_density', title: '并瓶菌浓', kind: 'number', width: 90 },
  { dataIndex: 'merge_total_sugar', title: '并瓶总糖', kind: 'number', width: 90 },
  { dataIndex: 'merge_reducing_sugar', title: '并瓶还原糖', kind: 'number', width: 100 },
  { dataIndex: 'merge_amino_nitrogen', title: '并瓶氨基氮', kind: 'number', width: 100 },
  { dataIndex: 'tank_setup_operator', title: '进罐摆东西人员', kind: 'person', width: 170 },
  { dataIndex: 'cylinder_no', title: '钢瓶编号', kind: 'text', width: 90 },
  { dataIndex: 'merge_operator', title: '并瓶操作人/复核人', kind: 'person', width: 170 },
  { dataIndex: 'workshop_inoculation_operator', title: '车间接种人员', kind: 'person', width: 170 },
  { dataIndex: 'tank_remarks', title: '备注（罐号）', kind: 'text', width: 110 },
  { dataIndex: 'tank_yield', title: '罐产', kind: 'number', width: 80 },
  { dataIndex: 'remarks', title: '备注', kind: 'text', width: 140 },
]

// 多拉菌素位表列定义（与林可同为 38 列结构，配方物料与个别人员字段不同；
// 上摇床人员/复核人、洗瓶子为多拉菌素特有人员字段）
const DR_FIELDS: { dataIndex: string; title: string; kind: FieldKind; width: number }[] = [
  { dataIndex: 'batch_no', title: '摇瓶批号', kind: 'text', width: 110 },
  { dataIndex: 'prepare_date', title: '配置日期', kind: 'date', width: 100 },
  { dataIndex: 'glucose_batch', title: '葡萄糖/批号', kind: 'text', width: 110 },
  { dataIndex: 'maltodextrin_batch', title: '麦芽糊精/批号', kind: 'text', width: 110 },
  { dataIndex: 'cottonseed_meal_batch', title: '棉籽饼粉/批号', kind: 'text', width: 110 },
  { dataIndex: 'yeast_extract_batch', title: '酵母浸粉/批号', kind: 'text', width: 110 },
  { dataIndex: 'calcium_carbonate_batch', title: '碳酸钙/批号', kind: 'text', width: 110 },
  { dataIndex: 'dimethylbutyric_acid_batch', title: '二甲基丁酸/批号', kind: 'text', width: 120 },
  { dataIndex: 'antifoam_batch', title: '消泡剂/批号', kind: 'text', width: 110 },
  { dataIndex: 'prepare_operator', title: '配制操作人/复核人', kind: 'person', width: 170 },
  { dataIndex: 'sterilization_operator', title: '种子消毒人员', kind: 'person', width: 170 },
  { dataIndex: 'ph_before_adjust', title: '调前PH', kind: 'number', width: 80 },
  { dataIndex: 'ph_after_adjust', title: '调后PH', kind: 'number', width: 80 },
  { dataIndex: 'ph_after_sterilization', title: '消后PH', kind: 'number', width: 80 },
  { dataIndex: 'reducing_sugar', title: '还原糖', kind: 'number', width: 80 },
  { dataIndex: 'total_sugar', title: '总糖', kind: 'number', width: 80 },
  { dataIndex: 'amino_nitrogen', title: '氨基氮', kind: 'number', width: 80 },
  { dataIndex: 'strain_tube_no', title: '冻管菌号', kind: 'text', width: 130 },
  { dataIndex: 'shaker_no', title: '摇床编号', kind: 'text', width: 90 },
  { dataIndex: 'shaker_start_date', title: '上摇床日期', kind: 'date', width: 100 },
  { dataIndex: 'shaker_operator', title: '上摇床人员/复核人', kind: 'person', width: 170 },
  { dataIndex: 'shaker_setup_operator', title: '上摇床摆东西人员', kind: 'person', width: 170 },
  { dataIndex: 'tool_no', title: '用具', kind: 'text', width: 90 },
  { dataIndex: 'merge_time', title: '并瓶时间', kind: 'datetime', width: 130 },
  { dataIndex: 'merge_count', title: '并瓶数量(瓶）', kind: 'number', width: 110 },
  { dataIndex: 'merge_cycle', title: '并瓶周期', kind: 'text', width: 90 },
  { dataIndex: 'merge_ph', title: '并瓶PH', kind: 'number', width: 80 },
  { dataIndex: 'merge_bacteria_density', title: '并瓶菌浓', kind: 'number', width: 90 },
  { dataIndex: 'merge_total_sugar', title: '并瓶总糖', kind: 'number', width: 90 },
  { dataIndex: 'merge_reducing_sugar', title: '并瓶还原糖', kind: 'number', width: 100 },
  { dataIndex: 'merge_amino_nitrogen', title: '并瓶氨基氮', kind: 'number', width: 100 },
  { dataIndex: 'tank_setup_operator', title: '进罐摆东西人员', kind: 'person', width: 170 },
  { dataIndex: 'cylinder_no', title: '钢瓶编号', kind: 'text', width: 90 },
  { dataIndex: 'merge_operator', title: '并瓶操作人/复核人', kind: 'person', width: 170 },
  { dataIndex: 'workshop_inoculation_operator', title: '车间接种人员', kind: 'person', width: 170 },
  { dataIndex: 'bottle_washing', title: '洗瓶子', kind: 'person', width: 170 },
  { dataIndex: 'tank_remarks', title: '备注（罐号）', kind: 'text', width: 110 },
  { dataIndex: 'tank_yield', title: '罐产', kind: 'number', width: 80 },
]

// 各产品的位表列定义（当前：林可与多拉菌素；其余产品接入后补充）
const PRODUCT_FIELDS: Record<string, typeof LINCOMYCIN_FIELDS> = {
  多拉菌素: DR_FIELDS,
  盐酸林可霉素: LINCOMYCIN_FIELDS,
}

// 绩效统计的环节列（与后端 role_labels_for 按产品一一对应）：
// 基础环节全产品共用；多拉菌素含特有环节（上摇床、洗瓶子）
const BASE_ROLE_LABELS = [
  { key: 'prepare_operator', label: '配制' },
  { key: 'sterilization_operator', label: '消毒' },
  { key: 'shaker_setup_operator', label: '摇床摆放' },
  { key: 'inoculation_operator', label: '接种' },
  { key: 'merge_operator', label: '并瓶' },
  { key: 'tank_setup_operator', label: '进罐' },
  { key: 'workshop_inoculation_operator', label: '车间接种' },
]

const PRODUCT_ROLE_LABELS: Record<string, { key: string; label: string }[]> = {
  多拉菌素: [
    ...BASE_ROLE_LABELS,
    { key: 'shaker_operator', label: '上摇床' },
    { key: 'bottle_washing', label: '洗瓶子' },
  ],
}

/** 人员值归一：兼容历史文本（"张三,李四" / JSON 串）与数组 */
function normalizePeople(value: SeedCulturePerson[] | string | null | undefined): SeedCulturePerson[] {
  if (!value) return []
  if (Array.isArray(value)) return value
  if (typeof value === 'string') {
    const stripped = value.trim()
    if (!stripped) return []
    try {
      const parsed: unknown = JSON.parse(stripped)
      if (Array.isArray(parsed)) return parsed as SeedCulturePerson[]
    } catch { /* 纯文本 */ }
    return stripped
      .split(/[,，、]/)
      .map((name) => ({ name: name.trim() }))
      .filter((p) => p.name)
  }
  return []
}

function PersonChips({ value }: { value: unknown }) {
  const people = normalizePeople(value as SeedCulturePerson[] | string | null)
  if (!people.length) return <>-</>
  return (
    <Space size={4} wrap>
      {people.map((p, i) => (
        <Tooltip key={`${p.open_id ?? p.name}-${i}`} title={p.name || '未知成员'}>
          <span className="inline-flex items-center gap-1">
            {p.avatar_url ? (
              <Avatar size={20} src={p.avatar_url} />
            ) : (
              <Avatar size={20} style={{ background: '#8b93e8', fontSize: 12 }}>
                {(p.name || '?').slice(0, 1)}
              </Avatar>
            )}
            <span>{p.name || '未知成员'}</span>
          </span>
        </Tooltip>
      ))}
    </Space>
  )
}

function personNames(value: unknown): string {
  return normalizePeople(value as SeedCulturePerson[] | string | null)
    .map((p) => p.name)
    .filter(Boolean)
    .join(',')
}

// 卡片式切换器：品种 Tab 与 台账/人员统计/排产 视图共用同一套卡片样式
function CardTabs({ items, value, onChange, itemClassName }: {
  items: { key: string; label: string; disabled?: boolean }[]
  value: string
  onChange: (key: string) => void
  itemClassName?: string
}) {
  return (
    <div className="flex items-center flex-wrap" style={{ gap: 8 }}>
      {items.map((item) => {
        const on = item.key === value
        const dis = Boolean(item.disabled)
        return (
          <span
            key={item.key}
            className={itemClassName ? `seed-product-tab ${itemClassName}` : 'seed-view-card'}
            onClick={dis ? undefined : () => onChange(item.key)}
            style={{
              padding: '5px 14px',
              borderRadius: 8,
              cursor: dis ? 'default' : 'pointer',
              background: on ? 'var(--color-info-soft)' : dis ? 'var(--color-surface-soft)' : 'var(--color-canvas)',
              border: `1px solid ${on ? 'var(--color-info)' : dis ? 'var(--color-hairline-soft)' : 'var(--color-hairline)'}`,
              color: on ? 'var(--color-info)' : dis ? 'var(--color-stone)' : 'var(--color-slate)',
              fontWeight: on ? 600 : 400,
              whiteSpace: 'nowrap',
            }}
          >
            {item.label}
          </span>
        )
      })}
    </div>
  )
}

function PersonMonthlyStats({ productName }: { productName: string }) {
  const { canExport } = useProductionPermissions(PRODUCTION_PAGE_KEYS.workshop1011)
  const { message } = App.useApp()
  const [month, setMonth] = useViewState<string>('month', dayjs().format('YYYY-MM'), view.month)
  const [rows, setRows] = useState<PersonMonthlyRow[]>([])
  const [loading, setLoading] = useState(false)

  const load = useCallback(async (m: string) => {
    setLoading(true)
    try {
      const res = await getPersonMonthly({ month: m, product_name: productName })
      if (res.code === 200) setRows(res.data)
      else message.error(res.message || '统计加载失败')
    } catch {
      message.error('统计加载失败')
    } finally {
      setLoading(false)
    }
  }, [productName, message])

  useEffect(() => { load(month) }, [load, month]) // eslint-disable-line react-hooks/set-state-in-effect

  const roleLabels = PRODUCT_ROLE_LABELS[productName] ?? BASE_ROLE_LABELS
  const columns: ColumnsType<PersonMonthlyRow> = [
    {
      title: '人员', dataIndex: 'name', key: 'name', width: 170, fixed: 'left',
      render: (_: unknown, r: PersonMonthlyRow) => (
        <span className="inline-flex items-center gap-2">
          {r.avatar_url ? (
            <Avatar size={24} src={r.avatar_url} />
          ) : (
            <Avatar size={24} style={{ background: '#8b93e8', fontSize: 12 }}>
              {(r.name || '?').slice(0, 1)}
            </Avatar>
          )}
          <span>{r.name || '未知成员'}</span>
        </span>
      ),
    },
    { title: '参与批次', dataIndex: 'total_batches', key: 'total_batches', width: 90 },
    ...roleLabels.map((role) => ({
      title: role.label, key: role.key, width: 80,
      render: (_: unknown, r: PersonMonthlyRow) => r.role_counts?.[role.label] || 0,
    })),
  ]

  return (
    <Card
      extra={
        <Space size={8}>
          <DatePicker
            picker="month" allowClear={false} style={{ width: 120 }}
            value={dayjs(month)}
            onChange={(d) => { if (d) setMonth(d.format('YYYY-MM')) }}
          />
          <Button
            icon={<DownloadOutlined />}
            disabled={!canExport || !rows.length}
            onClick={async () => {
              if (!canExport || !await authorizePageExport(PRODUCTION_PAGE_KEYS.workshop1011)) return
              // xlsx 体积大，点击时动态加载，避免顶层引入影响页面加载
              const XLSX = await import('xlsx')
              const headers = ['人员', '参与批次', ...roleLabels.map((r) => r.label)]
              const data = rows.map((r) => [
                r.name || '未知成员',
                r.total_batches ?? 0,
                ...roleLabels.map((role) => r.role_counts?.[role.label] || 0),
              ])
              const sheet = XLSX.utils.aoa_to_sheet([headers, ...data])
              const wb = XLSX.utils.book_new()
              XLSX.utils.book_append_sheet(wb, sheet, '人员统计')
              XLSX.writeFile(wb, `101一车间_${productName}_人员参与批次月度统计_${month}.xlsx`)
              message.success('导出成功')
            }}
          >
            导出Excel
          </Button>
        </Space>
      }
    >
      <Table<PersonMonthlyRow>
        columns={columns} dataSource={rows} rowKey="key" loading={loading}
        scroll={{ x: 900 }}
        pagination={false}
        expandable={{
          expandedRowRender: (r: PersonMonthlyRow) => (
            <ul className="m-0 pl-6" style={{ listStyle: 'disc' }}>
              {r.details.map((d, i) => (
                <li key={`${d.batch_no}-${d.role}-${i}`}>
                  {d.date} · {d.batch_no} · {d.role}
                </li>
              ))}
            </ul>
          ),
        }}
      />
      <Text type="secondary" style={{ fontSize: 12 }}>
        按「配置日期」归属月份；同一人一批多环节计 1 批、各环节分别计数。
      </Text>
    </Card>
  )
}

function SeedCultureLedger({
  productName,
  viewMode,
  onViewModeChange,
}: {
  productName: string
  viewMode: 'ledger' | 'stats' | 'schedule'
  onViewModeChange: (view: 'ledger' | 'stats' | 'schedule') => void
}) {
  const { message, modal } = App.useApp()
  const { canOperate, canDelete } = useProductionPermissions(PRODUCTION_PAGE_KEYS.workshop1011)
  // 当前产品的位表列定义（多拉菌素与林可字段有差异，见 PRODUCT_FIELDS）；
  // 未接入位表的品种不借用其他产品的列，台账渲染空态等字段定稿
  const fields = PRODUCT_FIELDS[productName] ?? []
  const personFieldSet = new Set(
    fields.filter((f) => f.kind === 'person').map((f) => f.dataIndex),
  )
  const [editForm] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [records, setRecords] = useState<SeedCultureRecord[]>([])
  const [modalVisible, setModalVisible] = useState(false)
  const [editing, setEditing] = useState<SeedCultureRecord | null>(null)
  const [searchText, setSearchText] = useViewState<string>('search', '', view.text)
  const [page, setPage] = useViewState<number>('page', 1, view.page)
  const [pageSize, setPageSize] = useViewState<number>('size', 20, view.size)
  const [detailVisible, setDetailVisible] = useState(false)
  const [detailRecord, setDetailRecord] = useState<SeedCultureRecord | null>(null)
  const traceFields = useViewFields()
  const [materialTraceOpen, setMaterialTraceOpen] = useState(() =>
    productName === '多拉菌素' && traceFields?.get('materialTrace') === '1')
  useSaveField('materialTrace', materialTraceOpen ? '1' : undefined, true)
  // 表格吸顶/悬浮滚动条的滚动容器：应用布局在 <main> 内部滚动（非 window）
  const tableWrapRef = useRef<HTMLDivElement | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await getSeedCultures({ page: 1, page_size: 200, product_name: productName, batch_no: searchText || undefined })
      if (res.code === 200) setRecords(res.data)
      else message.error('加载失败')
    } catch { message.error('加载失败') }
    finally { setLoading(false) }
  }, [productName, searchText, message])

  // 仅在挂载与切换品种时拉取；搜索批号由「查询」按钮显式触发。
  // 不以 load 为依赖（其闭包含每次渲染变化的 message），避免初始加载被反复覆盖
  useEffect(() => { load() }, [productName]) // eslint-disable-line react-hooks/exhaustive-deps, react-hooks/set-state-in-effect

  const paginated = records.slice((page - 1) * pageSize, page * pageSize)

  const openForm = (r: SeedCultureRecord) => {
    if (!canOperate) return
    setEditing(r)
    editForm.setFieldsValue({
      ...r, product_name: r.product_name || productName,
      prepare_date: r.prepare_date ? dayjs(r.prepare_date) : null,
      shaker_start_date: r.shaker_start_date ? dayjs(r.shaker_start_date) : null,
      merge_time: r.merge_time ? dayjs(r.merge_time) : null,
      ...Object.fromEntries(
        fields.filter((f) => f.kind === 'person').map((f) => [
          f.dataIndex, personNames(r[f.dataIndex as keyof SeedCultureRecord]),
        ]),
      ),
    })
    setModalVisible(true)
  }

  const handleDelete = (id: string) => {
    if (!canDelete) return
    modal.confirm({
      title: '确认删除', onOk: async () => {
        const res = await deleteSeedCulture(id)
        if (res.code === 200) { message.success('已删除'); load() }
        else message.error(res.message || '删除失败')
      },
    })
  }

  const handleSubmit = async () => {
    if (!canOperate || !editing) return
    try {
      const values = await editForm.validateFields()
      const data: Record<string, unknown> = {}
      for (const [k, v] of Object.entries(values)) {
        if (personFieldSet.has(k)) {
          const names = String(v || '')
            .split(/[,，、]/)
            .map((n) => n.trim())
            .filter(Boolean)
          data[k] = names.length ? names.map((name) => ({ name })) : null
          continue
        }
        if (v instanceof dayjs) { data[k] = (v as dayjs.Dayjs).format('YYYY-MM-DD HH:mm:ss'); continue }
        if ((v as dayjs.Dayjs)?.toISOString) { data[k] = (v as dayjs.Dayjs).toISOString(); continue }
        data[k] = v || null
      }
      if (!data.product_name) data.product_name = productName
      const res = await updateSeedCulture(editing.id, data)
      if (res.code === 200) { message.success('已更新'); setModalVisible(false); load() }
      else message.error(res.message || '更新失败')
    } catch { message.error('请检查表单填写') }
  }

  const columns: ColumnsType<SeedCultureRecord> = [
    ...fields.map((f) => ({
      title: f.title,
      dataIndex: f.dataIndex,
      key: f.dataIndex,
      width: f.width,
      ellipsis: f.kind === 'person' ? false : { showTitle: true },
      fixed: f.dataIndex === 'batch_no' ? ('left' as const) : undefined,
      render: (v: unknown, record: SeedCultureRecord) => {
        if (f.kind === 'person') return <PersonChips value={record[f.dataIndex as keyof SeedCultureRecord]} />
        if (f.kind === 'datetime') return v ? dayjs(String(v)).format('MM-DD HH:mm') : '-'
        if (f.kind === 'date') return v ? String(v).slice(0, 10) : '-'
        if (f.kind === 'number') return v ?? '-'
        return (v as string | null) || '-'
      },
    })),
    {
      // 宽度须容纳三个按钮的实际宽度(~192px)：内容溢出会撑大表体滚动行程，
      // 与表头不一致，横向滚到最右时末列错位 44px
      title: '操作', key: 'action', width: 210, fixed: 'right',
      render: (_, r) => (
        <Space size="small">
          <Button type="link" size="small" onClick={() => { setDetailRecord(r); setDetailVisible(true) }}>详情</Button>
          {canOperate && <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openForm(r)}>编辑</Button>}
          {canDelete && <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(r.id)}>删除</Button>}
        </Space>
      ),
    },
  ]

  const field = (name: string, label: string, placeholder?: string, type: 'text'|'number'|'date'|'person'='text', span=8) => (
    <Col span={span} key={name}>
      <Form.Item name={name} label={label}>
        {type === 'number' ? <InputNumber style={{ width: '100%' }} placeholder={placeholder} /> :
         type === 'date' ? <DatePicker style={{ width: '100%' }} /> :
         <Input placeholder={type === 'person' ? '多人用逗号分隔' : placeholder} />}
      </Form.Item>
    </Col>
  )

  const formContent = (
    <>
      <Divider plain style={{ fontSize: 13, margin: '8px 0' }}>基本信息</Divider>
      <Row gutter={16}>
        {field('batch_no', '摇瓶批号', '请输入', 'text', 8)}
        {field('prepare_date', '配置日期', undefined, 'date', 8)}
        {field('strain_tube_no', '冻管菌号', '', 'text', 8)}
      </Row>
      <Divider plain style={{ fontSize: 13, margin: '8px 0' }}>原料批号</Divider>
      <Row gutter={16}>
        {field('glucose_batch', '葡萄糖/批号')}
        {field('corn_starch_batch', '玉米淀粉/批号')}
        {field('corn_syrup_batch', '玉米浆/批号')}
        {field('ammonium_sulfate_batch', '硫酸铵/批号')}
        {field('soybean_meal_batch', '黄豆饼粉/批号')}
        {field('calcium_carbonate_batch', '碳酸钙/批号')}
      </Row>
      <Divider plain style={{ fontSize: 13, margin: '8px 0' }}>配制与接种</Divider>
      <Row gutter={16}>
        {field('prepare_operator', '配制操作人/复核人', '', 'person')}
        {field('sterilization_operator', '种子消毒人员', '', 'person')}
        {field('ph_before_adjust', '调前PH', '', 'number', 6)}
        {field('ph_after_adjust', '调后PH', '', 'number', 6)}
        {field('ph_after_sterilization', '消后PH', '', 'number', 6)}
        {field('reducing_sugar', '还原糖', '', 'number', 6)}
        {field('total_sugar', '总糖', '', 'number', 6)}
        {field('amino_nitrogen', '氨基氮', '', 'number', 6)}
        {field('shaker_setup_operator', '上摇床摆东西人员', '', 'person')}
        {field('shaker_no', '摇床编号')}
        {field('shaker_start_date', '上摇床日期', undefined, 'date', 8)}
        {field('inoculation_operator', '接种人员/复核人', '', 'person')}
        {field('tool_no', '用具编号')}
      </Row>
      <Divider plain style={{ fontSize: 13, margin: '8px 0' }}>并瓶数据</Divider>
      <Row gutter={16}>
        {field('merge_time', '并瓶时间', undefined, 'date', 8)}
        {field('merge_count', '并瓶数量(瓶）', '', 'number', 6)}
        {field('merge_cycle', '并瓶周期')}
        {field('merge_ph', '并瓶PH', '', 'number', 6)}
        {field('merge_bacteria_density', '并瓶菌浓', '', 'number', 6)}
        {field('merge_total_sugar', '并瓶总糖', '', 'number', 6)}
        {field('merge_reducing_sugar', '并瓶还原糖', '', 'number', 6)}
        {field('merge_amino_nitrogen', '并瓶氨基氮', '', 'number', 6)}
        {field('merge_operator', '并瓶操作人/复核人', '', 'person')}
        {field('tank_setup_operator', '进罐摆东西人员', '', 'person')}
        {field('cylinder_no', '钢瓶编号')}
        {field('workshop_inoculation_operator', '车间接种人员', '', 'person')}
        {field('tank_yield', '罐产', '', 'number', 6)}
        {field('tank_remarks', '备注（罐号）')}
      </Row>
      <Form.Item name="remarks" label="备注"><TextArea rows={2} /></Form.Item>
    </>
  )

  return (
    <div className="flex flex-col flex-1 min-h-0" style={{ gap: 6 }}>
      {/* 工具行：视图卡片在三种视图下常驻（否则切走后被卸载无法切回）；
          飞书同步/搜索/查询为台账专属，仅已接入位表的台账视图显示。行高统一 44px
          （与台账视图的搜索框/按钮同高），切换视图不跳动 */}
      <div className="flex items-center gap-2 shrink-0" style={{ minHeight: 44 }}>
        <CardTabs
          items={[
            { key: 'ledger', label: '台账' },
            { key: 'stats', label: '人员统计' },
            { key: 'schedule', label: '菌种排产' },
          ]}
          value={viewMode}
          onChange={(k) => onViewModeChange(k as 'ledger' | 'stats' | 'schedule')}
        />
        {viewMode === 'ledger' && fields.length > 0 ? (
          <>
            <div style={{ flex: 1 }} />
            <SyncSettingsButton
              syncTarget="seed_culture"
              productName={productName}
              pageKey={PRODUCTION_PAGE_KEYS.workshop1011}
              onSync={() => { void load(); }}
            />
            <Input
              placeholder="搜索摇瓶批号" prefix={<SearchOutlined />} value={searchText}
              onChange={e => setSearchText(e.target.value)} allowClear
              style={{ width: 220 }}
              onPressEnter={() => { setPage(1); load() }}
            />
            <Button icon={<SearchOutlined />} onClick={() => { setPage(1); load() }}>查询</Button>
            {productName === '多拉菌素' && (
              <Button onClick={() => setMaterialTraceOpen(true)}>原料批号追溯</Button>
            )}
          </>
        ) : null}
      </div>
      {viewMode === 'stats' ? (
        <div className="flex-1 min-h-0 overflow-auto">
          <PersonMonthlyStats productName={productName} />
        </div>
      ) : viewMode === 'schedule' ? (
        <div className="flex-1 min-h-0 overflow-auto">
          <SeedCultureScheduleView productName={productName} />
        </div>
      ) : fields.length ? (
        <>
          <div ref={tableWrapRef} className="flex-1 min-h-0">
            <Table
              size="small"
              columns={columns} dataSource={paginated} rowKey="id" loading={loading}
              // scroll.x 按列宽自动求和；scroll.y 固定视口计算值，表头吸顶、
              // 翻页条贴在可见区底部（头部为固定组成，高度可预期）
              scroll={{ x: columns.reduce((s, c) => s + (Number(c.width) || 0), 0), y: 'calc(100vh - 320px)' }}
              pagination={{ current: page, pageSize, total: records.length, size: 'small', showSizeChanger: true,
                showTotal: t => `共 ${t} 条`, onChange: (p, ps) => { setPage(p); setPageSize(ps) } }} />
          </div>

          <Modal title="编辑记录" open={modalVisible && canOperate} onOk={canOperate ? handleSubmit : undefined}
            onCancel={() => setModalVisible(false)} width={960} okText="确认" cancelText="取消" destroyOnHidden style={{ top: 20 }}>
            <Form form={editForm} layout="vertical"
              initialValues={{ product_name: productName }}
              style={{ maxHeight: '70vh', overflow: 'auto', paddingRight: 8 }}>
              <Form.Item name="product_name" hidden><Input /></Form.Item>
              {formContent}
            </Form>
          </Modal>

          <Modal title="记录详情" open={detailVisible} onCancel={() => setDetailVisible(false)} footer={null} width={900}>
            {detailRecord && (
              <Descriptions column={3} bordered size="small">
                {fields.map((f) => (
                  <Descriptions.Item key={f.dataIndex} label={f.title}>
                    {f.kind === 'person'
                      ? <PersonChips value={detailRecord[f.dataIndex as keyof SeedCultureRecord]} />
                      : f.kind === 'datetime'
                        ? (detailRecord[f.dataIndex as keyof SeedCultureRecord] ? dayjs(String(detailRecord[f.dataIndex as keyof SeedCultureRecord])).format('YYYY-MM-DD HH:mm') : '-')
                        : f.kind === 'date'
                          ? (detailRecord[f.dataIndex as keyof SeedCultureRecord] ? String(detailRecord[f.dataIndex as keyof SeedCultureRecord]).slice(0, 10) : '-')
                          : ((detailRecord[f.dataIndex as keyof SeedCultureRecord] as string | number | null) ?? '-')}
                  </Descriptions.Item>
                ))}
                <Descriptions.Item label="创建时间">{dayjs(detailRecord.created_at).format('YYYY-MM-DD HH:mm')}</Descriptions.Item>
                <Descriptions.Item label="更新时间">{dayjs(detailRecord.updated_at).format('YYYY-MM-DD HH:mm')}</Descriptions.Item>
              </Descriptions>
            )}
          </Modal>
          {materialTraceOpen && productName === '多拉菌素' && <SeedMaterialTraceModal onClose={() => setMaterialTraceOpen(false)} />}
        </>
      ) : (
        <div className="flex flex-1 items-center justify-center">
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} />
        </div>
      )}
    </div>
  )
}

function SeedCulturePageInner() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const fields = useViewFields()
  const urlProduct = fields?.get('product') ?? searchParams.get('product') ?? ''
  const urlView = fields?.get('view') ?? searchParams.get('view') ?? ''

  // 品种：URL 参数有效则用之，否则默认第一个品种
  // 状态从 URL 参数初始化；切换后写入 URL，刷新/分享链接都能恢复
  const [activeProduct, setActiveProduct] = useState(
    PRODUCTS.find((p) => p.key === urlProduct)?.key ?? PRODUCTS[0]?.key ?? '',
  )
  const activeMeta = PRODUCTS.find((p) => p.key === activeProduct)

  // 三种视图对所有品种开放（台账/人员统计在未接入位表的品种上为空数据）
  const isValidView = (view: string) =>
    view === 'ledger' || view === 'stats' || view === 'schedule'
  const [viewMode, setViewMode] = useState<'ledger' | 'stats' | 'schedule'>(
    isValidView(urlView) ? (urlView as 'ledger' | 'stats' | 'schedule') : 'ledger',
  )

  useSaveField('product', activeProduct)
  useSaveField('view', viewMode)
  const syncUrl = (product: string, view: string) => {
    if (fields) return
    router.replace(
      `/production/batches/workshop/101-1?product=${encodeURIComponent(product)}&view=${view}`,
      { scroll: false },
    )
  }

  const switchProduct = (key: string) => {
    // 与 antd Tabs 行为对齐：点击已激活品种不触发切换（避免重置视图模式）
    if (key === activeProduct) return
    for (const field of ['page', 'search', 'materialTrace', 'lot', 'lotPage']) fields?.save(field, undefined, true)
    setActiveProduct(key)
    setViewMode('ledger')
    syncUrl(key, 'ledger')
  }

  const switchView = (view: 'ledger' | 'stats' | 'schedule') => {
    setViewMode(view)
    syncUrl(activeProduct, view)
  }

  return (
    <div className="flex flex-col px-4 pt-2 pb-2" style={{ height: 'calc(100dvh - 48px)', gap: 6 }}>
      {/* 行1：紧凑标题 + 字段说明（悬浮） */}
      <div className="flex items-center gap-2 shrink-0">
        <span style={{ fontSize: 20, fontWeight: 600 }}>101一车间 — 菌种</span>
        <Tooltip title="台账字段与飞书位表「数据表」一致">
          <InfoCircleOutlined style={{ color: 'var(--color-steel)', fontSize: 12 }} />
        </Tooltip>
      </div>
      {/* 行2：产品卡片 */}
      <CardTabs
        itemClassName="seed-product-tab"
        items={PRODUCTS.map((p) => ({ key: p.key, label: p.label }))}
        value={activeProduct}
        onChange={switchProduct}
      />
      {/* 内容区：仅渲染激活品种，弹性填充剩余高度 */}
      <div className="flex-1 min-h-0 flex flex-col" data-testid="seed-ledger-content">
        {activeMeta ? (
          <SeedCultureLedger
            key={activeProduct}
            productName={activeMeta.productName}
            viewMode={viewMode}
            onViewModeChange={switchView}
          />
        ) : null}
      </div>
    </div>
  )
}

export default function SeedCulturePage() {
  return (
    <Suspense fallback={<div className="flex justify-center py-20"><Spin size="large" /></div>}>
      <SeedCulturePageInner />
    </Suspense>
  )
}
