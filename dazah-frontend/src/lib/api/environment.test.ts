import { afterEach, expect, it, vi } from 'vitest'
import { fetchModuleInfo } from './environment'

vi.mock('next/headers', () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => name === 'auth_token' ? { value: 'test-session' } : undefined,
  })),
  headers: vi.fn(async () => new Headers({ 'X-Dazah-Page-Path': '/environment' })),
}))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

it('fetches environment metadata with server authentication and page context', async () => {
  vi.stubEnv('API_BASE_URL', 'https://api.example.test/')
  const metadata = { code: 'environment', name: '环保管理', description: '环保台账' }
  const fetchMock = vi.fn().mockResolvedValue(Response.json(metadata))
  vi.stubGlobal('fetch', fetchMock)

  await expect(fetchModuleInfo()).resolves.toEqual(metadata)

  expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
    'https://api.example.test/api/v1/environment/',
    expect.objectContaining({
      cache: 'no-store',
      signal: expect.any(AbortSignal),
      headers: expect.objectContaining({
        Authorization: 'Bearer test-session',
        'X-Dazah-Page-Path': '/environment',
      }),
    }),
  )
})

it('maps access denial to the shared user message', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
    Response.json({ detail: 'internal error details' }, { status: 403 }),
  ))

  await expect(fetchModuleInfo()).rejects.toThrow('没有执行此操作的权限，请联系管理员')
})

it('reports invalid metadata without displaying the upstream body', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
    Response.json({ code: 'environment', name: 123 }),
  ))

  await expect(fetchModuleInfo()).rejects.toThrow('服务暂时不可用，请稍后重试')
})

it('reports a bounded request timeout', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('deadline', 'TimeoutError')))

  await expect(fetchModuleInfo()).rejects.toThrow('请求超时，请稍后重试')
})
