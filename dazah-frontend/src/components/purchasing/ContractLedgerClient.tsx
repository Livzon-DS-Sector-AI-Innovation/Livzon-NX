'use client'

import { useMemo, useState } from 'react'
import { App, Button, DatePicker, Empty, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  createProcurementContractLedger,
  deleteProcurementContractLedger,
} from '@/actions/purchasing'
import { fetchContractLedger } from '@/lib/api/purchasing'
import type { ContractLedgerListResponse, ContractLedgerRow } from '@/types/purchasing'

const PAGE_SIZE = 20
const VISIBLE_YEAR_COUNT = 5

type ContractLedgerClientProps = {
  initialResponse: ContractLedgerListResponse | null
  initialLoadFailed?: boolean
}

function displayDate(row: ContractLedgerRow) {
  return row.signed_on_text || row.signed_on || '-'
}

function displayUntaxedAmount(value: string) {
  const text = value.trim().replace(/[￥¥,\s]/g, '')
  if (!text) return '-'
  const amount = Number(text)
  if (!Number.isFinite(amount)) return value
  return (Math.round(amount * 100) / 100).toFixed(2)
}

export function ContractLedgerClient({
  initialResponse,
  initialLoadFailed = false,
}: ContractLedgerClientProps) {
  const { message } = App.useApp()
  const [createForm] = Form.useForm()
  const [createOpen, setCreateOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const initialMeta = initialResponse?.meta ?? null
  const [rows, setRows] = useState(initialResponse?.data ?? [])
  const [total, setTotal] = useState(Number(initialMeta?.total ?? 0))
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(false)
  const [loadFailed, setLoadFailed] = useState(initialLoadFailed)
  const [configured, setConfigured] = useState(initialMeta?.configured ?? false)
  const [years, setYears] = useState<number[]>(initialMeta?.years ?? [])
  const [months, setMonths] = useState<number[]>(initialMeta?.months ?? [])
  const [signers, setSigners] = useState<string[]>(initialMeta?.signers ?? [])
  const [selectedYear, setSelectedYear] = useState<number | null>(
    initialMeta?.selected_year ?? null,
  )
  const [allYears, setAllYears] = useState(initialMeta?.all_years ?? false)
  const [month, setMonth] = useState<number | undefined>()
  const [signer, setSigner] = useState<string | undefined>()
  const [contractName, setContractName] = useState('')
  const [counterparty, setCounterparty] = useState('')
  const [syncedAt, setSyncedAt] = useState(initialMeta?.synced_at ?? null)

  const orderedYears = useMemo(
    () => [...years].sort((left, right) => right - left),
    [years],
  )
  const recentYears = orderedYears.slice(0, VISIBLE_YEAR_COUNT)
  const olderYears = orderedYears.slice(VISIBLE_YEAR_COUNT)
  const olderYear =
    !allYears && selectedYear != null && olderYears.includes(selectedYear)
      ? selectedYear
      : undefined

  const yearLabel = useMemo(() => {
    if (allYears) return '全部年份'
    if (selectedYear) return `${selectedYear} 年`
    return '未同步'
  }, [allYears, selectedYear])

  const applyResponse = (response: ContractLedgerListResponse, nextPage: number) => {
    const meta = response.meta
    setRows(response.data ?? [])
    setTotal(Number(meta?.total ?? response.data?.length ?? 0))
    setPage(nextPage)
    setConfigured(Boolean(meta?.configured))
    setYears(meta?.years ?? [])
    setMonths(meta?.months ?? [])
    setSigners(meta?.signers ?? [])
    setSelectedYear(meta?.selected_year ?? null)
    setAllYears(Boolean(meta?.all_years))
    setSyncedAt(meta?.synced_at ?? null)
    setLoadFailed(false)
  }

  const loadRows = async (next: {
    page?: number
    year?: number | null
    allYears?: boolean
    month?: number
    signer?: string
    contractName?: string
    counterparty?: string
  }) => {
    const nextPage = next.page ?? 1
    const nextAllYears = next.allYears ?? false
    setLoading(true)
    try {
      const response = await fetchContractLedger({
        page: nextPage,
        page_size: PAGE_SIZE,
        year: nextAllYears ? undefined : next.year ?? undefined,
        all_years: nextAllYears,
        month: next.month,
        signer: next.signer,
        contract_name: next.contractName?.trim() || undefined,
        counterparty: next.counterparty?.trim() || undefined,
      })
      applyResponse(response, nextPage)
    } catch {
      setLoadFailed(true)
    } finally {
      setLoading(false)
    }
  }

  const openCreate = () => {
    if (!configured) {
      message.warning('请先在采购设置的合同台账页签绑定飞书表格')
      return
    }
    createForm.resetFields()
    setCreateOpen(true)
  }

  const submitCreate = async () => {
    const values = await createForm.validateFields()
    const signedOn = dayjs(values.signed_on).format('YYYY-MM-DD')
    setCreating(true)
    try {
      const response = await createProcurementContractLedger({
        signed_on: signedOn,
        contract_name: values.contract_name.trim(),
        counterparty: values.counterparty?.trim() || '',
        contract_number: values.contract_number.trim(),
        total_amount: values.total_amount?.trim() || '',
        amount_excluding_tax: values.amount_excluding_tax?.trim() || '',
        signer: values.signer?.trim() || '',
        remark: values.remark?.trim() || '',
      })
      if (response.code !== 200) {
        message.error(response.message || '新建合同失败')
        return
      }
      message.success('合同已写入飞书台账')
      setCreateOpen(false)
      const year = dayjs(signedOn).year()
      setMonth(undefined)
      await loadRows({
        ...currentFilters,
        page: 1,
        year,
        allYears: false,
        month: undefined,
      })
    } catch {
      message.error('新建合同失败，请稍后重试')
    } finally {
      setCreating(false)
    }
  }

  const currentFilters = {
    year: selectedYear,
    allYears,
    month,
    signer,
    contractName,
    counterparty,
  }

  const removeRow = async (row: ContractLedgerRow) => {
    if (deletingId) return
    setDeletingId(row.id)
    try {
      const response = await deleteProcurementContractLedger(row.id)
      if (response.code !== 200) {
        message.error(response.message || '删除合同失败')
        return
      }
      message.success(response.message || '合同已从飞书台账删除')
      await loadRows(currentFilters)
    } catch {
      message.error('删除合同失败，请稍后重试')
    } finally {
      setDeletingId(null)
    }
  }

  return (
    <div className="space-y-4">
      {loadFailed && (
        <Alert
          type="warning"
          showIcon
          message="合同台账加载失败"
          description="可点击刷新重新加载。"
        />
      )}
      {configured === false && !loadFailed && (
        <Alert
          type="info"
          showIcon
          message="合同台账尚未绑定"
          description="请到采购设置的合同台账页签粘贴飞书电子表格链接，测试并同步。"
        />
      )}
      <section className="overflow-hidden rounded-[16px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] shadow-[0_8px_24px_rgba(15,23,42,0.04)]">
        <div className="flex flex-col gap-4 px-5 py-4">
          <Space wrap>
            <Button
              type={allYears ? 'primary' : 'default'}
              onClick={() => {
                setMonth(undefined)
                void loadRows({ ...currentFilters, page: 1, allYears: true, month: undefined })
              }}
            >
              全部年份
            </Button>
            {recentYears.map((year) => (
              <Button
                key={year}
                type={!allYears && selectedYear === year ? 'primary' : 'default'}
                onClick={() => {
                  setMonth(undefined)
                  void loadRows({
                    ...currentFilters,
                    page: 1,
                    year,
                    allYears: false,
                    month: undefined,
                  })
                }}
              >
                {year}
              </Button>
            ))}
            {olderYears.length > 0 && (
              <Select
                placeholder="更早"
                className="min-w-[108px]"
                value={olderYear}
                options={olderYears.map((year) => ({ value: year, label: String(year) }))}
                onChange={(year: number) => {
                  setMonth(undefined)
                  void loadRows({
                    ...currentFilters,
                    page: 1,
                    year,
                    allYears: false,
                    month: undefined,
                  })
                }}
              />
            )}
          </Space>
          <div className="flex flex-wrap items-center justify-between gap-3">
          <Space wrap>
            <Select
              allowClear
              placeholder="月份"
              className="min-w-[120px]"
              value={month}
              options={months.map((item) => ({ value: item, label: `${item} 月` }))}
              onChange={(value) => {
                setMonth(value)
                void loadRows({ ...currentFilters, page: 1, month: value })
              }}
            />
            <Select
              allowClear
              showSearch
              placeholder="签订人"
              className="min-w-[160px]"
              value={signer}
              options={signers.map((item) => ({ value: item, label: item }))}
              onChange={(value) => {
                setSigner(value)
                void loadRows({ ...currentFilters, page: 1, signer: value })
              }}
            />
            <Input.Search
              allowClear
              className="w-[220px]"
              placeholder="合同名称"
              value={contractName}
              onChange={(event) => setContractName(event.target.value)}
              onSearch={(value) => {
                setContractName(value)
                void loadRows({ ...currentFilters, page: 1, contractName: value })
              }}
            />
            <Input.Search
              allowClear
              className="w-[220px]"
              placeholder="合同对象"
              value={counterparty}
              onChange={(event) => setCounterparty(event.target.value)}
              onSearch={(value) => {
                setCounterparty(value)
                void loadRows({ ...currentFilters, page: 1, counterparty: value })
              }}
            />
          </Space>
          <div className="flex shrink-0 items-center gap-3">
            <span className="text-[13px] text-[var(--color-stone)]">{total} 条</span>
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
              新建
            </Button>
            <Button
              icon={<ReloadOutlined />}
              loading={loading}
              onClick={() => void loadRows({ ...currentFilters, page })}
            >
              刷新
            </Button>
          </div>
          </div>
        </div>
        <Table<ContractLedgerRow>
            className="contract-ledger-table"
            rowKey="id"
            size="large"
            loading={loading}
            dataSource={rows}
            tableLayout="fixed"
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={
                    !configured
                      ? '暂无台账数据'
                      : syncedAt
                        ? '没有匹配的合同'
                        : '请先在采购设置的合同台账页签同步'
                  }
                />
              ),
            }}
            pagination={{
              current: page,
              pageSize: PAGE_SIZE,
              total,
              showSizeChanger: false,
              showTotal: (value) => `共 ${value} 条`,
              onChange: (nextPage) => {
                void loadRows({ ...currentFilters, page: nextPage })
              },
            }}
            columns={[
              {
                title: '签订日期',
                dataIndex: 'signed_on_text',
                className: 'ledger-signed-on',
                width: '10%',
                render: (_, row) => displayDate(row),
              },
              {
                title: '合同名称',
                dataIndex: 'contract_name',
                width: '10%',
                render: (value: string) => (
                  <span className="block whitespace-normal leading-6">{value || '-'}</span>
                ),
              },
              {
                title: '合同对象',
                dataIndex: 'counterparty',
                width: '20.8%',
                render: (value: string) => (
                  <span className="block whitespace-normal leading-6">{value || '-'}</span>
                ),
              },
              {
                title: '合同号',
                dataIndex: 'contract_number',
                width: '12.2%',
                render: (value: string) => (
                  <span className="block break-all whitespace-normal font-medium leading-6 tracking-tight text-[var(--color-charcoal)]">
                    {value || '-'}
                  </span>
                ),
              },
              {
                title: '合同总价',
                dataIndex: 'total_amount',
                width: '11%',
                align: 'right',
                render: (value: string) => (
                  <span className="tabular-nums">{value || '-'}</span>
                ),
              },
              {
                title: '合同列不含税金额',
                dataIndex: 'amount_excluding_tax',
                width: '11%',
                align: 'right',
                render: (value: string) => (
                  <span className="tabular-nums">{displayUntaxedAmount(value || '')}</span>
                ),
              },
              {
                title: '签订人',
                dataIndex: 'signer',
                width: '8%',
                render: (value: string) => value || '-',
              },
              {
                title: '备注',
                dataIndex: 'remark',
                width: '9%',
                render: (value: string) => (
                  <span className="block whitespace-normal leading-6 text-[var(--color-steel)]">
                    {value || '-'}
                  </span>
                ),
              },
              {
                title: '操作',
                key: 'actions',
                width: '8%',
                render: (_, row) => (
                  <Popconfirm
                    title="删除这条合同？"
                    description="会同时从飞书台账中删除，删除后不能恢复。"
                    okText="删除"
                    cancelText="取消"
                    okButtonProps={{ danger: true }}
                    onConfirm={() => removeRow(row)}
                  >
                    <Button
                      type="link"
                      danger
                      size="small"
                      style={{ padding: 0 }}
                      loading={deletingId === row.id}
                    >
                      删除
                    </Button>
                  </Popconfirm>
                ),
              },
            ]}
          />
      </section>
      <style jsx global>{`
        .contract-ledger-table .ant-table {
          background: transparent;
        }
        .contract-ledger-table .ant-table-container {
          border-top: 1px solid var(--color-hairline);
        }
        .contract-ledger-table .ant-table-thead > tr > th {
          background: var(--color-surface-soft);
          color: var(--color-charcoal);
          font-size: 13px;
          font-weight: 600;
          letter-spacing: 0.04em;
          padding: 12px 10px !important;
          border-bottom: 1px solid var(--color-hairline);
        }
        .contract-ledger-table .ant-table-thead > tr > th.ledger-signed-on,
        .contract-ledger-table .ant-table-tbody > tr > td.ledger-signed-on {
          padding-left: calc(10px + 1ch) !important;
        }
        .contract-ledger-table .ant-table-tbody > tr > td {
          background: var(--color-canvas);
          padding: 14px 10px !important;
          font-size: 14px;
          line-height: 1.7;
          color: var(--color-charcoal);
          border-bottom: 1px solid var(--color-hairline-soft);
          vertical-align: middle;
        }
        .contract-ledger-table .ant-table-tbody > tr:last-child > td {
          border-bottom: none;
        }
        .contract-ledger-table .ant-table-tbody > tr.ant-table-row:hover > td {
          background: var(--color-primary-soft);
        }
        .contract-ledger-table .ant-table-pagination {
          margin: 20px 24px 8px;
        }
      `}</style>
      <Modal
        title="新建合同"
        open={createOpen}
        confirmLoading={creating}
        okText="写入台账"
        cancelText="取消"
        onCancel={() => setCreateOpen(false)}
        onOk={() => void submitCreate()}
      >
        <Form form={createForm} layout="vertical" className="mt-4">
          <Form.Item
            name="signed_on"
            label="签订日期"
            rules={[{ required: true, message: '请选择签订日期' }]}
          >
            <DatePicker className="w-full" />
          </Form.Item>
          <Form.Item
            name="contract_name"
            label="合同名称"
            rules={[{ required: true, message: '请填写合同名称' }]}
          >
            <Input />
          </Form.Item>
          <Form.Item name="counterparty" label="合同对象">
            <Input />
          </Form.Item>
          <Form.Item
            name="contract_number"
            label="合同号"
            rules={[{ required: true, message: '请填写合同号' }]}
          >
            <Input />
          </Form.Item>
          <Form.Item name="total_amount" label="合同总价">
            <Input placeholder="例如 94000" />
          </Form.Item>
          <Form.Item name="amount_excluding_tax" label="合同列不含税金额">
            <Input />
          </Form.Item>
          <Form.Item name="signer" label="签订人">
            <Input />
          </Form.Item>
          <Form.Item name="remark" label="备注">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
