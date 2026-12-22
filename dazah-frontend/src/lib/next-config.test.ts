import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules() })

it('keeps native Turbopack events when Watchpack polls mounted config files', async () => {
  vi.stubEnv('NODE_ENV', 'development')
  vi.stubEnv('WATCHPACK_POLLING', '1500')
  const { default: config } = await import('../../next.config')
  expect(config.watchOptions?.pollIntervalMs).toBeUndefined()
})

it('does not regenerate a second set of agent instructions in development', async () => {
  vi.stubEnv('NODE_ENV', 'development')
  const { default: config } = await import('../../next.config')
  expect(config.agentRules).toBe(false)
})

it.each(['development', 'production'] as const)('compresses HTTP responses in %s', async (mode) => {
  vi.stubEnv('NODE_ENV', mode)
  vi.resetModules()
  const { default: config } = await import('../../next.config')
  expect(config.compress).toBe(true)
})
