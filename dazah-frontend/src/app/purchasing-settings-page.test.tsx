import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  fetchMaterialSourceConfig: vi.fn(),
  fetchContractLedgerConfig: vi.fn(),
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
  fetchContractLedgerConfig: mocks.fetchContractLedgerConfig,
}))
vi.mock('@/components/purchasing', () => ({
  ProcurementSettingsTabs: (props: Record<string, unknown>) => (
    <div data-failed={String(props.initialLoadFailed)}>
      {props.initialConfig ? 'configured' : 'not-configured'}
    </div>
  ),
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
    mocks.fetchContractLedgerConfig.mockResolvedValue({ data: { id: 'ledger-1' } })

    const result = await ProcurementSettingsPage()

    expect(result.props).toMatchObject({
      initialConfig: { id: 'config-1' },
      initialLoadFailed: false,
      initialLedgerConfig: { id: 'ledger-1' },
      initialLedgerLoadFailed: false,
    })
    expect(mocks.fetchMaterialSourceConfig).toHaveBeenCalledWith({
      Authorization: 'Bearer test',
    })
  })

  it('isolates delegated imports from administrator source configuration and revokes access', async () => {
    const grant = { page_key: 'purchasing:settings', module_code: 'procurement', permissions: ['access', 'query', 'operate'], sensitive_actions: ['sync_config'] }
    mocks.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'user', page_permissions: [grant] } })
    expect((await ProcurementSettingsPage()).props).toEqual({ importsOnly: true })
    expect(mocks.fetchMaterialSourceConfig).not.toHaveBeenCalled()
    expect(mocks.fetchContractLedgerConfig).not.toHaveBeenCalled()
    grant.sensitive_actions = []
    await expect(ProcurementSettingsPage()).rejects.toThrow('NOT_FOUND')
  })

  it('preserves the page with a visible load failure state', async () => {
    mocks.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'admin' } })
    mocks.fetchMaterialSourceConfig.mockRejectedValue(new Error('network'))
    mocks.fetchContractLedgerConfig.mockRejectedValue(new Error('network'))

    const result = await ProcurementSettingsPage()

    expect(result.props).toMatchObject({
      initialConfig: null,
      initialLoadFailed: true,
      initialLedgerConfig: null,
      initialLedgerLoadFailed: true,
    })
  })
})
