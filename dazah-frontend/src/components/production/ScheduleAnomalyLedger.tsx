'use client'

import { useSaveField, useViewFields, useViewState, view } from '@/components/shared/PageViewState'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  App,
  Button,
  Checkbox,
  DatePicker,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { DownloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { Dayjs } from 'dayjs'
import dayjs from 'dayjs'
import {
  getScheduleAnomalies,
  voidScheduleAnomaly,
} from '@/actions/production'
import type {
  ApiResponse,
  ScheduleAnomalyRecord,
  ScheduleAnomalyType,
} from '@/types/production'
import { useProductContextStore } from '@/stores/product-context'
import ScheduleAnomalyFormModal, {
  ANOMALY_TYPE_OPTIONS,
} from './ScheduleAnomalyFormModal'

const { Text } = Typography

const ANOMALY_TYPE_COLORS: Record<ScheduleAnomalyType, string> = {
  delayed: 'orange',
  reduced: 'red',
  reseeded: 'cyan',
  contamination: 'volcano',
  abandoned: 'magenta',
  other: 'default',
}

interface TableRow extends ScheduleAnomalyRecord {
  key: string
}

/** 列表请求使用的筛选条件；未显式传入时取当前输入框里的条件 */
interface AnomalyListFilter {
  batchNo: string
  type: ScheduleAnomalyType | undefined
  range: [Dayjs | null, Dayjs | null] | null
  includeVoided: boolean
}

const EMPTY_LIST_FILTER: AnomalyListFilter = {
  batchNo: '',
  type: undefined,
  range: null,
  includeVoided: false,
}

/**
 * 排产异常台账：按发生日期登记计划外的延后/减批/补种/染菌等异常，可修改、作废，
 * 并按条件查询。当前产品由页面级产品导航（BoardNavBlocks）决定。
 * showHeader=false 时隐藏标题行，供概览页悬浮卡片等嵌入场景复用。
 */
export default function ScheduleAnomalyLedger({
  visibleProducts, currentProduct,
  canOperate,
  canExport,
  showHeader = true,
  externalRegistration = false,
  refreshVersion = 0,
  onChanged,
}: {
  /** 当前用户可见的产品（页面已按权限过滤） */
  currentProduct?: string
  visibleProducts: ReadonlyArray<{ key: string; label: string }>
  canOperate: boolean
  canExport: boolean
  /** 是否渲染组件自带标题行（嵌入卡片场景由外部卡片提供标题） */
  externalRegistration?: boolean
  refreshVersion?: number
  onChanged?: () => Promise<void>
  showHeader?: boolean
}) {
  const { message } = App.useApp()
  const selectedProduct = useProductContextStore((state) => state.productCode)
  const productCode =
    visibleProducts.find((item) => item.key === (currentProduct ?? selectedProduct))?.key ??
    visibleProducts[0]?.key ??
    ''

  const [rows, setRows] = useState<TableRow[]>([])
  const requestId = useRef(0)
  const fields = useViewFields()
  const [applied, setApplied] = useState<AnomalyListFilter>(() => ({
    batchNo: fields?.get('ledgerBatch')?.slice(0, 64) ?? '',
    type: ANOMALY_TYPE_OPTIONS.find(item => item.value === fields?.get('anomaly'))?.value,
    range: view.dates(fields?.get('ledgerDates') ?? '') ?? null,
    includeVoided: fields?.get('voided') === '1',
  }))
  useSaveField('ledgerBatch', applied.batchNo || undefined)
  useSaveField('anomaly', applied.type)
  useSaveField('ledgerDates', view.range.write(applied.range))
  useSaveField('voided', applied.includeVoided ? '1' : undefined)
  const [total, setTotal] = useState(0)
  const [page, setPage] = useViewState<number>('ledgerPage', 1, view.page)
  const [pageSize, setPageSize] = useViewState<number>('ledgerSize', 20, view.size)
  const [loading, setLoading] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [filterBatchNo, setFilterBatchNo] = useState(applied.batchNo)
  const [filterType, setFilterType] = useState<ScheduleAnomalyType | undefined>(applied.type)
  const [filterRange, setFilterRange] = useState<[Dayjs | null, Dayjs | null] | null>(applied.range)
  const [includeVoided, setIncludeVoided] = useState(applied.includeVoided)

  const [registerOpen, setRegisterOpen] = useState(false)
  const [editing, setEditing] = useState<TableRow | null>(null)
  const [voidTarget, setVoidTarget] = useState<TableRow | null>(null)
  const [voidReason, setVoidReason] = useState('')
  const [voiding, setVoiding] = useState(false)

  const loadRows = useCallback(
    async (
      targetPage: number,
      targetSize: number,
      product: string,
      // 重置时状态更新是异步的，必须显式传入空筛选，否则会带着旧条件请求
      filter: AnomalyListFilter = {
        batchNo: filterBatchNo,
        type: filterType,
        range: filterRange,
        includeVoided,
      },
    ): Promise<ApiResponse<ScheduleAnomalyRecord[]> | null> => {
      const id = ++requestId.current
      setLoading(true)
      setLoadError(null)
      try {
        const response = await getScheduleAnomalies({
          product,
          page: targetPage,
          page_size: targetSize,
          batch_no: filter.batchNo.trim() || undefined,
          anomaly_type: filter.type,
          date_from: filter.range?.[0]?.format('YYYY-MM-DD') || undefined,
          date_to: filter.range?.[1]?.format('YYYY-MM-DD') || undefined,
          include_voided: filter.includeVoided,
        })
        if (id !== requestId.current) return null
        if (response.code !== 200) {
          setLoadError(response.message || '加载失败，请重试')
          return response
        }
        setApplied(filter)
        setRows(response.data.map((item) => ({ ...item, key: item.id })))
        setTotal(response.meta?.total ?? response.data.length)
        setPage(targetPage)
        setPageSize(targetSize)
        setLoaded(true)
        return response
      } catch {
        if (id === requestId.current) setLoadError('加载失败，请重新查询')
        return null
      } finally {
        if (id === requestId.current) setLoading(false)
      }
    },
    [filterBatchNo, filterRange, filterType, includeVoided, setPage, setPageSize],
  )

  useEffect(() => {
    if (!productCode) return
    // 推迟到微任务，避免 effect 内同步 setState 触发级联渲染
    void Promise.resolve().then(() => loadRows(page, pageSize, productCode, applied))
    // 初始加载与产品切换时拉取；筛选条件只在点击查询时生效
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [productCode, refreshVersion])

  const handleQuery = () => {
    void loadRows(1, pageSize, productCode)
  }

  const handleReset = () => {
    setFilterBatchNo('')
    setFilterType(undefined)
    setFilterRange(null)
    setIncludeVoided(false)
    void loadRows(1, pageSize, productCode, EMPTY_LIST_FILTER)
  }

  // 勾选"含已作废"立即按新口径重新拉取
  const handleIncludeVoidedChange = (checked: boolean) => {
    setIncludeVoided(checked)
    void loadRows(1, pageSize, productCode, {
      batchNo: filterBatchNo,
      type: filterType,
      range: filterRange,
      includeVoided: checked,
    })
  }

  // 导出与列表同筛选口径；相对路径经前端代理下载（带会话 Cookie）
  const exportUrl = () => {
    const params = new URLSearchParams()
    params.set('product', productCode)
    if (applied.batchNo.trim()) params.set('batch_no', applied.batchNo.trim())
    if (applied.type) params.set('anomaly_type', applied.type)
    if (applied.range?.[0]) params.set('date_from', applied.range[0].format('YYYY-MM-DD'))
    if (applied.range?.[1]) params.set('date_to', applied.range[1].format('YYYY-MM-DD'))
    if (applied.includeVoided) params.set('include_voided', 'true')
    return `/api/v1/production/schedule-anomalies/export?${params.toString()}`
  }

  const closeVoid = () => {
    setVoidTarget(null)
    setVoidReason('')
  }

  const handleVoid = async () => {
    if (!voidTarget) return
    setVoiding(true)
    try {
      const response = await voidScheduleAnomaly(voidTarget.id, voidReason.trim())
      if (response.code !== 200) {
        message.error(response.message || '作废失败，请重试')
        return
      }
      message.success('异常已作废')
      closeVoid()
      await onChanged?.()
      await loadRows(page, pageSize, productCode, applied)
    } finally {
      setVoiding(false)
    }
  }

  const tableColumns = useMemo<ColumnsType<TableRow>>(() => {
    const columns: ColumnsType<TableRow> = [
      {
        title: '类型',
        dataIndex: 'anomaly_type',
        key: 'anomaly_type',
        width: 90,
        render: (value: ScheduleAnomalyType, row) => (
          <Space size={4}>
            <Tag color={ANOMALY_TYPE_COLORS[value] ?? 'default'} style={{ marginRight: 0 }}>
              {row.anomaly_type_label}
            </Tag>
            {row.voided_at && (
              <Tooltip
                title={`作废原因：${row.void_reason || '—'}${
                  row.updated_by_name ? `（${row.updated_by_name} ${dayjs(row.voided_at).format('MM-DD HH:mm')}）` : ''
                }`}
              >
                <Tag style={{ marginRight: 0 }}>已作废</Tag>
              </Tooltip>
            )}
          </Space>
        ),
      },
      {
        title: '阶段',
        dataIndex: 'stage_label',
        key: 'stage_label',
        width: 72,
        render: (v?: string | null) => v || '—',
      },
      {
        title: '批号',
        dataIndex: 'batch_no',
        key: 'batch_no',
        width: 130,
        render: (v?: string | null) => v || '—',
      },
      {
        title: '罐号',
        dataIndex: 'tank_no',
        key: 'tank_no',
        width: 90,
        render: (v?: string | null) => v || '—',
      },
      {
        title: '发生日期',
        dataIndex: 'event_date',
        key: 'event_date',
        width: 100,
        render: (v?: string | null) => v || '—',
      },
      {
        title: '原因',
        dataIndex: 'reason',
        key: 'reason',
        ellipsis: { showTitle: false },
        render: (v: string) =>
          v ? (
            <Tooltip title={v} placement="topLeft">
              {v}
            </Tooltip>
          ) : (
            '—'
          ),
      },
      {
        title: '备注',
        dataIndex: 'remark',
        key: 'remark',
        ellipsis: { showTitle: false },
        render: (v?: string | null) =>
          v ? (
            <Tooltip title={v} placement="topLeft">
              {v}
            </Tooltip>
          ) : (
            '—'
          ),
      },
      {
        title: '登记人',
        dataIndex: 'created_by_name',
        key: 'created_by_name',
        width: 100,
        render: (v?: string | null) => v || '—',
      },
      {
        title: '登记时间',
        dataIndex: 'created_at',
        key: 'created_at',
        width: 130,
        render: (v?: string | null) => (v ? dayjs(v).format('YYYY-MM-DD HH:mm') : '—'),
      },
      {
        title: '最后修改',
        dataIndex: 'updated_at',
        key: 'updated_at',
        width: 170,
        render: (v: string | null | undefined, row) => {
          if (!v || v === row.created_at) return '—'
          return `${row.updated_by_name || '—'} ${dayjs(v).format('MM-DD HH:mm')}`
        },
      },
    ]
    if (canOperate) {
      columns.push({
        title: '操作',
        key: 'actions',
        width: 120,
        fixed: 'right',
        render: (_: unknown, row) =>
          row.voided_at ? (
            '—'
          ) : (
            <Space size={0}>
              <Button type="link" size="small" onClick={() => setEditing(row)}>
                修改
              </Button>
              <Button type="link" size="small" danger onClick={() => setVoidTarget(row)}>
                作废
              </Button>
            </Space>
          ),
      })
    }
    return showHeader ? columns.filter(c => !['remark', 'created_by_name', 'created_at', 'updated_at'].includes(String(c.key))) : columns
  }, [canOperate, showHeader])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {showHeader && (
        <Text strong style={{ fontSize: 16 }}>
          {visibleProducts.find((item) => item.key === productCode)?.label ?? ''}
          异常台账
        </Text>
      )}

      <Space wrap size={8}>
        <Input
          allowClear
          placeholder="批号"
          style={{ width: 160 }}
          value={filterBatchNo}
          onChange={(event) => setFilterBatchNo(event.target.value)}
          onPressEnter={handleQuery}
        />
        <Select
          allowClear
          placeholder="异常类型"
          style={{ width: 130 }}
          value={filterType}
          onChange={(next: ScheduleAnomalyType | undefined) => setFilterType(next)}
          options={ANOMALY_TYPE_OPTIONS}
        />
        <DatePicker.RangePicker
          value={filterRange}
          onChange={(range) => setFilterRange(range)}
        />
        <Checkbox
          checked={includeVoided}
          onChange={(event) => handleIncludeVoidedChange(event.target.checked)}
        >
          含已作废
        </Checkbox>
        <Button onClick={handleQuery}>查询</Button>
        <Button onClick={handleReset}>重置</Button>
        {canOperate && !externalRegistration && (
          <Button type="primary" onClick={() => setRegisterOpen(true)}>
            登记异常
          </Button>
        )}
        {canExport && <Button
          icon={<DownloadOutlined />}
          href={exportUrl()}
          data-testid="anomaly-ledger-export"
        >
          导出 Excel
        </Button>}
      </Space>

      <Table
        size="middle"
        loading={loading}
        rowKey="key"
        dataSource={rows}
        columns={tableColumns}
        expandable={showHeader ? {
          columnTitle: '登记信息',
          columnWidth: 84,
          expandedRowRender: row => <Space wrap size={24}>
            <Text>登记人　{row.created_by_name || '—'}</Text>
            <Text>登记时间　{row.created_at ? dayjs(row.created_at).format('YYYY-MM-DD HH:mm') : '—'}</Text>
            <Text>最后修改　{row.updated_by_name || ''} {row.updated_at && row.updated_at !== row.created_at ? dayjs(row.updated_at).format('YYYY-MM-DD HH:mm') : '—'}</Text>
            <Text>备注　{row.remark || '—'}</Text>
            {row.voided_at && <Text>作废原因　{row.void_reason}</Text>}
          </Space>,
        } : undefined}
        scroll={{ x: 'max-content' }}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          showTotal: (count: number) => `共 ${count} 条`,
          onChange: (nextPage: number, nextSize: number) => {
            void loadRows(nextPage, nextSize, productCode, applied)
          },
        }}
        locale={{
          emptyText: loadError
            ? loadError
            : loaded
              ? '当前筛选无异常记录'
              : '加载中…',
        }}
      />

      <ScheduleAnomalyFormModal
        productCode={productCode}
        open={registerOpen}
        onCancel={() => setRegisterOpen(false)}
        onSaved={async () => {
          setRegisterOpen(false)
          await loadRows(page, pageSize, productCode, applied)
        }}
      />
      <ScheduleAnomalyFormModal
        productCode={productCode}
        record={editing}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onSaved={async () => {
          setEditing(null)
          await onChanged?.()
          await loadRows(page, pageSize, productCode, applied)
        }}
      />

      {/* 作废是高风险操作：说明对象与影响，并要求填写作废原因 */}
      <Modal
        title="作废异常"
        open={voidTarget !== null}
        onCancel={closeVoid}
        onOk={handleVoid}
        okText="确认作废"
        okButtonProps={{ danger: true, disabled: !voidReason.trim() }}
        confirmLoading={voiding}
        destroyOnHidden
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <Text>
            将作废 {voidTarget?.event_date} 的「{voidTarget?.anomaly_type_label}」异常记录
            {voidTarget?.batch_no ? `（批号 ${voidTarget.batch_no}）` : ''}。作废后它不再用来说明
            排产变动，也不再出现在默认列表里；记录本身和作废原因会保留，不能恢复。
          </Text>
          <Input.TextArea
            rows={2}
            maxLength={255}
            value={voidReason}
            onChange={(event) => setVoidReason(event.target.value)}
            placeholder="作废原因（必填），如：登记重复"
          />
        </div>
      </Modal>
    </div>
  )
}
