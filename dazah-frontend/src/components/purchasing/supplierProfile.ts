import type { SupplierResponse } from '@/types/purchasing'

export const supplierProfileFields = [
  { key: 'supplier_code', label: '供应商编码', summary: true },
  { key: 'supplier_name', label: '供应商全称', summary: true },
  { key: 'short_name', label: '供应商简称', summary: true },
  { key: 'credit_code', label: '统一社会信用代码', summary: true },
  { key: 'business_scope', label: '营业范围', summary: true },
  { key: 'business_model', label: '经营模式', summary: false },
  { key: 'registered_address', label: '注册地址', summary: false },
  { key: 'bank_name', label: '银行名称', summary: false },
  { key: 'bank_branch_name', label: '开户行名称', summary: false },
  { key: 'bank_account', label: '银行账号', summary: false },
  { key: 'account_name', label: '账户名称', summary: false },
  { key: 'bank_line_number', label: '银行行号', summary: false },
  { key: 'bank_province', label: '银行省份', summary: false },
  { key: 'bank_city', label: '银行城市', summary: false },
  { key: 'contact_name', label: '联系人', summary: false },
  { key: 'contact_phone', label: '联系方式', summary: false },
] as const

export type SupplierProfileKey = (typeof supplierProfileFields)[number]['key']

export function supplierProfileValue(record: SupplierResponse, key: SupplierProfileKey) {
  const typed = record[key as keyof SupplierResponse]
  if (typeof typed === 'string' && typed.trim()) return typed.trim()
  const label = supplierProfileFields.find((field) => field.key === key)?.label
  const raw = label ? record.raw_data?.[label] : undefined
  if (raw === null || raw === undefined || raw === '') return ''
  return String(raw)
}

export function supplierProfileForm(record: SupplierResponse) {
  return Object.fromEntries(
    supplierProfileFields.map((field) => [field.key, supplierProfileValue(record, field.key)]),
  ) as Record<SupplierProfileKey, string>
}
