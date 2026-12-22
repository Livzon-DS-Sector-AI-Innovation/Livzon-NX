/* @vitest-environment happy-dom */
import { act, createElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import dayjs from 'dayjs'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({
  getContractTemplateLayout: vi.fn(),
}))

vi.mock('@/actions/purchasing', () => actions)

import { ContractPaper, type PaperItem } from './ContractPaper'

function fill(slot: number, extra: Record<string, unknown> = {}) {
  return { text: '', fill: true, slot, ...extra }
}

const layout = {
  code: 200,
  message: 'ok',
  data: {
    source: 'bundled',
    filename: '固定资产.docx',
    fill_count: 34,
    item_slot_start: 21,
    item_slot_count: 11,
    blocks: [
      {
        type: 'paragraph',
        align: 'center',
        parts: [{ text: '设备买卖合同' }, { text: '\n' }, fill(0, { bind: 'sign_date' })],
      },
      {
        type: 'paragraph',
        parts: [
          { text: '卖方' },
          fill(1, { bind: 'delivery' }),
          fill(2, { bind: 'payment' }),
          fill(3, { bind: 'attachments' }),
          fill(4, { bind: 'seller_name' }),
          fill(5, { bind: 'seller_tax' }),
          fill(6, { bind: 'seller_address' }),
          fill(7, { bind: 'seller_phone' }),
          fill(8, { bind: 'seller_bank' }),
          fill(9, { bind: 'seller_account' }),
          fill(10, { bind: 'pay_method' }),
          fill(11, { bind: 'prepay_ratio' }),
          fill(12, { bind: 'acceptance_ratio' }),
          fill(13, { bind: 'prepay_amount' }),
          fill(14, { bind: 'acceptance_amount' }),
          fill(15, { bind: 'gross_upper' }),
          fill(16, { bind: 'gross_lower' }),
          fill(17, { bind: 'net_upper' }),
          fill(18, { bind: 'net_lower' }),
          fill(19, { bind: 'tax_upper' }),
          fill(20, { bind: 'tax_lower' }),
        ],
      },
      {
        type: 'table',
        kind: 'items',
        widths: [12, 12, 12, 10, 8, 10, 10, 8, 9, 9],
        rows: [
          {
            cells: ['名称', '规格', '生产单位', '编码', '单位', '部门', '备注', '数量', '单价', '金额'].map((text) => ({
              span: 1,
              parts: [{ text }],
            })),
          },
          {
            cells: [
              ['name', 21], ['spec', 22], ['maker', 23], ['code', 24], ['unit', 25],
              ['department', 26], ['remarks', 27], ['qty', 28], ['price', 29], ['amount', 30],
            ].map(([field, slot]) => ({
              span: 1,
              parts: [fill(slot as number, { field, item: true })],
            })),
          },
          {
            cells: [{
              span: 10,
              parts: [
                { text: '合同总价:(大写）：' },
                fill(31, { bind: 'gross_upper' }),
                fill(32, { field: 'index' }),
                fill(33, { field: 'other' }),
              ],
            }],
          },
        ],
      },
    ],
  },
}

function item(price: number, quantity: number | null = 1): PaperItem {
  return {
    name: '流量计',
    specification: '巴歇尔槽',
    quantity,
    unit: '台',
    unit_price: price,
    item_code: 'M1',
    manufacturer: '',
    department: '动力',
    remarks: '4-20mA',
  }
}

describe('ContractPaper', () => {
  let root: Root
  let container: HTMLDivElement
  const onChangeItem = vi.fn()
  const onHighlightFills = vi.fn()
  const onTableWidths = vi.fn()

  beforeEach(() => {
    actions.getContractTemplateLayout.mockResolvedValue(layout)
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
    vi.clearAllMocks()
  })

  function paper(overrides: Record<string, unknown> = {}) {
    return createElement(ContractPaper, {
      category: 'fixed-assets',
      authorLetter: 'Q',
      contractDate: dayjs('2026-12-16'),
      sellerName: '科隆',
      creditCode: '91310000607411703M',
      address: '上海',
      phone: '021',
      bank: '德意志银行',
      account: '4043',
      deliveryTerms: '3个工作周到货',
      onDeliveryTerms: vi.fn(),
      paymentTerms: '货到票到',
      onPaymentTerms: vi.fn(),
      attachedDocuments: 'A、B、C',
      onAttachedDocuments: vi.fn(),
      payMethod: '电汇',
      onPayMethod: vi.fn(),
      prepayRatio: 30,
      onPrepayRatio: vi.fn(),
      acceptanceRatio: 60,
      onAcceptanceRatio: vi.fn(),
      warrantyRatio: 10,
      onWarrantyRatio: vi.fn(),
      overdueDays: 2,
      onOverdueDays: vi.fn(),
      items: [item(1010.05)],
      onChangeItem,
      onAddItem: vi.fn(),
      onRemoveItem: vi.fn(),
      onHighlightFills,
      onTableWidths,
      ...overrides,
    } as never)
  }

  async function type(element: HTMLInputElement | HTMLTextAreaElement, value: string) {
    await act(async () => {
      const prototype = element instanceof HTMLTextAreaElement
        ? HTMLTextAreaElement.prototype
        : HTMLInputElement.prototype
      Object.getOwnPropertyDescriptor(prototype, 'value')?.set?.call(element, value)
      element.dispatchEvent(new Event('input', { bubbles: true }))
    })
  }

  it('uses theme colors for the contract body, grid and editable fields', async () => {
    await act(async () => { root.render(paper()) })
    const paperClasses = container.querySelector('article')?.classList
    expect(paperClasses).toContain('bg-[var(--color-canvas)]')
    expect(paperClasses).toContain('text-[var(--color-ink)]')
    for (const selector of ['th', 'td', 'input', 'textarea']) {
      expect(container.querySelector(selector)?.classList).toContain('border-[var(--color-steel)]')
    }
  })

  it('fills calculated amounts and keeps edited slots', async () => {
    await act(async () => { root.render(paper()) })
    expect(container.textContent).toContain('设备买卖合同')
    const values = () => [...container.querySelectorAll('input, textarea')].map((node) => (node as HTMLInputElement).value).join(' ')
    expect(values()).toContain('壹仟零壹拾元零伍分')
    expect(values()).toContain('科隆')
    const areas = [...container.querySelectorAll('textarea')]
    await type(areas[0], '更换名称')
    await type(areas[1], 'DN50')
    await type(areas[2], '兰州能源')
    await type(areas[3], 'C-1')
    await type(areas[4], '套')
    await type(areas[5], '仓储')
    await type(areas[6], '备注')
    await type(areas[7], 'abc')
    await type(areas[7], '2')
    await type(areas[8], ' ')
    await type(areas[8], '12.5')
    await type(areas[9], '88.00')
    expect(onChangeItem).toHaveBeenCalledWith(0, { name: '更换名称' })
    expect(onChangeItem).toHaveBeenCalledWith(0, { quantity: null })
    expect(onChangeItem).toHaveBeenCalledWith(0, { quantity: 2 })
    expect(onChangeItem).toHaveBeenCalledWith(0, { unit_price: null })
    expect(onChangeItem).toHaveBeenCalledWith(0, { unit_price: 12.5 })
    const handle = container.querySelector('span.cursor-col-resize') as HTMLSpanElement
    await act(async () => {
      handle.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: 100 }))
      window.dispatchEvent(new MouseEvent('mousemove', { clientX: 0 }))
      window.dispatchEvent(new MouseEvent('mousemove', { clientX: 400 }))
      window.dispatchEvent(new MouseEvent('mouseup'))
    })
    expect(onTableWidths).toHaveBeenCalled()
    await act(async () => { root.render(paper({ items: [item(10.2)] })) })
    expect(values()).toContain('壹拾元贰角整')
    await act(async () => { root.render(paper({ items: [item(100000000)] })) })
    expect(values()).toContain('壹亿元整')
    await act(async () => { root.render(paper({ items: [item(0.05)], paymentTerms: '' })) })
    expect(values()).toContain('零元零伍分')
    for (const input of container.querySelectorAll('input')) await type(input, '手改')
    expect(onChangeItem).toHaveBeenCalledWith(0, {})
  })

  it('shows a template error and ignores a cancelled read', async () => {
    actions.getContractTemplateLayout.mockResolvedValueOnce({ code: 500, message: '', data: null })
    await act(async () => { root.render(paper()) })
    expect(container.textContent).toContain('读取合同模板失败')
    let resolveLayout: (value: unknown) => void = () => undefined
    actions.getContractTemplateLayout.mockReturnValueOnce(new Promise((resolve) => {
      resolveLayout = resolve
    }))
    await act(async () => { root.render(paper({ category: 'hardware' })) })
    await act(async () => { root.unmount() })
    resolveLayout(layout)
    actions.getContractTemplateLayout.mockRejectedValueOnce(new Error('down'))
    root = createRoot(container)
    await act(async () => { root.render(paper({ category: 'consumables' })) })
    expect(container.textContent).toContain('读取合同模板失败')
  })
})
