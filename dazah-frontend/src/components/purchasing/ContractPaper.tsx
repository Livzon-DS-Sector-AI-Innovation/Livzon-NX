'use client'

import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react'
import type { Dayjs } from 'dayjs'
import { getContractTemplateLayout } from '@/actions/purchasing'
import type { ContractCategory } from '@/types/purchasing'

export type PaperItem = {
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

type PaperProps = {
  category: ContractCategory
  authorLetter: string
  contractDate: Dayjs
  sellerName: string
  creditCode: string
  address: string
  phone: string
  bank: string
  account: string
  deliveryTerms: string
  onDeliveryTerms: (value: string) => void
  paymentTerms: string
  onPaymentTerms: (value: string) => void
  attachedDocuments: string
  onAttachedDocuments: (value: string) => void
  payMethod: string
  onPayMethod: (value: string) => void
  prepayRatio: number
  onPrepayRatio: (value: number) => void
  acceptanceRatio: number
  onAcceptanceRatio: (value: number) => void
  warrantyRatio: number
  onWarrantyRatio: (value: number) => void
  overdueDays: number
  onOverdueDays: (value: number) => void
  items: PaperItem[]
  onChangeItem: (index: number, patch: Partial<PaperItem>) => void
  onAddItem: () => void
  onRemoveItem: (index: number) => void
  onHighlightFills?: (fills: string[]) => void
  onTableWidths?: (widths: number[]) => void
}

function lineAmount(item: PaperItem) {
  return (item.quantity || 0) * (item.unit_price || 0)
}

function rmbUpper(amount: number) {
  const digits = ['零', '壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖']
  const units = ['', '拾', '佰', '仟']
  const sections = ['', '万', '亿']
  const cents = Math.round(Math.abs(amount) * 100)
  const integer = Math.floor(cents / 100)
  const jiao = Math.floor((cents % 100) / 10)
  const fen = cents % 10
  const sectionText = (value: number) => {
    let text = ''
    let zero = false
    for (let index = 0; index < 4; index += 1) {
      const digit = Math.floor(value / 10 ** (3 - index)) % 10
      if (digit === 0) {
        zero = text.length > 0
      } else {
        if (zero) text += '零'
        text += digits[digit] + units[3 - index]
        zero = false
      }
    }
    return text
  }
  let integerText = ''
  const groups = [integer % 10000, Math.floor(integer / 10000) % 10000, Math.floor(integer / 100000000)]
  for (let index = groups.length - 1; index >= 0; index -= 1) {
    if (!groups[index]) continue
    integerText += sectionText(groups[index]) + sections[index]
  }
  if (!integerText) integerText = '零'
  let fraction = '整'
  if (jiao && fen) fraction = `${digits[jiao]}角${digits[fen]}分`
  else if (jiao) fraction = `${digits[jiao]}角整`
  else if (fen) fraction = `零${digits[fen]}分`
  return `${integerText}元${fraction}`
}

function Blank({
  value,
  onChange,
  width = 88,
  placeholder = '',
}: {
  value: string | number
  onChange: (value: string) => void
  width?: number
  placeholder?: string
}) {
  return (
    <input
      className="mx-1 border-0 border-b border-black bg-transparent px-1 text-center outline-none"
      style={{ width }}
      value={value}
      placeholder={placeholder}
      onChange={(event) => onChange(event.target.value)}
    />
  )
}

type TemplatePart = {
  text: string
  fill?: boolean
  bind?: string
  slot?: number
  field?: string
  item?: boolean
}
type TemplateCell = { span: number; parts: TemplatePart[] }
type TemplateRow = { cells: TemplateCell[] }
type TemplateBlock =
  | { type: 'paragraph'; parts: TemplatePart[]; align?: string }
  | { type: 'table'; kind?: string; rows: TemplateRow[]; widths?: number[] }
type TemplateLayout = {
  source: string
  filename: string
  fill_count: number
  item_slot_start: number
  item_slot_count: number
  blocks: TemplateBlock[]
}

function cellText(cell: TemplateCell) {
  return cell.parts.map((part) => part.text).join('')
}

function fieldText(item: PaperItem | undefined, field: string) {
  if (!item) return ''
  if (field === 'name') return item.name
  if (field === 'spec') return item.specification
  if (field === 'maker') return item.manufacturer
  if (field === 'code') return item.item_code
  if (field === 'unit') return item.unit
  if (field === 'department') return item.department
  if (field === 'remarks') return item.remarks
  if (field === 'qty') return item.quantity == null ? '' : String(item.quantity)
  if (field === 'price') return item.unit_price == null ? '' : String(item.unit_price)
  if (field === 'amount') {
    if (item.quantity == null || item.unit_price == null) return ''
    return lineAmount(item).toFixed(2)
  }
  return ''
}

function fieldPatch(field: string, value: string): Partial<PaperItem> {
  if (field === 'name') return { name: value }
  if (field === 'spec') return { specification: value }
  if (field === 'maker') return { manufacturer: value }
  if (field === 'code') return { item_code: value }
  if (field === 'unit') return { unit: value }
  if (field === 'department') return { department: value }
  if (field === 'remarks') return { remarks: value }
  if (field === 'qty') {
    const parsed = Number(value)
    return { quantity: value.trim() && Number.isFinite(parsed) ? parsed : null }
  }
  if (field === 'price') {
    const parsed = Number(value)
    return { unit_price: value.trim() && Number.isFinite(parsed) ? parsed : null }
  }
  return {}
}

function FillBox({
  value,
  wide,
  minCh = 8,
  onChange,
}: {
  value: string
  wide: boolean
  minCh?: number
  onChange: (value: string) => void
}) {
  if (wide) {
    const rows = Math.max(1, Math.ceil(value.length / 18))
    return (
      <textarea
        className="mt-1 block w-full resize-y border-0 border-b border-black bg-transparent px-1 py-1 leading-6 outline-none"
        rows={rows}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    )
  }
  return (
    <input
      className="mx-1 inline-block border-0 border-b border-black bg-transparent px-1 text-left align-baseline outline-none"
      style={{ width: `${Math.max(minCh, value.length + 1)}ch` }}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  )
}

export function ContractPaper(props: PaperProps) {
  const [layout, setLayout] = useState<TemplateLayout | null>(null)
  const [error, setError] = useState('')
  const [edits, setEdits] = useState<Record<number, string>>({})
  const [columnWidths, setColumnWidths] = useState<number[]>([])
  const touched = useRef<Set<number>>(new Set())
  const widthsRef = useRef<number[]>([])
  const total = props.items.reduce((sum, item) => sum + lineAmount(item), 0)

  useEffect(() => {
    let cancelled = false
    setLayout(null)
    setError('')
    setEdits({})
    setColumnWidths([])
    touched.current = new Set()
    void getContractTemplateLayout(props.category)
      .then((result) => {
        if (cancelled) return
        if (result.code >= 200 && result.code < 300 && result.data) {
          setLayout(result.data as TemplateLayout)
        } else {
          setError(result.message || '读取合同模板失败')
        }
      })
      .catch(() => {
        if (!cancelled) setError('读取合同模板失败')
      })
    return () => {
      cancelled = true
    }
  }, [props.category])

  useEffect(() => {
    if (!layout) return
    const parts = layout.blocks.flatMap((block) => (
      block.type === 'paragraph'
        ? block.parts
        : block.rows.flatMap((row) => row.cells.flatMap((cell) => cell.parts))
    ))
    setEdits((current) => {
      const next = { ...current }
      const write = (slot: number | undefined, value: string) => {
        if (slot == null || touched.current.has(slot) || !value.trim()) return
        next[slot] = value
      }
      for (const part of parts) {
        if (!part.fill || part.slot == null) continue
        if (part.bind === 'sign_date') write(part.slot, props.contractDate.format('YYYY年M月D日'))
        if (part.bind === 'delivery') write(part.slot, props.deliveryTerms)
        if (part.bind === 'payment') write(part.slot, props.paymentTerms)
        if (part.bind === 'attachments') write(part.slot, props.attachedDocuments)
        if (part.bind === 'seller_name') write(part.slot, props.sellerName)
        if (part.bind === 'seller_tax') write(part.slot, props.creditCode)
        if (part.bind === 'seller_address') write(part.slot, props.address)
        if (part.bind === 'seller_phone') write(part.slot, props.phone)
        if (part.bind === 'seller_bank') write(part.slot, props.bank)
        if (part.bind === 'seller_account') write(part.slot, props.account)
        if (props.paymentTerms && part.bind === 'pay_method') write(part.slot, props.payMethod)
        if (props.paymentTerms && part.bind === 'prepay_ratio') write(part.slot, String(props.prepayRatio))
        if (props.paymentTerms && part.bind === 'acceptance_ratio') write(part.slot, String(props.acceptanceRatio))
        if (props.paymentTerms && part.bind === 'prepay_amount' && total > 0) write(part.slot, ((total * props.prepayRatio) / 100).toFixed(2))
        if (props.paymentTerms && part.bind === 'acceptance_amount' && total > 0) write(part.slot, ((total * props.acceptanceRatio) / 100).toFixed(2))
        if (part.bind === 'gross_upper' && total > 0) write(part.slot, rmbUpper(total))
        if (part.bind === 'gross_lower' && total > 0) write(part.slot, total.toFixed(2))
        if (part.bind === 'net_upper' && total > 0) write(part.slot, rmbUpper(total / 1.13))
        if (part.bind === 'net_lower' && total > 0) write(part.slot, (total / 1.13).toFixed(2))
        if (part.bind === 'tax_upper' && total > 0) write(part.slot, rmbUpper(total - total / 1.13))
        if (part.bind === 'tax_lower' && total > 0) write(part.slot, (total - total / 1.13).toFixed(2))
        if (part.item && part.field === 'maker') {
          write(part.slot, props.items[0]?.manufacturer || props.sellerName)
        } else if (part.item && part.field) {
          write(part.slot, fieldText(props.items[0], part.field))
        }
      }
      return next
    })
  }, [
    layout,
    props.deliveryTerms,
    props.paymentTerms,
    props.attachedDocuments,
    props.sellerName,
    props.creditCode,
    props.address,
    props.phone,
    props.bank,
    props.account,
    props.payMethod,
    props.prepayRatio,
    props.acceptanceRatio,
    props.contractDate,
    props.items,
    total,
  ])

  const fills = layout
    ? Array.from({ length: layout.fill_count }, (_, slot) => edits[slot] ?? '')
    : []

  useEffect(() => {
    const table = layout?.blocks.find((block) => block.type === 'table' && block.kind === 'items' && block.widths?.length)
    if (!table || table.type !== 'table' || !table.widths?.length) return
    setColumnWidths(table.widths)
    widthsRef.current = table.widths
  }, [layout])

  useEffect(() => {
    if (columnWidths.length) props.onTableWidths?.(columnWidths)
  }, [columnWidths, props.onTableWidths])

  const serializedFills = layout ? `${layout.fill_count}:${fills.join('\u0001')}` : ''
  useEffect(() => {
    if (!layout) return
    props.onHighlightFills?.(Array.from({ length: layout.fill_count }, (_, slot) => edits[slot] ?? ''))
  }, [layout, serializedFills, edits, props.onHighlightFills])

  const setSlot = (slot: number, value: string, field?: string, rowIndex = 0) => {
    touched.current.add(slot)
    setEdits((current) => ({ ...current, [slot]: value }))
    if (!field || field === 'index' || field === 'amount') return
    props.onChangeItem(rowIndex, fieldPatch(field, value))
  }

  const renderParts = (parts: TemplatePart[], wide: boolean) => parts.map((part, index) => {
    if (part.text === '\n') return <br key={`br-${index}`} />
    if (!part.fill || part.slot == null) return <span key={`t-${index}`}>{part.text}</span>
    return (
      <FillBox
        key={`f-${part.slot}`}
        value={edits[part.slot] ?? ''}
        wide={wide}
        minCh={part.bind?.endsWith('upper') ? 16 : 8}
        onChange={(value) => setSlot(part.slot as number, value, part.field)}
      />
    )
  })

  const renderBlock = (block: TemplateBlock, index: number) => {
    if (block.type === 'paragraph') {
      const centered = block.align === 'center'
      return (
        <p key={`p-${index}`} className={centered ? 'mb-3 whitespace-pre-wrap text-center text-[20px] font-semibold' : 'whitespace-pre-wrap text-left leading-8'}>
          {renderParts(block.parts, false)}
        </p>
      )
    }
    const itemTable = block.kind === 'items'
    const widths = itemTable && columnWidths.length === (block.widths?.length ?? 0) ? columnWidths : block.widths ?? []
    const resizeColumn = (col: number, event: ReactMouseEvent<HTMLSpanElement>) => {
      event.preventDefault()
      const table = event.currentTarget.closest('table')
      if (!table || col >= widths.length - 1) return
      const startX = event.clientX
      const tableWidth = table.getBoundingClientRect().width || 1
      const start = widths.slice()
      const move = (ev: MouseEvent) => {
        const delta = ((ev.clientX - startX) / tableWidth) * 100
        let left = start[col] + delta
        let right = start[col + 1] - delta
        if (left < 6) {
          right -= 6 - left
          left = 6
        }
        if (right < 6) {
          left -= 6 - right
          right = 6
        }
        const next = start.slice()
        next[col] = Math.round(left * 10) / 10
        next[col + 1] = Math.round(right * 10) / 10
        widthsRef.current = next
        setColumnWidths(next)
      }
      const stop = () => {
        window.removeEventListener('mousemove', move)
        window.removeEventListener('mouseup', stop)
      }
      window.addEventListener('mousemove', move)
      window.addEventListener('mouseup', stop)
    }
    return (
      <div key={`t-${index}`} className="my-3">
        <table className="w-full table-fixed border-collapse text-[14px] leading-7">
          {widths.length ? (
            <colgroup>
              {widths.map((width, col) => (
                <col key={col} style={{ width: `${width}%` }} />
              ))}
            </colgroup>
          ) : null}
          <tbody>
            {block.rows.map((row, rowIndex) => {
              const header = itemTable && rowIndex === 0
              const summary = row.cells.some((cell) => /大写|合同总价|税额|不含税|合同金额/.test(cellText(cell)))
              return (
                <tr key={rowIndex}>
                  {row.cells.map((cell, cellIndex) => {
                    const Tag = header ? 'th' : 'td'
                    return (
                      <Tag key={cellIndex} colSpan={cell.span} className={`relative border border-black px-2 py-1 align-top break-words font-normal ${header ? 'text-center' : 'text-left'}`}>
                        {header ? cellText(cell) : renderParts(cell.parts, !summary)}
                        {header && cellIndex < widths.length - 1 ? (
                          <span
                            className="absolute top-0 right-0 h-full w-2 cursor-col-resize"
                            onMouseDown={(event) => resizeColumn(cellIndex, event)}
                          />
                        ) : null}
                      </Tag>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    )
  }

  return (
    <article className="mt-4 w-full bg-white px-4 py-6 text-[15px] leading-8 text-black">
      {error ? <p>{error}</p> : null}
      {!layout && !error ? <p>正在读取合同模板</p> : null}
      {layout?.blocks.map((block, index) => renderBlock(block, index))}
    </article>
  )
}
