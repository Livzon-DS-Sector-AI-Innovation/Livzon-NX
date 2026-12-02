import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  fetchMaterialSourceConfig: vi.fn(),
  getAuthHeaders: vi.fn().mockResolvedValue({ Authorization: 'Bearer test' }),
  getCurrentSession: vi.fn(),
}))

vi.mock('next/navigation', () => ({
  notFound: vi.fn(() => {
    throw new Error('NOT_FOUND')
  }),
  redirect: vi.fn(() => {
    throw new Error('REDIRECT')
  }),
}))
vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders, getCurrentSession: mocks.getCurrentSession }))
vi.mock('@/lib/api/purchasing', () => ({
  fetchMaterialSourceConfig: mocks.fetchMaterialSourceConfig,
}))
vi.mock('@/components/purchasing', () => ({
  ProcurementMaterialSourceSettingsClient: (props: Record<string, unknown>) => (
    <div data-failed={String(props.initialLoadFailed)}>
      {props.initialConfig ? 'configured' : 'not-configured'}
    </div>
  ),
  ProcurementPriceImportSettings: () => <div data-testid="price-import" />,
}))

import ProcurementSettingsPage from '@/app/(dashboard)/purchasing/settings/page'

describe('procurement settings page permissions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('redirects anonymous users and hides the page from non-admin users', async () => {
    mocks.getCurrentSession.mockResolvedValueOnce({ status: 'anonymous', user: null })
    await expect(ProcurementSettingsPage()).rejects.toThrow('REDIRECT')

    mocks.getCurrentSession.mockResolvedValueOnce({ status: 'authenticated', user: { role: 'user' } })
    await expect(ProcurementSettingsPage()).rejects.toThrow('NOT_FOUND')
  })

  it('loads the saved source for an administrator', async () => {
    mocks.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'admin' } })
    mocks.fetchMaterialSourceConfig.mockResolvedValue({ data: { id: 'config-1' } })

    const result = await ProcurementSettingsPage()

    // 页面以纵向布局包裹数据源设置与历史价格导入两个区块
    expect(result.props.className).toContain('space-y-6')
    const [sourceClient, priceImport] = result.props.children
    expect(sourceClient.props).toMatchObject({
      initialConfig: { id: 'config-1' },
      initialLoadFailed: false,
    })
    expect(priceImport).toBeDefined()
    expect(mocks.fetchMaterialSourceConfig).toHaveBeenCalledWith({
      Authorization: 'Bearer test',
    })
  })

  it('preserves the page with a visible load failure state', async () => {
    mocks.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'admin' } })
    mocks.fetchMaterialSourceConfig.mockRejectedValue(new Error('network'))

    const result = await ProcurementSettingsPage()

    const [sourceClient] = result.props.children
    expect(sourceClient.props).toMatchObject({ initialConfig: null, initialLoadFailed: true })
  })
})
