/* @vitest-environment happy-dom */
import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'

const actions = vi.hoisted(() => ({
  uploadContractTemplate: vi.fn(),
  importSupplierTable: vi.fn(),
}))
const ui = vi.hoisted(() => ({
  message: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}))

vi.mock('@/actions/purchasing', () => actions)
vi.mock('antd', () => {
  const Button = ({ children, onClick, disabled }: { children?: ReactNode; onClick?: () => void; disabled?: boolean }) =>
    createElement('button', { type: 'button', disabled, onClick }, children)
  const Tag = ({ children }: { children?: ReactNode }) => createElement('span', null, children)
  const Upload = ({ beforeUpload, children }: {
    beforeUpload?: (file: File, fileList: File[]) => string
    children?: ReactNode
  }) => createElement('div', null,
    createElement('button', {
      type: 'button',
      onClick: () => beforeUpload?.(new File(['a'], '合同.docx'), [new File(['a'], '合同.docx')]),
    }, '上传docx'),
    createElement('button', {
      type: 'button',
      onClick: () => beforeUpload?.(new File(['a'], '合同.txt'), [new File(['a'], '合同.txt')]),
    }, '上传txt'),
    createElement('button', {
      type: 'button',
      onClick: () => {
        const sheet = new File(['a'], '供应商.xlsx')
        const extra = new File(['b'], '账户.csv')
        beforeUpload?.(sheet, [sheet, extra])
        beforeUpload?.(extra, [sheet, extra])
      },
    }, '导入表格'),
    createElement('button', {
      type: 'button',
      onClick: () => beforeUpload?.(new File(['a'], '供应商.pdf'), [new File(['a'], '供应商.pdf')]),
    }, '导入pdf'),
    createElement('button', {
      type: 'button',
      onClick: () => {
        const huge = new File(['a'], '供应商.xlsx')
        Object.defineProperty(huge, 'size', { value: 51 * 1024 * 1024 })
        beforeUpload?.(huge, [huge])
      },
    }, '导入超大'),
    children,
  )
  Upload.LIST_IGNORE = 'ignore'
  Upload.Dragger = Upload
  const App = ({ children }: { children?: ReactNode }) => createElement('div', null, children)
  App.useApp = () => ({ message: ui.message })
  const Tabs = ({ items, onChange }: {
    items: { key: string; label: string; children: ReactNode }[]
    onChange?: (key: string) => void
  }) => createElement('div', null,
    items.map((item) => createElement('button', {
      type: 'button',
      key: item.key,
      onClick: () => onChange?.(item.key),
    }, item.label)),
    items.map((item) => createElement('div', { key: `${item.key}-panel` }, item.children)),
  )
  return { App, Button, Tag, Upload, Tabs }
})
vi.mock('@ant-design/icons', () => ({
  InboxOutlined: () => null,
  UploadOutlined: () => null,
}))
vi.mock('./ProcurementMaterialSourceSettingsClient', () => ({
  ProcurementMaterialSourceSettingsClient: () => createElement('div', null, '物料数据源'),
}))
vi.mock('./ProcurementPriceImportSettings', () => ({
  ProcurementPriceImportSettings: () => createElement('div', null, '历史价格'),
}))
vi.mock('./ProcurementContractLedgerSettings', () => ({
  ProcurementContractLedgerSettings: () => createElement('div', null, '合同台账'),
}))

import { ProcurementContractTemplateSettings } from './ProcurementContractTemplateSettings'
import { ProcurementSettingsTabs } from './ProcurementSettingsTabs'
import { ProcurementSupplierImportSettings } from './ProcurementSupplierImportSettings'

describe('procurement settings actions', () => {
  let root: Root
  let container: HTMLDivElement

  beforeEach(() => {
    useAuthStore.getState().setUser({ id: 'admin', name: '管理员', role: 'admin' })
    actions.uploadContractTemplate.mockResolvedValue({ ok: true, data: { code: 200, message: 'ok' } })
    actions.importSupplierTable.mockResolvedValue({
      ok: true,
      data: {
        code: 200,
        data: {
          created_count: 2,
          updated_count: 1,
          removed_count: 4,
          recognized_fields: ['供应商全称'],
          recognized_by: 'rules+ai',
        },
      },
    })
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
    useAuthStore.getState().clearUser()
    vi.clearAllMocks()
  })

  async function click(name: string) {
    const button = [...container.querySelectorAll('button')].find((item) => item.textContent === name)
    if (!button) throw new Error(`missing ${name}`)
    await act(async () => { button.click() })
  }

  it('uploads a contract template and rejects the wrong file', async () => {
    await act(async () => { root.render(createElement(ProcurementContractTemplateSettings)) })
    await click('上传txt')
    expect(ui.message.error).toHaveBeenCalledWith('请上传 doc 或 docx 合同模板')
    await click('上传docx')
    expect(ui.message.success).toHaveBeenCalledWith('原材料合同模板已更新')
    actions.uploadContractTemplate.mockResolvedValueOnce({ ok: true, data: { code: 422, message: '模板损坏' } })
    await click('上传docx')
    expect(ui.message.error).toHaveBeenCalledWith('模板损坏')
    actions.uploadContractTemplate.mockResolvedValueOnce({ ok: false, message: '没有配置权限' })
    await click('上传docx')
    expect(ui.message.error).toHaveBeenCalledWith('没有配置权限')
    actions.uploadContractTemplate.mockRejectedValueOnce(new Error('down'))
    await click('上传docx')
    expect(ui.message.error).toHaveBeenCalled()
    useAuthStore.getState().clearUser()
    await act(async () => { root.render(createElement(ProcurementContractTemplateSettings)) })
    await click('上传docx')
    expect(ui.message.warning).toHaveBeenCalledWith('未获得采购设置的配置权限')
  })

  it('imports supplier workbooks and reports bad files', async () => {
    await act(async () => { root.render(createElement(ProcurementSupplierImportSettings)) })
    await click('导入pdf')
    expect(ui.message.error).toHaveBeenCalledWith('请上传 xlsx、xlsm、csv 或 tsv 文件')
    await click('导入超大')
    expect(ui.message.error).toHaveBeenCalledWith('表格文件不能超过 50MB')
    await click('导入表格')
    expect(actions.importSupplierTable).toHaveBeenCalledTimes(2)
    expect(ui.message.success).toHaveBeenCalled()
    actions.importSupplierTable.mockResolvedValueOnce({ ok: true, data: { code: 422, message: '表头不对' } })
    await click('导入表格')
    expect(ui.message.error).toHaveBeenCalled()
    actions.importSupplierTable.mockResolvedValue({
      ok: true,
      data: { code: 200, data: { created_count: 0, updated_count: 0, recognized_fields: [], recognized_by: 'rules' } },
    })
    await click('导入表格')
    useAuthStore.getState().clearUser()
    await act(async () => { root.render(createElement(ProcurementSupplierImportSettings)) })
    expect(container.textContent).toContain('未获得采购设置的配置权限')
    await click('导入表格')
    expect(ui.message.warning).toHaveBeenCalledWith('未获得采购设置的配置权限')
  })

  it('switches the purchasing settings tabs', async () => {
    await act(async () => {
      root.render(createElement(ProcurementSettingsTabs, {
        initialConfig: null,
        initialLoadFailed: false,
        initialLedgerConfig: null,
        initialLedgerLoadFailed: false,
      }))
    })
    expect(container.textContent).toContain('合同模板')
    await click('供应商资料')
    await click('合同模板')
    expect(container.textContent).toContain('耗材（与五金同一份）')
  })
})
