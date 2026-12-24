'use client'

import { PageCsvExport } from '@/components/shared/PageCsvExport'
import { useMemo, useState } from 'react'
import { App, Button, Form, Input, Modal, Table } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import type { TableProps } from 'antd'
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { updateSupplierProfile } from '@/actions/purchasing'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { fetchSuppliers } from '@/lib/api/purchasing'
import type { SupplierResponse } from '@/types/purchasing'
import { useAuthStore } from '@/stores/auth'
import { useListUrlState } from '@/lib/useListUrlState'
import {
  supplierProfileFields,
  supplierProfileForm,
  supplierProfileValue,
  type SupplierProfileKey,
} from './supplierProfile'

const { Search } = Input

const detailRows: Array<SupplierProfileKey | [SupplierProfileKey, SupplierProfileKey]> = [
  ['supplier_code', 'supplier_name'],
  ['short_name', 'credit_code'],
  ['contact_name', 'contact_phone'],
  ['business_model', 'registered_address'],
  'business_scope',
  ['bank_name', 'bank_branch_name'],
  ['bank_account', 'account_name'],
  ['bank_line_number', 'bank_province'],
  'bank_city',
]

type SupplierManagementClientProps = {
  initialRecords: SupplierResponse[]
  initialTotal: number
  initialColumns: string[]
  initialLoadFailed?: boolean
}

function displayValue(value: string) {
  return value || '-'
}

function fieldLabel(key: SupplierProfileKey) {
  return supplierProfileFields.find((field) => field.key === key)?.label ?? key
}

export function SupplierManagementClient({
  initialRecords,
  initialTotal,
  initialLoadFailed = false,
}: SupplierManagementClientProps) {
  const { message } = App.useApp()
  const { page, pageSize, params, setListQuery } = useListUrlState(20)
  const canEdit = useAuthStore((state) => state.hasPagePermission('purchasing:supplier', 'operate'))
  const [records, setRecords] = useState(initialRecords)
  const [total, setTotal] = useState(initialTotal)
  const [keyword, setKeyword] = useState(params.get('keyword') || '')
  const [supplierName, setSupplierName] = useState(params.get('supplier_name') || '')
  const [loading, setLoading] = useState(false)
  const [active, setActive] = useState<SupplierResponse | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm<Record<SupplierProfileKey, string>>()

  const applyFilter = (nextKeyword: string, nextName: string) => {
    const keywordValue = nextKeyword.trim()
    const nameValue = nextName.trim()
    setKeyword(keywordValue)
    setSupplierName(nameValue)
    setListQuery(
      {
        keyword: keywordValue || null,
        supplier_name: nameValue || null,
        material_name: null,
        purchase_category: null,
      },
      true,
    )
  }

  const showAll = () => {
    setKeyword('')
    setSupplierName('')
    setListQuery(
      {
        keyword: null,
        supplier_name: null,
        material_name: null,
        purchase_category: null,
        page: 1,
      },
      true,
    )
  }

  const openRecord = (record: SupplierResponse) => {
    setActive(record)
    form.setFieldsValue(supplierProfileForm(record))
  }

  const saveProfile = async () => {
    if (!active) return
    const values = await form.validateFields()
    setSaving(true)
    try {
      const result = await updateSupplierProfile(active.id, values)
      const response = unwrapServerActionResult(result)
      if (response.code < 200 || response.code >= 300 || !response.data) {
        message.error(response.message || '供应商保存失败')
        return
      }
      message.success('供应商资料已保存')
      const saved = response.data
      setRecords((current) => current.map((item) => (item.id === saved.id ? saved : item)))
      setActive(saved)
    } catch (error: unknown) {
      message.error(getActionErrorMessage(error, '供应商保存'))
    } finally {
      setSaving(false)
    }
  }

  const tableColumns = useMemo<TableProps<SupplierResponse>['columns']>(
    () =>
      supplierProfileFields
        .filter((field) => field.summary)
        .map((field) => ({
          title: field.label,
          key: field.key,
          ellipsis: true,
          width: field.key === 'business_scope' ? 320 : 180,
          render: (_value: unknown, record: SupplierResponse) =>
            displayValue(supplierProfileValue(record, field.key)),
        })),
    [],
  )

  const renderCell = (key: SupplierProfileKey) => (
    <Form.Item
      name={key}
      noStyle
      rules={key === 'supplier_name' ? [{ required: true, message: '请填写供应商全称' }] : undefined}
    >
      {key === 'business_scope' ? <Input.TextArea autoSize={{ minRows: 2, maxRows: 4 }} /> : <Input />}
    </Form.Item>
  )

  return (
    <div className="space-y-4">
      <div>
        <p className="mb-1 text-[13px] text-[var(--color-stone)]">采购管理 / 供应商管理</p>
        <h1 className="text-[22px] font-semibold text-[var(--color-charcoal)]">供应商管理</h1>
      </div>

      {initialLoadFailed && (
        <Alert
          showIcon
          type="warning"
          message="供应商清单暂时无法加载"
          description="请确认后端服务和数据库迁移已完成，页面仍可在服务恢复后刷新。"
        />
      )}

      <div className="flex flex-nowrap items-center gap-3">
        <Search
          allowClear
          style={{ width: 360 }}
          placeholder="搜索编码、名称、信用代码或银行账号"
          value={keyword}
          onChange={(event) => {
            const value = event.target.value
            setKeyword(value)
            if (!value) applyFilter('', supplierName)
          }}
          onSearch={(value) => applyFilter(value, supplierName)}
        />
        <Input
          allowClear
          style={{ width: 220 }}
          placeholder="供应商全称"
          value={supplierName}
          onChange={(event) => {
            const value = event.target.value
            setSupplierName(value)
            if (!value && params.get('supplier_name')) applyFilter(keyword, '')
          }}
          onPressEnter={() => applyFilter(keyword, supplierName)}
        />
        <Button type="primary" icon={<SearchOutlined />} onClick={() => applyFilter(keyword, supplierName)}>
          检索
        </Button>
        <PageCsvExport rows={records} name="供应商清单" fields={{ supplier_code: "供应商编码", supplier_name: "供应商全称" }} />
        <Button icon={<ReloadOutlined />} loading={loading} onClick={showAll}>
          刷新
        </Button>
      </div>

      <Table<SupplierResponse>
        className="supplier-sheet-table"
        bordered
        size="middle"
        columns={tableColumns}
        dataSource={records}
        loading={loading}
        rowKey="id"
        scroll={{ x: 980 }}
        onRow={(record) => ({ onClick: () => openRecord(record), style: { cursor: 'pointer' } })}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          showTotal: (value) => `共 ${value} 家`,
          onChange: (nextPage, nextPageSize) =>
            setListQuery({ page: nextPageSize !== pageSize ? 1 : nextPage, page_size: nextPageSize }),
        }}
      />
      <style jsx global>{`
        .supplier-sheet-table .ant-table-thead > tr > th {
          background: var(--color-surface-soft);
          color: var(--color-charcoal);
          font-size: 13px;
          font-weight: 600;
          text-align: center;
          border-color: var(--color-hairline) !important;
        }
        .supplier-sheet-table .ant-table-tbody > tr > td {
          background: var(--color-canvas);
          border-color: var(--color-hairline) !important;
          color: var(--color-charcoal);
          font-size: 13px;
        }
        .supplier-sheet-table .ant-table-tbody > tr.ant-table-row:nth-child(even) > td {
          background: color-mix(in srgb, var(--color-canvas), var(--color-surface-soft));
        }
        .supplier-sheet-table .ant-table-tbody > tr.ant-table-row:hover > td {
          background: var(--color-primary-soft) !important;
        }
      `}</style>

      <Modal
        title={active ? supplierProfileValue(active, 'supplier_name') || '供应商' : '供应商'}
        open={active !== null}
        width={980}
        centered
        okText="保存"
        cancelText="关闭"
        confirmLoading={saving}
        okButtonProps={{ disabled: !canEdit }}
        onCancel={() => setActive(null)}
        onOk={() => void saveProfile()}
      >
        {!canEdit ? (
          <Alert className="mb-3" type="info" showIcon message="当前账号只能查看，不能修改供应商资料。" />
        ) : null}
        <Form form={form} component={false} disabled={!canEdit}>
          <table className="w-full border-collapse text-[13px]">
            <tbody>
              {detailRows.map((row) => {
                if (typeof row === 'string') {
                  return (
                    <tr key={row}>
                      <th className="w-[128px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-3 py-2 text-left font-medium">
                        {fieldLabel(row)}
                      </th>
                      <td className="border border-[var(--color-hairline)] px-3 py-2" colSpan={3}>
                        {renderCell(row)}
                      </td>
                    </tr>
                  )
                }
                const [left, right] = row
                if (left === right) {
                  return (
                    <tr key={left}>
                      <th className="w-[128px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-3 py-2 text-left font-medium">
                        {fieldLabel(left)}
                      </th>
                      <td className="border border-[var(--color-hairline)] px-3 py-2" colSpan={3}>
                        {renderCell(left)}
                      </td>
                    </tr>
                  )
                }
                return (
                  <tr key={`${left}-${right}`}>
                    <th className="w-[128px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-3 py-2 text-left font-medium">
                      {fieldLabel(left)}
                    </th>
                    <td className="w-[34%] border border-[var(--color-hairline)] px-3 py-2">{renderCell(left)}</td>
                    <th className="w-[128px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-3 py-2 text-left font-medium">
                      {fieldLabel(right)}
                    </th>
                    <td className="border border-[var(--color-hairline)] px-3 py-2">{renderCell(right)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </Form>
      </Modal>
    </div>
  )
}
