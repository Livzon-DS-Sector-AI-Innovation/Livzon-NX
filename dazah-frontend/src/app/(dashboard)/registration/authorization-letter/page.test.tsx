import { describe, expect, it, vi } from 'vitest'
import { ServerApiError } from '@/lib/api/server/registration'
import AuthorizationLetterPage from './page'

const requests = vi.hoisted(() => ({
  fetchAuthorizationFdaServer: vi.fn(),
  fetchAuthorizationLedgerServer: vi.fn(),
}))

vi.mock('@/lib/api/server/registration', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/server/registration')>()),
  ...requests,
}))

vi.mock('@/components/registration', () => ({
  AuthorizationLetterClient: () => null,
}))

describe('registration authorization-letter initial reads', () => {
  it('keeps a healthy empty ledger distinct from a failed FDA read', async () => {
    requests.fetchAuthorizationLedgerServer.mockResolvedValueOnce([])
    requests.fetchAuthorizationFdaServer.mockRejectedValueOnce(
      new ServerApiError('原始上游响应不得显示', 503)
    )

    const page = await AuthorizationLetterPage()

    expect(page.props.initialLedger).toEqual({ ok: true, data: [] })
    expect(page.props.initialFda).toEqual({ ok: false, message: '服务暂时不可用，请稍后重试' })
  })

  it('retains FDA results when the market ledger read is denied', async () => {
    const row = { product_name: '产品A', company_name: '客户A', sequence: 1 }
    requests.fetchAuthorizationFdaServer.mockResolvedValueOnce([row])
    requests.fetchAuthorizationLedgerServer.mockRejectedValueOnce(
      new ServerApiError('原始上游响应不得显示', 403)
    )

    const page = await AuthorizationLetterPage()

    expect(page.props.initialFda).toEqual({ ok: true, data: [row] })
    expect(page.props.initialLedger).toEqual({
      ok: false,
      message: '没有执行此操作的权限，请联系管理员',
    })
  })
})
