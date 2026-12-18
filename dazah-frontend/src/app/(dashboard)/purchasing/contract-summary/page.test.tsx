import { beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  fetchContractLedger: vi.fn(),
  getAuthHeaders: vi.fn().mockResolvedValue({ Authorization: 'Bearer test' }),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('@/lib/api/purchasing', () => ({
  fetchContractLedger: mocks.fetchContractLedger,
}))
vi.mock('@/components/purchasing', () => ({
  ContractLedgerClient: (props: { initialLoadFailed?: boolean }) => (
    <div>{props.initialLoadFailed ? 'failed' : 'ready'}</div>
  ),
}))

import ContractSummaryPage from './page'

beforeEach(() => {
  vi.clearAllMocks()
})

it('loads the contract summary and keeps a failed fetch visible', async () => {
  mocks.fetchContractLedger.mockResolvedValueOnce({ code: 200, data: [], meta: null })
  const ready = await ContractSummaryPage()
  expect(ready.props.children[1].props.initialLoadFailed).toBe(false)

  mocks.fetchContractLedger.mockRejectedValueOnce(new Error('offline'))
  const failed = await ContractSummaryPage()
  expect(failed.props.children[1].props.initialLoadFailed).toBe(true)
})
