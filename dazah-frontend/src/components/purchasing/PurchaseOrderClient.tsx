'use client'

import { useMemo, useState, useTransition } from 'react'
import { useRouter } from 'next/navigation'
import { App, Button, Select, Space, Table, Tag } from 'antd'
import type { TableProps } from 'antd'
import {
  DownloadOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons'
import { exportPurchaseOrdersExcel } from '@/lib/api/purchasing'
import { formatMoney, formatUnitPrice, sumMoney } from '@/lib/purchasing/decimal'
import { useListUrlState } from '@/lib/useListUrlState'
import type {
  PurchaseOrderLineResponse,
  PurchaseRequestCategory,
} from '@/types/purchasing'
import {
  purchaseCategories,
  purchaseCategoryLabels,
  usesMaterialFields,
} from './purchaseRequestConstants'

type PurchaseOrderFilters = Parameters<typeof exportPurchaseOrdersExcel>[0]

type PurchaseOrderClientProps = {
  filters: PurchaseOrderFilters
  page: number
  pageSize: number
  records: PurchaseOrderLineResponse[] | null
  total: number
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export function PurchaseOrderClient({
  filters,
  page,
  pageSize,
  records,
  total,
}: PurchaseOrderClientProps) {
  const { message } = App.useApp()
  const router = useRouter()
  const { setListQuery } = useListUrlState()
  const [loading, startTransition] = useTransition()
  const [exporting, setExporting] = useState(false)

  const { category: selectedCategory, year, month } = filters
  const selectedCategoryLabel = selectedCategory
    ? purchaseCategoryLabels[selectedCategory]
    : '全部类别'
  const isUrgent = selectedCategory === 'urgent'
  const selectedMaterialFields = selectedCategory
    ? isUrgent
      ? null
      : usesMaterialFields(selectedCategory)
    : null

  const totalAmount = useMemo(
    () => records === null ? null : sumMoney(records.map((record) => record.total_amount)),
    [records]
  )

  const refresh = () => startTransition(() => router.refresh())

  const handleSearch = (draft: PurchaseOrderFilters) => {
    if (
      page === 1
      && draft.category === selectedCategory
      && draft.year === year
      && draft.month === month
    ) {
      refresh()
      return
    }
    startTransition(() => {
      setListQuery({ ...draft, page_size: pageSize }, true)
    })
  }

  const handlePageChange = (nextPage: number) => {
    startTransition(() => {
      setListQuery({
        ...filters,
        page: nextPage,
        page_size: pageSize,
      })
    })
  }

  const handleExport = async () => {
    if (records === null) return
    setExporting(true)
    try {
      const { blob, filename } = await exportPurchaseOrdersExcel(filters)
      downloadBlob(blob, filename)
      message.success('Excel 已导出')
    } catch {
      message.error('Excel 导出失败')
    } finally {
      setExporting(false)
    }
  }

  const columns: TableProps<PurchaseOrderLineResponse>['columns'] = [
    {
      title: '申请日期',
      dataIndex: 'request_date',
      key: 'request_date',
      width: 120,
    },
    {
      title: '采购类别',
      dataIndex: 'category_label',
      key: 'category_label',
      width: 120,
      render: (value: string) => <Tag color="processing">{value}</Tag>,
    },
    {
      title: '申购部门',
      dataIndex: 'request_department',
      key: 'request_department',
      width: 150,
      ellipsis: true,
    },
    ...(isUrgent
      ? [
          {
            title: '申请类型',
            dataIndex: 'item_category',
            key: 'item_category',
            width: 130,
            render: (value: PurchaseRequestCategory) => purchaseCategoryLabels[value] ?? value,
          },
          {
            title: '物料编码/商品名称',
            key: 'material_code_compatibility',
            width: 180,
            ellipsis: true,
            render: (_value: unknown, record: PurchaseOrderLineResponse) => record.material_code || record.product_name,
          },
          {
            title: '物料说明/商品名称',
            key: 'material_description_compatibility',
            width: 190,
            ellipsis: true,
            render: (_value: unknown, record: PurchaseOrderLineResponse) => record.material_description || record.product_name,
          },
          {
            title: '规格型号',
            key: 'rule_model_compatibility',
            width: 170,
            ellipsis: true,
            render: (_value: unknown, record: PurchaseOrderLineResponse) => record.rule_model || record.specification,
          },
        ]
      : selectedMaterialFields === true
      ? [
          {
            title: '物料编码',
            dataIndex: 'material_code',
            key: 'material_code',
            width: 150,
            ellipsis: true,
          },
          {
            title: '物料说明',
            dataIndex: 'material_description',
            key: 'material_description',
            width: 180,
            ellipsis: true,
          },
          {
            title: '规格型号',
            dataIndex: 'rule_model',
            key: 'rule_model',
            width: 150,
            ellipsis: true,
          },
        ]
      : selectedMaterialFields === false
        ? [
            {
              title: '商品名称',
              dataIndex: 'product_name',
              key: 'product_name',
              width: 170,
              ellipsis: true,
            },
            {
              title: '规格',
              dataIndex: 'specification',
              key: 'specification',
              width: 130,
              ellipsis: true,
            },
          ]
        : [
            {
              title: '物料编码/商品名称',
              key: 'material_code_compatibility',
              width: 180,
              ellipsis: true,
              render: (_value: unknown, record: PurchaseOrderLineResponse) =>
                record.material_code || record.product_name,
            },
            {
              title: '物料说明/商品名称',
              key: 'material_description_compatibility',
              width: 190,
              ellipsis: true,
              render: (_value: unknown, record: PurchaseOrderLineResponse) =>
                record.material_description || record.product_name,
            },
            {
              title: '规格型号',
              key: 'rule_model_compatibility',
              width: 170,
              ellipsis: true,
              render: (_value: unknown, record: PurchaseOrderLineResponse) =>
                record.rule_model || record.specification,
            },
          ]),
    {
      title: '用途',
      dataIndex: 'purpose',
      key: 'purpose',
      width: 150,
      ellipsis: true,
    },
    {
      title: '材质',
      dataIndex: 'material',
      key: 'material',
      width: 110,
      ellipsis: true,
    },
    {
      title: '品牌',
      dataIndex: 'brand',
      key: 'brand',
      width: 110,
      ellipsis: true,
    },
    {
      title: '数量',
      dataIndex: 'quantity',
      key: 'quantity',
      width: 90,
    },
    {
      title: '单位',
      dataIndex: 'unit',
      key: 'unit',
      width: 80,
    },
    {
      title: '单价',
      dataIndex: 'unit_price',
      key: 'unit_price',
      width: 110,
      ellipsis: true,
      render: formatUnitPrice,
    },
    {
      title: '金额',
      dataIndex: 'total_amount',
      key: 'total_amount',
      width: 110,
      ellipsis: true,
      render: formatMoney,
    },
    {
      title: '备注',
      dataIndex: 'remarks',
      key: 'remarks',
      width: 180,
      ellipsis: true,
    },
  ]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="mb-2 text-[13px] text-[var(--color-stone)]">
            采购管理 / 采购订单
          </p>
          <h1 className="mb-2 text-[22px] font-semibold text-[var(--color-charcoal)]">
            采购订单月度汇总
          </h1>
          <Space size="small" wrap>
            <Tag color="processing">{selectedCategoryLabel}</Tag>
            <Tag>{year}年{month}月</Tag>
            <Tag color="success">已通过申请</Tag>
          </Space>
        </div>
        <Space wrap>
          <Button
            icon={<ReloadOutlined />}
            loading={loading}
            onClick={refresh}
          >
            刷新
          </Button>
          <Button
            type="primary"
            icon={<DownloadOutlined />}
            loading={exporting}
            disabled={records === null}
            onClick={handleExport}
          >
            导出 Excel
          </Button>
        </Space>
      </div>

      <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)]">
        <PurchaseOrderFilterForm
          key={`${selectedCategory ?? 'all'}:${year}:${month}`}
          filters={filters}
          loading={loading}
          onSearch={handleSearch}
        />

        <div className="grid gap-3 border-b border-[var(--color-hairline-soft)] px-4 py-3 md:grid-cols-3">
          <div>
            <p className="text-[12px] text-[var(--color-stone)]">明细行数</p>
            <p className="text-[18px] font-semibold text-[var(--color-charcoal)]">
              {records === null ? '—' : total}
            </p>
          </div>
          <div>
            <p className="text-[12px] text-[var(--color-stone)]">当前页金额</p>
            <p className="text-[18px] font-semibold text-[var(--color-charcoal)]">
              {totalAmount ?? '—'}
            </p>
          </div>
          <div>
            <p className="text-[12px] text-[var(--color-stone)]">汇总范围</p>
            <p className="text-[18px] font-semibold text-[var(--color-charcoal)]">
              整月申请明细
            </p>
          </div>
        </div>

        <Table
          columns={columns}
          dataSource={records ?? []}
          rowKey="item_id"
          loading={loading}
          scroll={{ x: 1580 }}
          pagination={records !== null && {
            current: page,
            pageSize,
            total,
            showSizeChanger: false,
            showTotal: (value) => `共 ${value} 条`,
            onChange: handlePageChange,
          }}
          locale={{
            emptyText: records === null
              ? '采购订单汇总加载失败，请刷新重试'
              : '暂无符合条件的已通过采购申请明细',
          }}
        />
      </section>
    </div>
  )
}

function PurchaseOrderFilterForm({ filters, loading, onSearch }: {
  filters: PurchaseOrderFilters
  loading: boolean
  onSearch: (draft: PurchaseOrderFilters) => void
}) {
  const [draft, setDraft] = useState(filters)
  const currentYear = new Date().getFullYear()
  const years = Array.from({ length: 9 }, (_, index) => currentYear - 4 + index)
  if (!years.includes(filters.year)) years.push(filters.year)
  const yearOptions = years.sort((left, right) => left - right).map(
    (value) => ({ label: `${value}年`, value }),
  )

  return (
    <form
      className="grid gap-4 border-b border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-4 py-4 md:grid-cols-[minmax(180px,240px)_160px_160px_auto]"
      onSubmit={(event) => {
        event.preventDefault()
        if (!loading) onSearch(draft)
      }}
    >
      <div>
        <label htmlFor="purchase-order-category" className="mb-2 block text-[13px] font-medium text-[var(--color-charcoal)]">
          采购类别
        </label>
        <Select<PurchaseRequestCategory | 'all'>
          id="purchase-order-category"
          className="w-full"
          value={draft.category ?? 'all'}
          options={[
            { label: '全部类别', value: 'all' },
            ...purchaseCategories.map((category) => ({
              label: purchaseCategoryLabels[category],
              value: category,
            })),
          ]}
          disabled={loading}
          onChange={(category) => setDraft({ ...draft, category: category === 'all' ? undefined : category })}
        />
      </div>
      <div>
        <label htmlFor="purchase-order-year" className="mb-2 block text-[13px] font-medium text-[var(--color-charcoal)]">
          年份
        </label>
        <Select<number>
          id="purchase-order-year"
          className="w-full"
          value={draft.year}
          options={yearOptions}
          disabled={loading}
          onChange={(year) => setDraft({ ...draft, year })}
        />
      </div>
      <div>
        <label htmlFor="purchase-order-month" className="mb-2 block text-[13px] font-medium text-[var(--color-charcoal)]">
          月份
        </label>
        <Select<number>
          id="purchase-order-month"
          className="w-full"
          value={draft.month}
          options={Array.from({ length: 12 }, (_, index) => ({
            label: `${index + 1}月`,
            value: index + 1,
          }))}
          disabled={loading}
          onChange={(month) => setDraft({ ...draft, month })}
        />
      </div>
      <div className="flex items-end">
        <Button
          type="primary"
          htmlType="submit"
          icon={<SearchOutlined />}
          loading={loading}
        >
          查询
        </Button>
      </div>
    </form>
  )
}
