/* @vitest-environment happy-dom */
import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({
  extractProcurementContract: vi.fn(),
  generateProcurementContract: vi.fn(),
  recallContractGroupMessage: vi.fn(),
  getContractTemplateLayout: vi.fn(),
}))
const api = vi.hoisted(() => ({
  fetchSuppliers: vi.fn(),
}))
const ui = vi.hoisted(() => ({
  canDelete: true,
  message: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}))

vi.mock('@/actions/purchasing', () => actions)
vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: () => ({ canDelete: ui.canDelete }) }))
vi.mock('@/lib/api/purchasing', () => api)
vi.mock('antd', () => {
  const Button = ({ children, onClick, disabled, loading }: {
    children?: ReactNode
    onClick?: () => void
    disabled?: boolean
    loading?: boolean
  }) => createElement('button', { type: 'button', disabled: disabled || loading, onClick }, children)
  const Input = (props: { value?: string; onChange?: (event: { target: { value: string } }) => void }) =>
    createElement('input', { value: props.value, onChange: props.onChange })
  const InputNumber = Input
  const Select = ({ onSearch, onChange, options }: {
    onSearch?: (value: string) => void
    onChange?: (value: string) => void
    options?: { value: string; label: string }[]
  }) => createElement('div', null,
    createElement('button', { type: 'button', onClick: () => onSearch?.('科隆') }, '搜索供应商'),
    ...(options ?? []).map((option) => createElement('button', {
      type: 'button',
      key: option.value,
      onClick: () => onChange?.(option.value),
    }, option.label)),
  )
  const DatePicker = ({ onChange }: { onChange?: (value: { format: (pattern: string) => string } | null) => void }) =>
    createElement('div', null,
      createElement('button', { type: 'button', onClick: () => onChange?.(null) }, '清空日期'),
      createElement('button', {
        type: 'button',
        onClick: () => onChange?.({ format: () => '2026-12-16' }),
      }, '改签订日期'),
    )
  const Upload = ({ beforeUpload, onRemove, children }: {
    beforeUpload?: (file: File) => boolean
    onRemove?: (file: { name: string }) => void
    children?: ReactNode
  }) => createElement('div', null,
    createElement('button', {
      type: 'button',
      onClick: () => beforeUpload?.(new File(['bid'], '标书.pdf', { type: 'application/pdf' })),
    }, '选择标书'),
    createElement('button', { type: 'button', onClick: () => onRemove?.({ name: '标书.pdf' }) }, '移除标书'),
    children,
  )
  const Space = ({ children }: { children?: ReactNode }) => createElement('div', null, children)
  const Alert = ({ message }: { message?: ReactNode }) => createElement('div', null, message)
  const Modal = () => null
  const Typography = { Text: ({ children }: { children?: ReactNode }) => createElement('span', null, children) }
  const App = ({ children }: { children?: ReactNode }) => createElement('div', null, children)
  App.useApp = () => ({ message: ui.message })
  return {
    App, Button, Input, InputNumber, Select, DatePicker, Upload, Space, Alert, Modal, Typography,
    theme: { useToken: () => ({ token: {} }) },
  }
})

import { ContractGenerationClient } from './ContractGenerationClient'

const layout = {
  code: 200,
  message: 'ok',
  data: {
    source: 'uploaded',
    filename: '固定资产.docx',
    fill_count: 4,
    item_slot_start: 1,
    item_slot_count: 2,
    blocks: [
      { type: 'paragraph', align: 'center', parts: [{ text: '丽珠医药集团设备买卖合同' }] },
      {
        type: 'paragraph',
        align: 'left',
        parts: [
          { text: '合同编号：' },
          { text: 'LZNX', fill: true, slot: 0, bind: 'contract_number' },
          { text: ' 签订日期：' },
          { text: '2026年1月1日', fill: true, slot: 1, bind: 'sign_date' },
        ],
      },
      {
        type: 'table',
        kind: 'items',
        widths: [40, 30, 30],
        rows: [
          { cells: [
            { span: 1, parts: [{ text: '产品名称' }] },
            { span: 1, parts: [{ text: '数量' }] },
            { span: 1, parts: [{ text: '单价（元）' }] },
          ] },
          { cells: [
            { span: 1, parts: [{ text: '', fill: true, slot: 2, field: 'name', item: true }] },
            { span: 1, parts: [{ text: '', fill: true, slot: 3, field: 'qty', item: true }] },
            { span: 1, parts: [{ text: '', fill: true, slot: 4, field: 'price', item: true }] },
          ] },
          { cells: [{ span: 3, parts: [
            { text: '合同总价:(大写）：' },
            { text: '', fill: true, slot: 5, bind: 'gross_upper' },
            { text: '（小写）：' },
            { text: '', fill: true, slot: 6, bind: 'gross_lower' },
            { text: '（含税价，含13%增值税）' },
          ] }] },
        ],
      },
    ],
  },
}

const supplier = {
  id: 'sup-1',
  supplier_code: 'S1',
  supplier_name: '科隆测量仪器（上海）有限公司',
  credit_code: '91310000607411703M',
  bank_name: '德意志银行',
  bank_branch_name: '',
  bank_account: '4043',
  registered_address: '上海',
  contact_phone: '021',
  raw_data: {},
}

function item(name = '流量计') {
  return {
    name,
    specification: '巴歇尔槽',
    quantity: 1,
    unit: '台',
    unit_price: 11000,
    item_code: 'M1',
    manufacturer: '',
    department: '',
    remarks: '4-20mA',
  }
}

describe('contract generation flow', () => {
  let root: Root
  let container: HTMLDivElement

  beforeEach(() => {
    ui.canDelete = true
    actions.getContractTemplateLayout.mockResolvedValue(layout)
    actions.recallContractGroupMessage.mockResolvedValue({ ok: true })
    actions.generateProcurementContract.mockResolvedValue({
      ok: true,
      filename: '固定资产合同.docx',
      contentType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      base64: btoa('doc'),
      contractNumber: 'LZNX20261216-Q1087',
      notifyStatus: 'failed',
      notifyMessage: '群消息失败',
    })
    api.fetchSuppliers.mockResolvedValue({ data: [supplier] })
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
    vi.clearAllMocks()
  })

  async function renderClient(category: 'fixed-assets' | 'raw-materials' = 'fixed-assets') {
    await act(async () => {
      root.render(createElement(ContractGenerationClient, { category, categoryLabel: '固定资产' }))
    })
  }

  async function click(name: string) {
    const button = [...container.querySelectorAll('button')].find((item) => item.textContent === name)
    if (!button) throw new Error(`missing ${name}`)
    await act(async () => {
      button.click()
    })
  }

  it('disables group message recall after revocation', async () => {
    await renderClient()
    ui.canDelete = false
    await renderClient()
    await click('撤回群消息')
    expect(actions.recallContractGroupMessage).not.toHaveBeenCalled()
  })

  it('recognizes a bid, fills the paper, and generates one contract per award', async () => {
    actions.extractProcurementContract.mockResolvedValue({
      ok: true,
      draft: {
        contract_date: '2026-12-16',
        delivery_terms: '3个工作周到货',
        payment_terms: '到货前付款100%；质保1年',
        installation_days: 5,
        warranty_months: 12,
        response_hours: 48,
        onsite_hours: 48,
        maintenance_response_hours: 48,
        overdue_days: 7,
        jurisdiction: '广东省珠海市金湾区',
        attached_documents: 'ABC',
        items: [item()],
      },
      questions: [{ field: 'phone', prompt: '请补充电话' }],
      supplierId: 'sup-1',
      supplierName: '科隆',
      authorLetter: 'Q',
      awards: [
        { supplier_name: '科隆', supplier_id: 'sup-1', reason: '标书已勾选中标', items: [item()] },
        { supplier_name: '另一家', supplier_id: 'sup-2', reason: '单项最低价中标', items: [item('阀门')] },
      ],
    })
    await renderClient()
    await click('识别内容')
    expect(ui.message.warning).toHaveBeenCalledWith('请先上传标书、报价表或照片')
    await click('选择标书')
    await click('识别内容')
    expect(container.textContent).toContain('请补充电话')
    expect(container.textContent).toContain('当前账号的合同号字母是 Q')
    const values = [...container.querySelectorAll('input')].map((input) => input.value).join(' ')
    expect(values).toContain('壹万壹仟元整')
    await click('搜索供应商')
    await click('确认并生成 2 份合同')
    expect(actions.generateProcurementContract).toHaveBeenCalled()
    await click('撤回群消息')
    expect(ui.message.success).toHaveBeenCalledWith('已撤回群里的流水消息')
    await click('移除标书')
  })

  it('reports recognition, supplier search, recall and generate failures', async () => {
    actions.extractProcurementContract
      .mockResolvedValueOnce({ ok: false, message: '无法识别' })
      .mockRejectedValueOnce(new Error('boom'))
    actions.recallContractGroupMessage
      .mockResolvedValueOnce({ ok: false, message: '没有可撤回的消息' })
      .mockRejectedValueOnce(new Error('boom'))
    api.fetchSuppliers.mockRejectedValueOnce(new Error('down'))
    await renderClient('raw-materials')
    await click('选择标书')
    await click('识别内容')
    expect(ui.message.error).toHaveBeenCalledWith('无法识别')
    await click('识别内容')
    expect(ui.message.error).toHaveBeenCalledWith('标书识别失败，请稍后重试')
    await click('搜索供应商')
    expect(ui.message.error).toHaveBeenCalledWith('供应商搜索失败')
    await click('确认并生成合同')
    expect(ui.message.error).toHaveBeenCalledWith('每份合同都要选中供应商。卖方资料从供应商管理读取。')
    await click('撤回群消息')
    expect(ui.message.error).toHaveBeenCalledWith('没有可撤回的消息')
    await click('撤回群消息')
    expect(ui.message.error).toHaveBeenCalledWith('撤回群消息失败，请稍后重试')
  })

  it('blocks generation for an unknown author and reports a failed download', async () => {
    actions.extractProcurementContract.mockResolvedValue({
      ok: true,
      draft: {
        payment_terms: '货到票到30日',
        items: [item()],
      },
      questions: [],
      supplierId: 'sup-1',
      supplierName: '科隆',
      authorError: '当前账号不能编号',
      awards: [],
    })
    actions.generateProcurementContract
      .mockResolvedValueOnce({ ok: false, message: '读取合同号群失败' })
      .mockResolvedValueOnce({
        ok: true,
        filename: '合同.docx',
        contentType: 'application/octet-stream',
        base64: btoa('ok'),
        contractNumber: 'LZNX20261216-Q1088',
        notifyStatus: 'sent',
      })
      .mockRejectedValueOnce(new Error('network'))
    await renderClient()
    await click('选择标书')
    await click('识别内容')
    await click('确认并生成合同')
    expect(ui.message.error).toHaveBeenCalledWith('当前账号不能编号')
    actions.extractProcurementContract.mockResolvedValue({
      ok: true,
      draft: { items: [item()] },
      questions: [],
      supplierId: 'sup-1',
      supplierName: '科隆',
      awards: [{ supplier_name: '科隆', supplier_id: 'sup-1', reason: '总价最低中标', items: [item()] }],
    })
    await click('识别内容')
    const name = container.querySelector('input')
    await act(async () => {
      name?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await click('确认并生成合同')
    expect(ui.message.error).toHaveBeenCalledWith('读取合同号群失败')
    await click('确认并生成合同')
    expect(ui.message.success).toHaveBeenCalledWith('已生成 1 份合同：LZNX20261216-Q1088')
    await click('确认并生成合同')
    expect(ui.message.error).toHaveBeenCalledWith('合同生成失败，请稍后重试')
  })

  it('uses the paper text when the line items are incomplete', async () => {
    actions.extractProcurementContract.mockResolvedValue({
      ok: true,
        draft: { items: [{ ...item(), name: '  ', quantity: null, unit_price: null }] },
      questions: [{ field: 'qty', prompt: '请补充数量' }],
      supplierId: 'sup-1',
      supplierName: '科隆',
      awards: [],
    })
    await renderClient()
    await click('选择标书')
    await click('识别内容')
    await click('补充文件后重新识别')
    await click('改签订日期')
    await click('清空日期')
    const delivery = container.querySelector('input')
    await act(async () => {
      if (!delivery) return
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(delivery, '下周到货')
      delivery.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await click('S1 科隆测量仪器（上海）有限公司')
    await click('确认并生成合同')
    expect(actions.generateProcurementContract).toHaveBeenCalled()
    const payload = actions.generateProcurementContract.mock.calls.at(-1)?.[0]
    expect(payload.items[0].name).toBe('见合同正文')
    actions.getContractTemplateLayout.mockResolvedValueOnce({ code: 200, message: 'ok', data: { ...layout.data, fill_count: 0, blocks: [] } })
    actions.extractProcurementContract.mockResolvedValue({
      ok: true,
      draft: { items: [] },
      questions: [],
      supplierId: 'sup-1',
      supplierName: '科隆',
      awards: [],
    })
    await act(async () => { root.unmount() })
    root = createRoot(container)
    await renderClient('raw-materials')
    await click('选择标书')
    await click('识别内容')
    await click('确认并生成合同')
    expect(ui.message.error).toHaveBeenCalledWith('请先在合同里填写货物名称、数量和单价')
  })
})
