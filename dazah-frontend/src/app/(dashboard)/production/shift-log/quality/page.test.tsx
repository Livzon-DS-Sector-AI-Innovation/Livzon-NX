/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'
import { addIpcPhoto, getIpcPhotoBatch, getIpcPhotoFeishuConfig, getIpcPhotoVersions, listIpcPhotoBatches, saveIpcPhotoFeishuConfig } from '@/actions/ipc-photos'
import { useAuthStore } from '@/stores/auth'
import QualityPage from './page'

vi.mock('@/actions/ipc-photos', () => ({
  addIpcPhoto: vi.fn(),
  archiveIpcPhotoBatch: vi.fn(),
  createIpcPhotoBatch: vi.fn(),
  getIpcPhotoBatch: vi.fn(),
  getIpcPhotoFeishuConfig: vi.fn(),
  saveIpcPhotoFeishuConfig: vi.fn(),
  getIpcPhotoVersions: vi.fn(),
  listIpcPhotoBatches: vi.fn(),
}))

const recordedAt = '2026-12-10T13:30:00+08:00'
const batch = {
  id: 'test-batch',
  product_code: 'FA' as const,
  batch_no: 'FA-EXAMPLE',
  stages: ['both' as const],
  sheet_count: 1,
  last_uploaded_at: recordedAt,
  archived_at: null,
}
const photo = {
  id: 'photo-1',
  sheet_number: 1,
  stage: 'both' as const,
  version: 1,
  original_filename: '样例.jpg',
  created_at: recordedAt,
}
const next = { ...photo, version: 2, id: 'photo-2' }
let container: HTMLDivElement
let root: ReturnType<typeof createRoot>

const button = (label: string) => {
  const found = [...document.querySelectorAll('button')].find(
    (node) => node.textContent?.replace(/\s/g, '') === label.replace(/\s/g, ''),
  )
  if (!found) throw new Error(`找不到按钮 ${label}`)
  return found
}

const productTab = (name: string) => {
  const tab = [...document.querySelectorAll<HTMLElement>('[role="tab"]')]
    .find((node) => node.textContent === name)
  if (!tab) throw new Error('产品分栏未显示')
  return tab
}

beforeEach(() => {
  setProductionAdminForTest()
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  vi.mocked(listIpcPhotoBatches).mockImplementation(async ({ product }) => ({
    code: 200, message: 'success', data: product === 'FA' ? [batch] : [],
    meta: { total: product === 'FA' ? 1 : 0 },
  }))
  vi.mocked(getIpcPhotoBatch).mockResolvedValue({
    code: 200, message: 'success', data: { ...batch, latest_photos: [photo] },
  })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    blob: async () => new Blob(['sample'], { type: 'image/jpeg' }),
  }))
})

afterEach(async () => {
  await act(async () => root.unmount())
  container.remove()
  clearProductionAuthForTest()
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

it('finds the batch and opens the stored original photo', async () => {
  await act(async () => root.render(<App><QualityPage /></App>))
  expect(container.textContent).toContain('中间体质控数据台账')
  await act(async () => productTab('L-苯丙氨酸').click())
  expect(container.textContent).toContain('种子＋发酵')
  const input = container.querySelector<HTMLInputElement>('input[aria-label="查询生产批号"]')
  if (!input) throw new Error('批号筛选框未显示')
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, 'FA-EXAMPLE')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => button('查询').click())
  expect(listIpcPhotoBatches).toHaveBeenLastCalledWith({ product: 'FA', batchNo: 'FA-EXAMPLE', page: 1 })
  await act(async () => button(batch.batch_no).click())
  expect(getIpcPhotoBatch).toHaveBeenCalledWith(batch.id)
  expect(fetch).toHaveBeenCalledWith(
    '/api/v1/production/ipc-photo-batches/test-batch/photos/photo-1/image',
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  )
})

it('updates the current sheet and keeps the old photo available in history', async () => {
  vi.mocked(getIpcPhotoBatch).mockResolvedValueOnce({
    code: 200, message: 'success', data: { ...batch, latest_photos: [photo] },
  }).mockResolvedValue({
    code: 200, message: 'success', data: { ...batch, latest_photos: [next] },
  })
  vi.mocked(addIpcPhoto).mockResolvedValue({ code: 200, message: 'success', data: next })
  vi.mocked(getIpcPhotoVersions).mockResolvedValue({
    code: 200, message: 'success', data: [next, photo], meta: { total: 2 },
  })
  await act(async () => root.render(<App><QualityPage /></App>))
  await act(async () => productTab('L-苯丙氨酸').click())
  await act(async () => button(batch.batch_no).click())
  await act(async () => button('更新本页').click())
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')
  if (!input) throw new Error('选择照片控件未显示')
  await act(async () => {
    Object.defineProperty(input, 'files', { value: [new File(['sample'], '新照片.jpg', { type: 'image/jpeg' })] })
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await act(async () => button('上传').click())
  const args = vi.mocked(addIpcPhoto).mock.calls[0]
  expect(args?.[0]).toBe(batch.id)
  expect(args?.[1].get('sheet_number')).toBe('1')
  expect(args?.[1].get('file')).toBeInstanceOf(File)
  expect(document.body.textContent).toContain('第 2 版')
  await act(async () => button('查看本页历史版本').click())
  expect(getIpcPhotoVersions).toHaveBeenCalledWith(batch.id, 1, 1)
  const older = [...document.querySelectorAll('button')].find(
    (node) => node.textContent?.startsWith('第 1 版'),
  )
  if (!older) throw new Error('旧版原图未出现在版本列表')
  await act(async () => older.click())
  expect(fetch).toHaveBeenLastCalledWith(
    '/api/v1/production/ipc-photo-batches/test-batch/photos/photo-1/image',
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  )
})


it('prefills the existing robot without the secret and saves a new group', async () => {
  const app = { name: '原机器人', app_id: 'cli_demo', app_secret_configured: true }
  const current = { ...app, chat_id: 'oc_original', applications: [app] }
  vi.mocked(getIpcPhotoFeishuConfig).mockResolvedValue({ ok: true, data: current })
  vi.mocked(saveIpcPhotoFeishuConfig).mockResolvedValue({
    ok: true, data: { ...current, chat_id: 'oc_newGroup' },
  })
  await act(async () => root.render(<App><QualityPage /></App>))
  await act(async () => button('飞书机器人设置').click())
  const form = document.querySelector('form')
  const chat = form?.querySelector<HTMLInputElement>('input[id="chat_id"]')
  if (!chat) throw new Error('质控飞书群 ID 未显示')
  expect(chat.value).toBe('oc_original')
  expect(form?.querySelector<HTMLInputElement>('input[type="password"]')?.value).toBe('')
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(chat, 'oc_newGroup')
    chat.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => button('保存').click())
  expect(saveIpcPhotoFeishuConfig).toHaveBeenCalledWith({ name: '原机器人', app_id: 'cli_demo', chat_id: 'oc_newGroup' })
})


it('switches applications without changing the ledger group', async () => {
  const active = { name: '中间体检测', app_id: 'cli_one', app_secret_configured: true }
  const backup = { name: '备用质控机器人', app_id: 'cli_two', app_secret_configured: true }
  const group = { chat_id: 'oc_ledger' }
  const applications = [active, backup]
  vi.mocked(getIpcPhotoFeishuConfig).mockResolvedValue({ ok: true, data: { ...active, ...group, applications } })
  vi.mocked(saveIpcPhotoFeishuConfig).mockResolvedValue({ ok: true, data: { ...backup, ...group, applications } })
  await act(async () => root.render(<App><QualityPage /></App>))
  await act(async () => button('飞书机器人设置').click())
  const picker = document.querySelector('input[id="name"][role="combobox"]')
  if (!picker) throw new Error('可输入的应用名称下拉框未显示')
  expect(document.querySelector('[aria-label="已保存的应用"]')).toBeNull()
  await act(async () => picker.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
  const option = Array.from(document.querySelectorAll<HTMLElement>('.ant-select-item-option'))
    .find((item) => item.textContent?.trim() === backup.name)
  if (!option) throw new Error('备用应用未出现在下拉框')
  await act(async () => option.click())
  expect(document.querySelector<HTMLInputElement>('input[id="name"]')?.value).toBe(backup.name)
  expect(document.querySelector<HTMLInputElement>('input[id="app_id"]')?.value).toBe(backup.app_id)
  expect(document.querySelector<HTMLInputElement>('input[id="chat_id"]')?.value).toBe(group.chat_id)
  expect(document.querySelector<HTMLInputElement>('input[type="password"]')?.value).toBe('')
  await act(async () => button('保存').click())
  expect(saveIpcPhotoFeishuConfig).toHaveBeenCalledWith({
    name: backup.name,
    app_id: backup.app_id,
    app_secret: '',
  })
})


it('accepts a new application name typed into the same dropdown field', async () => {
  const active = { name: '中间体检测', app_id: 'cli_one', app_secret_configured: true }
  const created = { name: '第二套机器人', app_id: 'cli_new', app_secret_configured: true }
  const group = { chat_id: 'oc_ledger' }
  vi.mocked(getIpcPhotoFeishuConfig).mockResolvedValue({
    ok: true, data: { ...active, ...group, applications: [active] },
  })
  vi.mocked(saveIpcPhotoFeishuConfig).mockResolvedValue({
    ok: true, data: { ...created, ...group, applications: [active, created] },
  })
  await act(async () => root.render(<App><QualityPage /></App>))
  await act(async () => button('飞书机器人设置').click())
  const inputs = [
    { id: 'name', value: created.name },
    { id: 'app_id', value: created.app_id },
    { id: 'app_secret', value: 'test-new-secret' },
  ]
  for (const { id, value } of inputs) {
    const input = document.getElementById(id)
    if (!(input instanceof HTMLInputElement)) throw new Error('配置输入框未显示')
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, value)
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
  }
  expect(document.querySelector<HTMLInputElement>('input[id="chat_id"]')?.value).toBe(group.chat_id)
  await act(async () => button('保存').click())
  expect(saveIpcPhotoFeishuConfig).toHaveBeenCalledWith({
    name: created.name,
    app_id: created.app_id,
    app_secret: 'test-new-secret',
  })
})


it('only displays the products granted on the quality ledger page', async () => {
  useAuthStore.getState().setUser({
    id: 'ipc-reader', name: '质控查看用户', role: 'user',
    page_permissions: [{
      page_key: 'production:shift-log:shift-log-quality', module_code: 'production',
      permissions: ['access', 'query'], visible_sections: ['MC', 'FL'],
      data_scope: { scope_type: 'all' }, source: 'user',
    }, {
      page_key: 'production:overview', module_code: 'production',
      permissions: ['access', 'query'], visible_sections: ['MC'],
      data_scope: { scope_type: 'production_fermentation' }, source: 'user',
    }],
  })
  await act(async () => root.render(<App><QualityPage /></App>))
  expect([...container.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent))
    .toEqual(['霉酚酸', '氟苯尼考'])
  expect(listIpcPhotoBatches).toHaveBeenLastCalledWith({ product: 'MC', batchNo: '', page: 1 })
  await act(async () => productTab('氟苯尼考').click())
  expect(listIpcPhotoBatches).toHaveBeenLastCalledWith({ product: 'FL', batchNo: '', page: 1 })
  expect(container.textContent).not.toContain('上传批次原图')
})
