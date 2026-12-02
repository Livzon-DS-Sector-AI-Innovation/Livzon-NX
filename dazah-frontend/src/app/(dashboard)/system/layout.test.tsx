import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getCurrentSession: vi.fn(),
  notFound: vi.fn(() => {
    throw new Error('NOT_FOUND')
  }),
}))

vi.mock('@/lib/auth', () => ({ getCurrentSession: mocks.getCurrentSession }))
vi.mock('next/navigation', () => ({ notFound: mocks.notFound }))

import SystemSettingsLayout from './layout'

describe('system settings layout access', () => {
  beforeEach(() => vi.clearAllMocks())

  it('rejects anonymous and ordinary administrator visits', async () => {
    mocks.getCurrentSession.mockResolvedValueOnce({ status: 'anonymous', user: null })
    await expect(SystemSettingsLayout({ children: 'settings' })).rejects.toThrow('NOT_FOUND')

    mocks.getCurrentSession.mockResolvedValueOnce({ status: 'authenticated', user: { role: 'admin', roles: ['ordinary_admin'] } })
    await expect(SystemSettingsLayout({ children: 'settings' })).rejects.toThrow('NOT_FOUND')
    expect(mocks.notFound).toHaveBeenCalledTimes(2)
  })

  it('renders system settings for a system administrator', async () => {
    mocks.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'admin', roles: ['super_admin'] } })
    await expect(SystemSettingsLayout({ children: 'settings' })).resolves.toBe('settings')
    expect(mocks.notFound).not.toHaveBeenCalled()
  })
})
