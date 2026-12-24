'use client'

import { useMemo, useState } from 'react'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import dayjs from 'dayjs'
import type { Dayjs } from 'dayjs'
import { App, Button, DatePicker, Input, InputNumber, Select, Space, Upload } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import { DownloadOutlined } from '@ant-design/icons'
import {
  extractProcurementContract,
  generateProcurementContract,
  recallContractGroupMessage,
} from '@/actions/purchasing'
import { fetchSuppliers } from '@/lib/api/purchasing'
import type { ContractCategory, ContractGenerateRequest, SupplierResponse } from '@/types/purchasing'
import { ContractPaper } from './ContractPaper'
import { supplierProfileValue } from './supplierProfile'

type ContractGenerationClientProps = {
  category: ContractCategory
  categoryLabel: string
}

type DraftItem = {
  name: string
  specification: string
  quantity: number | null
  unit: string
  unit_price: number | null
  item_code: string
  manufacturer: string
  department: string
  remarks: string
}

type Question = { field: string; prompt: string }

type AwardCard = {
  supplierName: string
  supplierId?: string
  reason: string
  items: DraftItem[]
}

function downloadBase64File(base64: string, filename: string, contentType: string) {
  const binary = window.atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  const blob = new Blob([bytes], { type: contentType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function emptyItem(): DraftItem {
  return {
    name: '',
    specification: '',
    quantity: null,
    unit: '',
    unit_price: null,
    item_code: '',
    manufacturer: '',
    department: '',
    remarks: '',
  }
}

export function ContractGenerationClient({ category, categoryLabel }: ContractGenerationClientProps) {
  const { canDelete: canRecall } = usePagePermissions()
  const { message } = App.useApp()
  const [files, setFiles] = useState<File[]>([])
  const [reading, setReading] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [recalling, setRecalling] = useState(false)
  const [questions, setQuestions] = useState<Question[]>([])
  const [authorError, setAuthorError] = useState('')
  const [authorLetter, setAuthorLetter] = useState('')
  const [contractDate, setContractDate] = useState<Dayjs>(dayjs())
  const [deliveryTerms, setDeliveryTerms] = useState('')
  const [paymentTerms, setPaymentTerms] = useState('')
  const [installationDays, setInstallationDays] = useState(5)
  const [warrantyMonths, setWarrantyMonths] = useState(12)
  const [responseHours, setResponseHours] = useState(24)
  const [onsiteHours, setOnsiteHours] = useState(48)
  const [maintenanceHours, setMaintenanceHours] = useState(48)
  const [overdueDays, setOverdueDays] = useState(category === 'fixed-assets' ? 2 : 20)
  const [jurisdiction, setJurisdiction] = useState('广东省珠海市金湾区')
  const [attachedDocuments, setAttachedDocuments] = useState('A、B、C')
  const [copies, setCopies] = useState(2)
  const [buyerCopies, setBuyerCopies] = useState(1)
  const [arrivalCondition, setArrivalCondition] = useState('货到验收完成后30')
  const [arrivalRatio, setArrivalRatio] = useState(category === 'fixed-assets' ? 30 : 90)
  const [acceptanceRatio, setAcceptanceRatio] = useState(category === 'fixed-assets' ? 60 : 0)
  const [warrantyRatio, setWarrantyRatio] = useState(10)
  const [warrantyMethod, setWarrantyMethod] = useState(category === 'fixed-assets' ? '电汇' : '承兑')
  const [arrivalMethod, setArrivalMethod] = useState(category === 'fixed-assets' ? '电汇' : '6个月承兑汇票')
  const [items, setItems] = useState<DraftItem[]>([])
  const [highlightFills, setHighlightFills] = useState<string[]>([])
  const [tableWidths, setTableWidths] = useState<number[]>([])
  const [awards, setAwards] = useState<AwardCard[]>([])
  const [supplierId, setSupplierId] = useState<string>()
  const [supplierOptions, setSupplierOptions] = useState<SupplierResponse[]>([])
  const [supplierText, setSupplierText] = useState('')

  const selectedSupplier = useMemo(
    () => supplierOptions.find((item) => item.id === supplierId),
    [supplierId, supplierOptions],
  )

  const searchSuppliers = async (keyword: string) => {
    setSupplierText(keyword)
    if (!keyword.trim()) return
    try {
      const response = await fetchSuppliers({ keyword, page: 1, page_size: 20 })
      setSupplierOptions(response.data ?? [])
    } catch {
      message.error('供应商搜索失败')
    }
  }

  const recognize = async (nextFiles = files) => {
    if (!nextFiles.length) {
      message.warning('请先上传标书、报价表或照片')
      return
    }
    setReading(true)
    const formData = new FormData()
    formData.append('category', category)
    if (supplierId) formData.append('supplier_id', supplierId)
    nextFiles.forEach((file) => formData.append('files', file))
    try {
      const result = await extractProcurementContract(formData)
      if (!result.ok) {
        message.error(result.message)
        return
      }
      const draft = result.draft
      setContractDate(draft.contract_date ? dayjs(draft.contract_date) : dayjs())
      setDeliveryTerms(draft.delivery_terms || '')
      const recognizedPayment = draft.payment_terms || ''
      setPaymentTerms(recognizedPayment)
      const payOnArrival = recognizedPayment.includes('到货前') && recognizedPayment.includes('100%')
      if (payOnArrival) {
        setArrivalCondition('到货前')
        setArrivalMethod('电汇')
        setAcceptanceRatio(0)
        setArrivalRatio(100)
        setWarrantyRatio(0)
        setWarrantyMethod('无')
      }
      if (typeof draft.installation_days === 'number') setInstallationDays(draft.installation_days)
      if (typeof draft.warranty_months === 'number') setWarrantyMonths(draft.warranty_months)
      if (typeof draft.response_hours === 'number') setResponseHours(draft.response_hours)
      if (typeof draft.onsite_hours === 'number') setOnsiteHours(draft.onsite_hours)
      if (typeof draft.maintenance_response_hours === 'number') setMaintenanceHours(draft.maintenance_response_hours)
      if (typeof draft.overdue_days === 'number') setOverdueDays(draft.overdue_days)
      if (draft.jurisdiction) setJurisdiction(draft.jurisdiction)
      if (draft.attached_documents) setAttachedDocuments(draft.attached_documents)
      setItems(
        (draft.items || []).map((item) => ({
          name: item.name || '',
          specification: item.specification || '',
          quantity: item.quantity == null ? null : Number(item.quantity),
          unit: item.unit || '',
          unit_price: item.unit_price == null ? null : Number(item.unit_price),
          item_code: item.item_code || '',
          manufacturer: item.manufacturer || '',
          department: item.department || '',
          remarks: item.remarks || '',
        })),
      )
      setQuestions(result.questions)
      setAwards(
        (result.awards || []).map((award) => ({
          supplierName: award.supplier_name || '',
          supplierId: award.supplier_id || undefined,
          reason: award.reason || '',
          items: (award.items || []).map((item) => ({
            name: item.name || '',
            specification: item.specification || '',
            quantity: item.quantity == null ? null : Number(item.quantity),
            unit: item.unit || '',
            unit_price: item.unit_price == null ? null : Number(item.unit_price),
            item_code: item.item_code || '',
            manufacturer: item.manufacturer || '',
            department: item.department || '',
            remarks: item.remarks || '',
          })),
        })),
      )
      setAuthorLetter(result.authorLetter || '')
      setAuthorError(result.authorError || '')
      if (result.supplierId) {
        setSupplierId(result.supplierId)
        if (result.supplierName) {
          const response = await fetchSuppliers({ supplier_name: result.supplierName, page: 1, page_size: 5 })
          setSupplierOptions(response.data ?? [])
        }
      }
      message.success(result.questions.length ? '已识别，还有内容需要确认' : '标书内容已识别')
    } catch {
      message.error('标书识别失败，请稍后重试')
    } finally {
      setReading(false)
    }
  }

  const updateItem = (index: number, patch: Partial<DraftItem>) => {
    setItems((current) => {
      const next = [...current]
      while (next.length <= index) next.push(emptyItem())
      next[index] = { ...next[index], ...patch }
      return next
    })
  }

  const recallGroupMessage = async () => {
    if (!canRecall) return
    setRecalling(true)
    try {
      const result = await recallContractGroupMessage()
      if (!result.ok) {
        message.error(result.message)
        return
      }
      message.success('已撤回群里的流水消息')
    } catch {
      message.error('撤回群消息失败，请稍后重试')
    } finally {
      setRecalling(false)
    }
  }

  const generate = async () => {
    if (authorError) {
      message.error(authorError)
      return
    }
    const groups = awards.length > 1
      ? awards
      : [{ supplierName: selectedSupplier ? supplierProfileValue(selectedSupplier, 'supplier_name') : '', supplierId, reason: '', items }]
    if (groups.some((group) => !group.supplierId)) {
      message.error('每份合同都要选中供应商。卖方资料从供应商管理读取。')
      return
    }
    const readyItems = groups.flatMap((group) => group.items).filter((item) => item.name.trim() && item.quantity && item.unit_price != null)
    const typedOnPaper = highlightFills.some((item) => item.trim())
    if (!readyItems.length && !typedOnPaper) {
      message.error('请先在合同里填写货物名称、数量和单价')
      return
    }
    setGenerating(true)
    const numbers: string[] = []
    let notifyWarning = ''
    try {
      for (const group of groups) {
        const groupItems = group.items.filter((item) => item.name.trim())
        const paperItems = groupItems.length
          ? groupItems
          : [{ ...emptyItem(), name: '见合同正文', quantity: 1, unit_price: 0 }]
        const sellerName = group.supplierName || '采购'
        const payload = {
          title: `${sellerName}合同`,
          category,
          contract_number: '待分配',
          contract_date: contractDate.format('YYYY-MM-DD'),
          delivery_date: null,
          delivery_terms: deliveryTerms,
          payment_terms: paymentTerms,
          tax_rate: 13,
          supplier_id: group.supplierId,
          assign_contract_number: true,
          notify_contract_group: true,
          seller: {
            name: sellerName,
            representative: '',
            address: '',
            postal_code: '',
            contact_person: '',
            contact_address: '',
            contact_phone: '',
            mobile: '',
            phone: '',
            bank_name: '',
            bank_account: '',
            tax_id: '',
            bank_line_number: '',
            email: '',
          },
          items: paperItems.map((item) => ({
            item_code: item.item_code,
            name: item.name,
            specification: item.specification,
            quality_standard: item.specification,
            manufacturer: item.manufacturer,
            department: item.department,
            quantity: item.quantity || 0,
            unit: item.unit,
            unit_price: item.unit_price || 0,
            amount: null,
            remarks: item.remarks,
          })),
          attached_documents: attachedDocuments,
          installation_days: installationDays,
          warranty_months: warrantyMonths,
          response_hours: responseHours,
          onsite_hours: onsiteHours,
          maintenance_response_hours: maintenanceHours,
          overdue_days: overdueDays,
          jurisdiction,
          copies,
          buyer_copies: buyerCopies,
          arrival_payment_condition: category === 'fixed-assets' ? String(acceptanceRatio) : arrivalCondition,
          arrival_payment_method: arrivalMethod === '转账' || arrivalMethod === '汇款' ? '电汇' : arrivalMethod,
          arrival_payment_ratio: arrivalRatio,
          warranty_payment_ratio: warrantyRatio,
          warranty_payment_method: warrantyMethod,
          highlight_fills: highlightFills,
          table_widths: tableWidths,
        } as ContractGenerateRequest
        const result = await generateProcurementContract(payload)
        if (!result.ok) {
          message.error(result.message)
          return
        }
        downloadBase64File(result.base64, result.filename, result.contentType)
        if (result.contractNumber) numbers.push(result.contractNumber)
        if (result.notifyStatus === 'failed' && result.notifyMessage) {
          notifyWarning = result.notifyMessage
        }
      }
      if (notifyWarning) {
        message.warning(`${numbers.length ? `合同已生成：${numbers.join('、')}。` : ''}${notifyWarning}`)
      } else {
        message.success(numbers.length ? `已生成 ${numbers.length} 份合同：${numbers.join('、')}` : '合同已生成')
      }
    } catch {
      message.error('合同生成失败，请稍后重试')
    } finally {
      setGenerating(false)
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <p className="mb-2 text-[13px] text-[var(--color-stone)]">采购管理 / 合同生成</p>
        <h1 className="mb-2 text-[22px] font-semibold text-[var(--color-charcoal)]">{categoryLabel}合同生成</h1>
        <p className="max-w-[760px] text-[14px] leading-6 text-[var(--color-steel)]">
          上传标书、报价表或照片，系统识别能确定的内容。卖方名称、税号和银行账户以供应商管理里的资料为准。合同号按签订日期和当前账号分配，生成后发到合同群。
        </p>
      </div>

      {authorError ? <Alert type="error" showIcon message={authorError} /> : null}

      <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
        <Upload
          multiple
          accept=".pdf,.doc,.docx,.xlsx,.xlsm,.csv,.png,.jpg,.jpeg,.webp,.bmp"
          beforeUpload={(file) => {
            setFiles((current) => [...current, file])
            return false
          }}
          fileList={files.map((file, index) => ({ uid: `${index}`, name: file.name, status: 'done' }))}
          onRemove={(file) => {
            setFiles((current) => current.filter((item) => item.name !== file.name))
          }}
        >
          <Button>上传标书、报价或照片</Button>
        </Upload>
        <Space className="mt-4">
          <Button type="primary" loading={reading} onClick={() => void recognize()}>
            识别内容
          </Button>
          <span className="text-[13px] text-[var(--color-stone)]">
            {authorLetter ? `当前账号的合同号字母是 ${authorLetter}` : '合同号在生成时确定'}
          </span>
        </Space>
      </section>

      <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
        <div className="grid gap-3 md:grid-cols-2">
          <label className="block text-[13px] text-[var(--color-stone)]">
            供应商
            <Select
              className="mt-1 w-full"
              showSearch
              filterOption={false}
              placeholder="搜索供应商全称或编码"
              value={supplierId}
              onSearch={(value) => void searchSuppliers(value)}
              onChange={setSupplierId}
              options={supplierOptions.map((item) => ({
                value: item.id,
                label: `${supplierProfileValue(item, 'supplier_code')} ${supplierProfileValue(item, 'supplier_name')}`.trim(),
              }))}
              notFoundContent={supplierText ? '没有匹配的供应商' : '输入名称后搜索'}
            />
          </label>
          <label className="block text-[13px] text-[var(--color-stone)]">
            签订日期
            <DatePicker className="mt-1 w-full" value={contractDate} onChange={(value) => value && setContractDate(value)} />
          </label>
          <label className="block text-[13px] text-[var(--color-stone)]">
            交货说明
            <Input className="mt-1" value={deliveryTerms} onChange={(event) => setDeliveryTerms(event.target.value)} />
          </label>
        </div>
        {selectedSupplier ? (
          <p className="mt-3 text-[13px] leading-6 text-[var(--color-steel)]">
            信用代码 {supplierProfileValue(selectedSupplier, 'credit_code') || '未填写'}，开户行{' '}
            {supplierProfileValue(selectedSupplier, 'bank_branch_name') || supplierProfileValue(selectedSupplier, 'bank_name') || '未填写'}
            ，账号 {supplierProfileValue(selectedSupplier, 'bank_account') || '未填写'}。缺的资料请到供应商管理中修改。
          </p>
        ) : null}
      </section>

      {questions.length ? (
        <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
          <h2 className="mb-3 text-[16px] font-semibold">需要确认</h2>
          <div className="space-y-3">
            {questions.map((question) => (
              <p key={question.field} className="text-[13px] leading-6 text-[var(--color-stone)]">
                {question.prompt}
              </p>
            ))}
            <Button onClick={() => void recognize()}>补充文件后重新识别</Button>
          </div>
        </section>
      ) : null}

      {awards.length === 1 ? (
        <p className="text-[13px] text-[var(--color-stone)]">{awards[0]?.reason}</p>
      ) : null}

      {awards.length > 1 ? (
        <section className="space-y-3">
          {awards.map((award, awardIndex) => (
            <div key={`${award.supplierName}-${awardIndex}`} className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-[16px] font-semibold">{award.supplierName || '中标供应商'}</h2>
                <span className="text-[13px] text-[var(--color-stone)]">{award.reason}</span>
              </div>
              {awards.length > 1 ? (
                <Select
                  className="mb-3 w-full"
                  showSearch
                  filterOption={false}
                  placeholder="选择这份合同的供应商"
                  value={award.supplierId}
                  onSearch={(value) => void searchSuppliers(value)}
                  onChange={(value) => {
                    setAwards((current) => current.map((item, index) => (index === awardIndex ? { ...item, supplierId: value } : item)))
                  }}
                  options={[
                    ...(award.supplierId ? [{ value: award.supplierId, label: award.supplierName || award.supplierId }] : []),
                    ...supplierOptions
                      .filter((item) => item.id !== award.supplierId)
                      .map((item) => ({
                        value: item.id,
                        label: `${supplierProfileValue(item, 'supplier_code')} ${supplierProfileValue(item, 'supplier_name')}`.trim(),
                      })),
                  ]}
                />
              ) : null}
              <div className="space-y-2">
                {award.items.map((item, index) => (
                  <div key={`${item.name}-${index}`} className="grid gap-2 text-[13px] md:grid-cols-5">
                    <span>{item.name}</span>
                    <span>{item.specification}</span>
                    <span>{item.quantity ?? '-'} {item.unit}</span>
                    <span>单价 {item.unit_price ?? '-'}</span>
                    <span>{item.item_code}</span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </section>
      ) : null}

      <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
        <ContractPaper
          category={category}
          authorLetter={authorLetter}
          contractDate={contractDate}
          sellerName={selectedSupplier ? supplierProfileValue(selectedSupplier, 'supplier_name') : ''}
          creditCode={selectedSupplier ? supplierProfileValue(selectedSupplier, 'credit_code') : ''}
          address={selectedSupplier ? supplierProfileValue(selectedSupplier, 'registered_address') : ''}
          phone={selectedSupplier ? supplierProfileValue(selectedSupplier, 'contact_phone') : ''}
          bank={selectedSupplier ? supplierProfileValue(selectedSupplier, 'bank_branch_name') || supplierProfileValue(selectedSupplier, 'bank_name') : ''}
          account={selectedSupplier ? supplierProfileValue(selectedSupplier, 'bank_account') : ''}
          deliveryTerms={deliveryTerms}
          onDeliveryTerms={setDeliveryTerms}
          paymentTerms={paymentTerms}
          onPaymentTerms={setPaymentTerms}
          attachedDocuments={attachedDocuments}
          onAttachedDocuments={setAttachedDocuments}
          payMethod={arrivalMethod === '转账' || arrivalMethod === '汇款' ? '电汇' : arrivalMethod}
          onPayMethod={(value) => setArrivalMethod(value === '转账' ? '电汇' : value)}
          prepayRatio={arrivalRatio}
          onPrepayRatio={setArrivalRatio}
          acceptanceRatio={acceptanceRatio}
          onAcceptanceRatio={setAcceptanceRatio}
          warrantyRatio={warrantyRatio}
          onWarrantyRatio={setWarrantyRatio}
          overdueDays={overdueDays}
          onOverdueDays={setOverdueDays}
          items={items}
          onChangeItem={updateItem}
          onAddItem={() => setItems((current) => [...current, emptyItem()])}
          onRemoveItem={(index) => setItems((current) => current.filter((_, itemIndex) => itemIndex !== index))}
          onHighlightFills={setHighlightFills}
          onTableWidths={setTableWidths}
        />
        <Space className="mt-4">
          <Button type="primary" icon={<DownloadOutlined />} loading={generating} onClick={() => void generate()}>
            {awards.length > 1 ? `确认并生成 ${awards.length} 份合同` : '确认并生成合同'}
          </Button>
          <Button disabled={!canRecall} loading={recalling} onClick={() => void recallGroupMessage()}>
            撤回群消息
          </Button>
        </Space>
      </section>
    </div>
  )
}

