import { beforeEach, describe, expect, it, vi } from 'vitest'

const auth = vi.hoisted(() => ({ getCurrentSession: vi.fn(), redirect: vi.fn() }))
vi.mock('@/lib/auth', () => ({ getCurrentSession: auth.getCurrentSession }))
vi.mock('next/navigation', () => ({ redirect: auth.redirect }))

import LoginPage from './page'

describe('authenticated login return', () => {
  beforeEach(() => {
    auth.redirect.mockReset().mockImplementation(() => { throw new Error('redirect') })
  })

  it('keeps an energy task link when the existing session is already authenticated', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'admin' } })
    const next = '/energy/reports?task=task-1&source=feishu'
    await expect(LoginPage({ searchParams: Promise.resolve({ next }) })).rejects.toThrow('redirect')
    expect(auth.redirect).toHaveBeenCalledWith(next)
  })

  it('uses the permitted fallback for an unauthorized task link', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'authenticated', user: { role: 'user', page_permissions: [] } })
    await expect(LoginPage({ searchParams: Promise.resolve({ next: '/energy/reports?task=other' }) })).rejects.toThrow('redirect')
    expect(auth.redirect).toHaveBeenCalledWith('/no-access')
  })

  it('gives the login form a normalized destination while preserving search and hash', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'anonymous', user: null })
    const next = ['/quality/./capas?q=a%2Fb#details', '/production']
    const form = await LoginPage({ searchParams: Promise.resolve({ next }) })
    expect(form.props.nextPath).toBe('/quality/capas?q=a%2Fb#details')
  })

  it('keeps the target and explains an unavailable identity service', async () => {
    auth.getCurrentSession.mockResolvedValue({ status: 'unavailable', user: null })
    const form = await LoginPage({ searchParams: Promise.resolve({ next: '/quality/capas?tab=mine' }) })
    expect(form.props.error).toBe('session_unavailable')
    expect(form.props.nextPath).toBe('/quality/capas?tab=mine')
    expect(auth.redirect).not.toHaveBeenCalled()
  })
})
