/* @vitest-environment happy-dom */

import { App, ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { readAuthorizationFdaRecords, readAuthorizationLedgerRecords, updateAuthorizationFdaEntry } from '@/actions/registration'
import { fetchAuthorizationFdaExport, fetchAuthorizationLedgerExport } from '@/lib/api/client/registration'
import type { AuthorizationLedgerMainRecord } from '@/types/registration'
import AuthorizationLetterClient from './AuthorizationLetterClient'

const flags = vi.hoisted(() => ({ canOperate: false, canDelete: false, canExport: false }))
vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: () => flags }))
vi.mock('@/components/registration', () => ({ AuthorizationLetterDashboard: () => null }))
vi.mock('@/actions/registration', () => ({
  createAuthorizationFdaEntry: vi.fn(), createAuthorizationLedgerMain: vi.fn(),
  createAuthorizationLedgerUpdate: vi.fn(), deleteAuthorizationFdaEntry: vi.fn(),
  deleteAuthorizationLedgerMain: vi.fn(), deleteAuthorizationLedgerUpdate: vi.fn(),
  readAuthorizationFdaRecords: vi.fn(), readAuthorizationLedgerRecords: vi.fn(),
  updateAuthorizationFdaEntry: vi.fn(), updateAuthorizationLedgerMain: vi.fn(),
  updateAuthorizationLedgerUpdate: vi.fn(),
}))
vi.mock('@/lib/api/client/registration', () => ({ fetchAuthorizationFdaExport: vi.fn(), fetchAuthorizationLedgerExport: vi.fn() }))

describe('registration authorization-letter action grants', () => {
  it.each([false, true])('separates ordinary editing from sensitive export: %s', (canOperate) => {
    Object.assign(flags, { canOperate, canDelete: false, canExport: false })
    const container = document.createElement('div')
    container.innerHTML = renderToStaticMarkup(
      <AuthorizationLetterClient initialLedger={{ ok: true, data: [] }} initialFda={{ ok: true, data: [] }} />
    )
    const button = (label: string) => Array.from(container.querySelectorAll('button')).find(item => item.textContent?.replace(/\s/g, '') === label)
    expect(button('新增FDA授权')?.disabled).toBe(!canOperate)
    expect(button('新增市场授权')?.disabled).toBe(!canOperate)
    expect(button('导出FDA授权')?.disabled).toBe(true)
    expect(button('导出市场授权')?.disabled).toBe(true)
  })
})

describe('registration authorization-letter export scope', () => {
  it.each([
    ['light', theme.defaultAlgorithm],
    ['dark', theme.darkAlgorithm],
  ])('exports only the visible product or market in %s mode', async (_mode, algorithm) => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    Object.assign(flags, { canOperate: true, canDelete: false, canExport: true })
    vi.mocked(fetchAuthorizationFdaExport).mockReset()
    vi.mocked(fetchAuthorizationFdaExport).mockResolvedValue(undefined)
    vi.mocked(fetchAuthorizationLedgerExport).mockReset()
    vi.mocked(fetchAuthorizationLedgerExport).mockResolvedValue(undefined)
    const marketRecord: AuthorizationLedgerMainRecord = {
      id: 'market-a',
      product_name: '产品A',
      market_name: '欧盟',
      authorization_file_name: '授权书A',
      quality_standard: 'STD_1',
      company_name: null,
      country: null,
      customer_code: null,
      purpose: null,
      source_sequence: '1',
      status: '已递交',
      created_at: '2026-01-01',
      updated_at: '2026-01-01',
      updates: [],
    }
    const container = document.createElement('div')
    document.body.appendChild(container)
    const root = createRoot(container)
    const button = (label: string) => Array.from(container.querySelectorAll('button'))
      .find(item => item.textContent?.replace(/\s/g, '') === label)
    try {
      await act(async () => root.render(
        <ConfigProvider theme={{ algorithm, token: { motion: false } }}>
          <App>
            <AuthorizationLetterClient
              initialLedger={{ ok: true, data: [
                marketRecord,
                { ...marketRecord, id: 'market-b', market_name: '美国', quality_standard: 'STDX1' },
              ] }}
              initialFda={{ ok: true, data: [
                { id: 'fda-a', product_name: '产品A', company_name: '客户A', sequence: 1, loa_date: 'LOA_1' },
                { id: 'fda-b', product_name: '产品B', company_name: '客户B', sequence: 1, loa_date: 'LOAX1' },
              ] }}
            />
          </App>
        </ConfigProvider>
      ))
      expect(button('导出FDA授权')?.disabled).toBe(true)
      expect(button('导出市场授权')?.disabled).toBe(true)
      const input = container.querySelector<HTMLInputElement>('input[placeholder^="搜索客户"]')
      expect(input).not.toBeNull()
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '  loa_1  ')
        input?.dispatchEvent(new Event('input', { bubbles: true }))
      })
      expect(button('导出FDA授权')?.disabled).toBe(false)
      await act(async () => button('导出FDA授权')?.click())
      expect(fetchAuthorizationFdaExport).toHaveBeenCalledOnce()
      expect(fetchAuthorizationFdaExport).toHaveBeenCalledWith({
        product_name: '产品A',
        keyword: 'loa_1',
      })
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '  std_1  ')
        input?.dispatchEvent(new Event('input', { bubbles: true }))
      })
      expect(button('导出FDA授权')?.disabled).toBe(true)
      expect(button('导出市场授权')?.disabled).toBe(false)
      await act(async () => button('导出市场授权')?.click())
      expect(fetchAuthorizationLedgerExport).toHaveBeenCalledOnce()
      expect(fetchAuthorizationLedgerExport).toHaveBeenCalledWith({
        product_name: '产品A',
        market_name: '欧盟',
        keyword: 'std_1',
      })
    } finally {
      await act(async () => root.unmount())
      container.remove()
      vi.unstubAllGlobals()
      Object.assign(flags, { canOperate: false, canDelete: false, canExport: false })
    }
  })
})

describe('registration authorization-letter read recovery', () => {
  it.each([
    ['light', theme.defaultAlgorithm],
    ['dark', theme.darkAlgorithm],
  ])('retries the failed list and keeps the active filter in %s mode', async (_mode, algorithm) => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    Object.assign(flags, { canOperate: true, canDelete: false, canExport: true })
    vi.mocked(readAuthorizationFdaRecords).mockReset()
    vi.mocked(readAuthorizationLedgerRecords).mockReset()
    const response = Promise.withResolvers<Awaited<ReturnType<typeof readAuthorizationFdaRecords>>>()
    vi.mocked(readAuthorizationFdaRecords).mockReturnValueOnce(response.promise)
    const container = document.createElement('div')
    document.body.appendChild(container)
    const root = createRoot(container)
    const button = (label: string) => Array.from(container.querySelectorAll('button'))
      .find(item => item.textContent?.replace(/\s/g, '') === label)
    try {
      await act(async () => root.render(
        <ConfigProvider theme={{ algorithm, token: { motion: false } }}>
          <App>
            <AuthorizationLetterClient
              initialLedger={{ ok: true, data: [] }}
              initialFda={{ ok: false, message: 'FDA 授权暂时无法加载，请稍后重试' }}
            />
          </App>
        </ConfigProvider>
      ))
      expect(container.textContent).toContain('FDA 授权暂时无法加载，请稍后重试')
      expect(container.textContent).toContain('市场授权台账暂无记录')
      expect(button('导出FDA授权')?.disabled).toBe(true)
      expect(button('新增FDA授权')?.disabled).toBe(false)
      expect(button('新增市场授权')?.disabled).toBe(false)
      const input = container.querySelector<HTMLInputElement>('[aria-label="搜索授权记录"]')
      expect(input).not.toBeNull()
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '客户A')
        input?.dispatchEvent(new Event('input', { bubbles: true }))
        container.querySelector<HTMLButtonElement>('[aria-label="重试加载 FDA 授权"]')?.click()
      })
      expect(container.textContent).toContain('FDA 授权正在加载')
      await act(async () => response.resolve({
        ok: true,
        data: [
          { id: 'fda-a', product_name: '产品A', company_name: '客户A', sequence: 1 },
          { id: 'fda-b', product_name: '产品B', company_name: '客户B', sequence: 1 },
        ],
      }))
      expect(input?.value).toBe('客户A')
      expect(container.textContent).toContain('客户A')
      expect(container.textContent).not.toContain('客户B')
      expect(container.textContent).not.toContain('FDA 授权暂时无法加载')
      expect(button('导出FDA授权')?.disabled).toBe(false)
      expect(readAuthorizationFdaRecords).toHaveBeenCalledOnce()
      expect(readAuthorizationLedgerRecords).not.toHaveBeenCalled()
    } finally {
      await act(async () => root.unmount())
      container.remove()
      vi.unstubAllGlobals()
      Object.assign(flags, { canOperate: false, canDelete: false, canExport: false })
    }
  })
})

describe('registration authorization-letter write reconciliation', () => {
  it.each([
    ['light', theme.defaultAlgorithm],
    ['dark', theme.darkAlgorithm],
  ])('checks the FDA ledger while retaining an uncertain edit in %s mode', async (_mode, algorithm) => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    Object.assign(flags, { canOperate: true, canDelete: false, canExport: true })
    vi.mocked(updateAuthorizationFdaEntry).mockReset()
    vi.mocked(readAuthorizationFdaRecords).mockReset()
    vi.mocked(readAuthorizationLedgerRecords).mockReset()
    const original = { id: 'fda-a', product_name: '产品A', company_name: '客户A', sequence: 1 }
    const preservedDraft = '待核对的草稿'
    const uncertain = '暂未确认FDA授权更新结果，请先查看业务记录后再决定是否重试'
    vi.mocked(updateAuthorizationFdaEntry)
      .mockResolvedValueOnce({ ok: false, message: '没有执行此操作的权限，请联系管理员' })
      .mockResolvedValueOnce({ ok: false, message: uncertain, reference: 'fixture-reference' })
      .mockResolvedValueOnce({ ok: true, data: { id: original.id } })
    vi.mocked(readAuthorizationFdaRecords)
      .mockResolvedValueOnce({ ok: true, data: [{ ...original, company_name: '客户A 已入库' }] })
      .mockResolvedValueOnce({ ok: true, data: [{ ...original, company_name: '客户A 最新记录' }] })

    const container = document.createElement('div')
    document.body.appendChild(container)
    const root = createRoot(container)
    const button = (scope: ParentNode, label: string) => Array.from(scope.querySelectorAll('button'))
      .find(item => item.textContent?.replace(/\s/g, '') === label)
    const input = (field: HTMLInputElement, value: string) => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, value)
      field.dispatchEvent(new Event('input', { bubbles: true }))
    }
    try {
      await act(async () => root.render(
        <ConfigProvider locale={zhCN} theme={{ algorithm, token: { motion: false } }}>
          <App>
            <AuthorizationLetterClient initialLedger={{ ok: true, data: [] }} initialFda={{ ok: true, data: [original] }} />
          </App>
        </ConfigProvider>
      ))
      const keyword = container.querySelector<HTMLInputElement>('[aria-label="搜索授权记录"]')
      if (!keyword) throw new Error('Missing authorization search')
      await act(async () => input(keyword, '客户A'))
      await act(async () => button(container, '编辑选中')?.click())
      const dialog = document.querySelector('[role="dialog"]')
      if (!dialog) throw new Error('Missing FDA edit dialog')
      const company = dialog.querySelector<HTMLInputElement>('input[id$="company_name"]')
      const sequence = dialog.querySelector<HTMLInputElement>('input[type="number"]')
      const save = button(dialog, '确定')
      if (!company || !sequence || !save) throw new Error('Missing FDA edit controls')
      await act(async () => {
        input(company, preservedDraft)
        input(sequence, '12')
      })
      await act(async () => save.click())
      expect(document.body.textContent).toContain('没有执行此操作的权限')
      expect(readAuthorizationFdaRecords).not.toHaveBeenCalled()
      expect(company.value).toBe(preservedDraft)

      await act(async () => save.click())
      expect(updateAuthorizationFdaEntry).toHaveBeenCalledTimes(2)
      expect(updateAuthorizationFdaEntry).toHaveBeenLastCalledWith(original.id,
        expect.objectContaining({ company_name: preservedDraft, source_sequence: 12 }))
      expect(document.body.textContent).toContain(uncertain)
      expect(readAuthorizationFdaRecords).toHaveBeenCalledOnce()
      expect(container.textContent).toContain('客户A 已入库')
      expect(company.value).toBe(preservedDraft)
      expect(keyword.value).toBe('客户A')

      await act(async () => save.click())
      expect(updateAuthorizationFdaEntry).toHaveBeenCalledTimes(3)
      expect(readAuthorizationFdaRecords).toHaveBeenCalledTimes(2)
      expect(readAuthorizationLedgerRecords).not.toHaveBeenCalled()
      expect(container.textContent).toContain('客户A 最新记录')
      expect(container.textContent).toContain('市场授权台账暂无记录')
      expect(keyword.value).toBe('客户A')
      expect(document.querySelector('[role="dialog"]')).toBeNull()
    } finally {
      await act(async () => root.unmount())
      container.remove()
      vi.unstubAllGlobals()
      Object.assign(flags, { canOperate: false, canDelete: false, canExport: false })
    }
  })
})
