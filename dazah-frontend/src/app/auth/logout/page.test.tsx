import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, expect, it, vi } from 'vitest'

const session = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('next/headers', () => ({ cookies: async () => session }))
vi.mock('@/components/auth/AuthLayout', () => ({ AuthLayout: ({ children }: { children: ReactNode }) => children }))

import LogoutPage from './page'

beforeEach(() => session.get.mockReset())

it('keeps the legacy link read-only and offers an explicit POST confirmation', async () => {
  session.get.mockImplementation((name: string) => name === 'auth_token' ? { value: 'fixture-token' } : undefined)
  const markup = renderToStaticMarkup(await LogoutPage({ searchParams: Promise.resolve({}) }))
  expect(markup).toContain('退出将结束此账号在所有设备上的登录。')
  expect(markup).toContain('action="/auth/logout/session" method="post"')
  expect(markup).toContain('返回工作台')
  expect(markup).not.toContain('fixture-token')
})

it('shows the manual retry after an unconfirmed logout', async () => {
  session.get.mockImplementation((name: string) => name === 'auth_token' ? { value: 'fixture-token' } : undefined)
  const markup = renderToStaticMarkup(await LogoutPage({ searchParams: Promise.resolve({ error: 'unconfirmed' }) }))
  expect(markup).toContain('暂时无法确认退出结果，请重试。')
  expect(markup).toContain('重试退出')
})

it.each([
  ['impersonation_token', '/auth/impersonation'],
  [undefined, '/login'],
] as const)('redirects unavailable confirmation for %s', async (cookie, destination) => {
  session.get.mockImplementation((name: string) => name === cookie ? { value: 'fixture' } : undefined)
  await expect(LogoutPage({ searchParams: Promise.resolve({}) })).rejects.toMatchObject({
    digest: expect.stringContaining(`;${destination};`),
  })
})
