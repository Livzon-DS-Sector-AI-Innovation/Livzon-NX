/* @vitest-environment happy-dom */

import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WarehouseLiquidWeighSettings } from './WarehouseLiquidWeighSettings'

const permissions = vi.hoisted(() => ({ canSync: true }))
vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: () => permissions }))
vi.mock('@/actions/warehouse', () => ({
  saveWarehouseLiquidWeighNotifySettingsAction: vi.fn(),
}))
vi.mock('@/lib/api/client/warehouse', () => ({
  fetchWarehouseLiquidWeighNotifySettings: vi.fn(async () => ({
    enabled: false,
    enabled_at: null,
    scale_base_url: '',
    scale_username: '',
    scale_organ_code: '',
    scale_password_configured: false,
    poll_interval_minutes: 5,
    recipient_open_ids: [],
    recipient_chat_ids: [],
  })),
  fetchWarehouseLiquidWeighNotifyContacts: vi.fn(async () => []),
}))

describe('WarehouseLiquidWeighSettings', () => {
  let root: Root | null = null
  let host: HTMLDivElement | null = null

  afterEach(() => {
    root?.unmount()
    host?.remove()
    root = null
    host = null
  })

  it('shows the notification switch and save action', async () => {
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
    root.render(
      <App>
        <WarehouseLiquidWeighSettings />
      </App>
    )
    await vi.waitFor(() => {
      expect(host?.textContent).toContain('发送液体过磅通知')
      expect(host?.textContent).toContain('保存')
    })
  })
})
