/* @vitest-environment happy-dom */

import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { act } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { saveWarehouseLiquidWeighNotifySettingsAction } from '@/actions/warehouse'
import {
  fetchWarehouseLiquidWeighNotifyContacts,
  fetchWarehouseLiquidWeighNotifySettings,
} from '@/lib/api/client/warehouse'
import { WarehouseLiquidWeighSettings } from './WarehouseLiquidWeighSettings'

const permissions = vi.hoisted(() => ({ canSync: true }))
vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: () => permissions }))
vi.mock('@/actions/warehouse', () => ({
  saveWarehouseLiquidWeighNotifySettingsAction: vi.fn(),
}))
vi.mock('@/lib/api/client/warehouse', () => ({
  fetchWarehouseLiquidWeighNotifySettings: vi.fn(async () => ({
    enabled: true,
    enabled_at: null,
    scale_base_url: 'http://scale.example',
    scale_username: 'scale-user',
    scale_organ_code: '0101',
    scale_password_configured: false,
    poll_interval_minutes: 5,
    recipient_open_ids: ['ou_saved'],
    recipient_chat_ids: ['oc_saved'],
  })),
  fetchWarehouseLiquidWeighNotifyContacts: vi.fn(async () => [
    { open_id: 'ou_named', name: '张起智' },
  ]),
}))

describe('WarehouseLiquidWeighSettings', () => {
  let root: Root | null = null
  let host: HTMLDivElement | null = null

  afterEach(() => {
    root?.unmount()
    host?.remove()
    root = null
    host = null
    permissions.canSync = true
    vi.mocked(fetchWarehouseLiquidWeighNotifySettings).mockClear()
    vi.mocked(fetchWarehouseLiquidWeighNotifyContacts).mockClear()
    vi.mocked(saveWarehouseLiquidWeighNotifySettingsAction).mockReset()
  })

  async function renderSettings() {
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    await act(async () => {
      root?.render(
        <App>
          <WarehouseLiquidWeighSettings />
        </App>
      )
    })
    await vi.waitFor(() => {
      expect(host?.textContent).toContain('发送液体过磅通知')
    })
  }

  it('loads saved recipients and named contacts', async () => {
    await renderSettings()
    await vi.waitFor(() => {
      expect(fetchWarehouseLiquidWeighNotifyContacts).toHaveBeenCalled()
      expect(host?.textContent).toContain('ou_saved')
    })
  })

  it('shows a load error when settings cannot be fetched', async () => {
    vi.mocked(fetchWarehouseLiquidWeighNotifySettings).mockRejectedValueOnce(
      new Error('加载失败')
    )
    await renderSettings()
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('加载失败')
    })
  })

  it('saves settings and searches contacts', async () => {
    vi.mocked(saveWarehouseLiquidWeighNotifySettingsAction).mockResolvedValue({})
    await renderSettings()
    const password = host?.querySelector('input[type="password"]') as HTMLInputElement
    await act(async () => {
      password.value = 'new-secret'
      password.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const save = Array.from(host?.querySelectorAll('button') || []).find((button) =>
      (button.textContent || '').replace(/\s/g, '').includes('保存')
    )
    await act(async () => {
      save?.click()
    })
    await vi.waitFor(() => {
      expect(saveWarehouseLiquidWeighNotifySettingsAction).toHaveBeenCalled()
    })
    const select = host?.querySelector('.ant-select') as HTMLElement
    await act(async () => {
      select.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 120))
    })
    const search = await vi.waitFor(() => {
      const input = (host?.querySelector('.ant-select input') ||
        document.body.querySelector('.ant-select-dropdown input')) as HTMLInputElement | null
      expect(input).toBeTruthy()
      return input as HTMLInputElement
    })
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        'value'
      )?.set
      setter?.call(search, '张')
      search.dispatchEvent(new Event('input', { bubbles: true }))
      search.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await vi.waitFor(() => {
      expect(fetchWarehouseLiquidWeighNotifyContacts).toHaveBeenCalledWith('张')
    })
  })

  it('shows a contact search error', async () => {
    await renderSettings()
    vi.mocked(fetchWarehouseLiquidWeighNotifyContacts).mockRejectedValueOnce(
      new Error('搜索失败')
    )
    const select = host?.querySelector('.ant-select') as HTMLElement
    await act(async () => {
      select.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 120))
    })
    const search = await vi.waitFor(() => {
      const input = (host?.querySelector('.ant-select input') ||
        document.body.querySelector('.ant-select-dropdown input')) as HTMLInputElement | null
      expect(input).toBeTruthy()
      return input as HTMLInputElement
    })
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        'value'
      )?.set
      setter?.call(search, '李')
      search.dispatchEvent(new Event('input', { bubbles: true }))
      search.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('搜索失败')
    })
  })

  it('shows a save error and skips save without permission', async () => {
    vi.mocked(saveWarehouseLiquidWeighNotifySettingsAction).mockRejectedValueOnce(
      new Error('保存失败')
    )
    await renderSettings()
    const save = Array.from(host?.querySelectorAll('button') || []).find((button) =>
      (button.textContent || '').replace(/\s/g, '').includes('保存')
    )
    await act(async () => {
      save?.click()
    })
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain('保存失败')
    })

    root?.unmount()
    host?.remove()
    permissions.canSync = false
    await renderSettings()
    const disabledSave = Array.from(host?.querySelectorAll('button') || []).find((button) =>
      (button.textContent || '').replace(/\s/g, '').includes('保存')
    )
    await act(async () => {
      disabledSave?.click()
    })
    expect(saveWarehouseLiquidWeighNotifySettingsAction).toHaveBeenCalledTimes(1)
  })
})
