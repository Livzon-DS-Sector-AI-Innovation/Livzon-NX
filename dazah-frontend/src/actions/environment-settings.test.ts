import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  getAuthHeaders: vi.fn(async () => ({ 'Content-Type': 'application/json' })),
}))
vi.mock('@/lib/server-api', () => ({
  serverApiUrl: (path: string) => `http://backend${path}`,
}))

import { saveEnvironmentSettings } from './environment-settings'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('saves environment settings with the settings page key and does not log the secret', async () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: { message: '已保存' },
  }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetchMock)
  const body = {
    app_id: 'cli_app',
    app_secret: 'not-a-real-secret',
    monitoring_base_url: 'https://monitor.example',
    monitoring_login: 'operator',
    monitoring_password: 'not-a-real-password',
    anomaly_ratio: 0.2,
    trend_points: 12,
    recipients: [],
  }

  await expect(saveEnvironmentSettings(body)).resolves.toBe('已保存')
  expect(fetchMock).toHaveBeenCalledWith(
    'http://backend/environment/settings',
    expect.objectContaining({
      method: 'PUT',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'environment:settings' }),
    }),
  )
  expect(error).not.toHaveBeenCalled()
  error.mockRestore()
})
