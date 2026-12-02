import { afterEach, expect, it, vi } from 'vitest'

import { getServerApiBaseUrl, serverApiUrl } from './server-api'

afterEach(() => vi.unstubAllEnvs())

it.each(['production', 'development', 'test'])('uses one configured backend in %s', (mode) => {
  vi.stubEnv('NODE_ENV', mode)
  vi.stubEnv('API_BASE_URL', 'http://trusted.test:8000/')
  expect(getServerApiBaseUrl()).toBe('http://trusted.test:8000')
  expect(serverApiUrl('/identity/me')).toBe('http://trusted.test:8000/api/v1/identity/me')
  expect(serverApiUrl('/api/v1/identity/me')).toBe('http://trusted.test:8000/api/v1/identity/me')
})

it('requires an explicit backend in production', () => {
  vi.stubEnv('NODE_ENV', 'production')
  vi.stubEnv('API_BASE_URL', '')
  expect(() => getServerApiBaseUrl()).toThrow('API_BASE_URL')
})

it('uses only localhost for unconfigured development', () => {
  vi.stubEnv('NODE_ENV', 'development')
  vi.stubEnv('API_BASE_URL', '')
  expect(getServerApiBaseUrl()).toBe('http://localhost:8000')
})
