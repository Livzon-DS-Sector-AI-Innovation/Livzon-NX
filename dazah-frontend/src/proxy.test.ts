import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'
import { proxy } from './proxy'
import { MENU_PAGE_UNAVAILABLE, PAGE_ACCESS_NOTICE_HEADER, PAGE_ACCESS_NOTICE_PATH, PAGE_NOT_FOUND, QUERY_PERMISSION_REQUIRED } from '@/lib/page-access-notice'

beforeEach(() => vi.stubEnv('API_BASE_URL', 'http://backend.test'))
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

function sessionRequest(url: string, init: ConstructorParameters<typeof NextRequest>[1] = {}) {
  const headers = new Headers(init.headers)
  headers.set('cookie', 'auth_token=session-fixture')
  return new NextRequest(url, { ...init, headers })
}

const noticeRequestHeader = `x-middleware-request-${PAGE_ACCESS_NOTICE_HEADER.toLowerCase()}`

function expectAccessNotice(response: Response) {
  expect(response.status).toBe(200)
  expect(response.headers.get('x-middleware-next')).toBe('1')
  expect(response.headers.get('location')).toBeNull()
  expect(response.headers.get(noticeRequestHeader)).toBe(QUERY_PERMISSION_REQUIRED)
  expect(response.headers.get('cache-control')).toBe('private, no-store')
}

it('keeps the previous Feishu login URL working through the frontend login handler', async () => {
  const response = await proxy(new NextRequest('http://frontend.test/api/v1/identity/auth/login?next=%2Fproduction'))
  expect(response.headers.get('x-middleware-rewrite')).toBe('http://frontend.test/auth/login?next=%2Fproduction')
})

it('forwards regulatory analysis status reads with the session and ledger context', async () => {
  const path = '/api/v1/regulatory-documents/document-id/analysis-jobs/job-id'
  const result = await proxy(sessionRequest(`http://frontend.test${path}`, {
    headers: { referer: 'http://frontend.test/registration/regulation' },
  }))
  expect(result.headers.get('x-middleware-rewrite')).toBe(`http://backend.test${path}`)
  expect(result.headers.get('x-middleware-request-authorization')).toBe('Bearer session-fixture')
  expect(result.headers.get('x-middleware-request-x-dazah-page-path')).toBe('/registration/regulation')
})

it.each([
  ['summary', 'equipment:summary'],
  ['maintenance', 'equipment:maintenance'],
  ['inspection', 'equipment:inspection'],
  ['assets', 'equipment:assets'],
  ['unknown', null],
])('forwards the equipment workbench page key for %s', async (module, key) => {
  const result = await proxy(sessionRequest('http://frontend.test/api/v1/equipment/workshops', {
    headers: { referer: `http://frontend.test/equipment?workshop=201-1&module=${module}` },
  }))
  expect(result.headers.get('x-middleware-request-x-dazah-page-key')).toBe(key)
})

it.each([undefined, 'expired-fixture'])('设备页未登录或会话失效时进入登录页：%s', async token => {
  const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 401 }))
  vi.stubGlobal('fetch', fetchMock)
  const response = await proxy(new NextRequest('https://frontend.test/equipment?workshop=201-1&module=assets', {
    headers: token ? { cookie: `auth_token=${token}` } : {},
  }))
  const location = new URL(response.headers.get('location') || '')
  expect(location.pathname).toBe('/login')
  expect(location.searchParams.get('next')).toBe('/equipment?workshop=201-1&module=assets')
  if (token) {
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls[0][0]).toBe('http://backend.test/api/v1/identity/me')
    expect(new Headers(fetchMock.mock.calls[0][1].headers).get('Authorization')).toBe(`Bearer ${token}`)
  } else {
    expect(fetchMock).not.toHaveBeenCalled()
  }
  expect(response.headers.get('x-middleware-next')).toBeNull()
})

it('重新登录后使用新会话恢复设备页访问', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ data: { role: 'admin' } })))
  vi.stubGlobal('fetch', fetchMock)
  const response = await proxy(new NextRequest('https://frontend.test/equipment?module=assets', {
    headers: { cookie: 'auth_token=renewed-fixture' },
  }))
  expect(response.headers.get('x-middleware-next')).toBe('1')
  const options = fetchMock.mock.calls[0][1]
  expect(new Headers(options.headers).get('Authorization')).toBe('Bearer renewed-fixture')
  expect(fetchMock).toHaveBeenCalledOnce()
})

it('fails closed when identity verification returns an invalid user', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ data: { unexpected: true } })))
  const response = await proxy(sessionRequest('https://frontend.test/equipment?module=assets'))
  expect(response.status).toBe(503)
  expect(response.headers.get('x-middleware-next')).toBeNull()
  expect(response.headers.get('location')).toBeNull()
})

it('does not follow upstream redirects with the session credential', async () => {
  const fetchMock = vi.fn().mockResolvedValue(Response.json({ data: { role: 'admin' } }))
  vi.stubGlobal('fetch', fetchMock)
  await proxy(sessionRequest('https://frontend.test/equipment?module=assets'))
  expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
    'http://backend.test/api/v1/identity/me', expect.objectContaining({ redirect: 'error' }),
  )
})

it('从设备工作台 URL 提取权限上下文，并忽略客户端伪造的模块头', async () => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: {
    role: 'user', module_codes: ['equipment'], page_permissions: [
      { page_key: 'equipment:assets', module_code: 'equipment', permissions: ['access', 'query'] },
    ],
  } }))))
  const root = 'https://frontend.test/equipment'
  const allowed = await proxy(sessionRequest(`${root}?module=assets`, {
    headers: { 'X-Dazah-Equipment-Module': 'maintenance' },
  }))
  expect(allowed.headers.get('x-middleware-request-x-dazah-equipment-module')).toBe('assets')
  expect(allowed.headers.get('x-middleware-request-x-dazah-page-path')).toBe('/equipment')
  const denied = await proxy(sessionRequest(`${root}?module=inspection`, {
    headers: { 'X-Dazah-Equipment-Module': 'assets' },
  }))
  expect(denied.status).toBe(403)
})

it('requires the separate repair summary grant', async () => {
  const pagePermissions = (pageKey: string) => Response.json({ data: {
    role: 'user',
    page_permissions: [{ page_key: pageKey, module_code: 'equipment', permissions: ['access', 'query'] }],
  } })
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(pagePermissions('equipment:maintenance'))
    .mockResolvedValueOnce(pagePermissions('equipment:summary'))
    .mockResolvedValueOnce(pagePermissions('equipment:summary'))
  vi.stubGlobal('fetch', fetchMock)
  const root = 'https://frontend.test/equipment'
  expect((await proxy(sessionRequest(`${root}?module=summary`))).status).toBe(403)
  const response = await proxy(sessionRequest(`${root}?module=summary`))
  expect(response.headers.get('x-middleware-next')).toBe('1')
  expect(response.headers.get('x-middleware-request-x-dazah-equipment-module')).toBe('summary')
  expect((await proxy(sessionRequest(`${root}?module=maintenance`))).status).toBe(403)
})

it('retains the exact Feishu energy task destination through login', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 401 })))
  const result = await proxy(new NextRequest('http://frontend.test/energy/reports?task=task-id&source=feishu'))
  const location = new URL(result.headers.get('location') || '')
  expect(location.pathname).toBe('/login')
  expect(location.searchParams.get('next')).toBe('/energy/reports?task=task-id&source=feishu')
})

it('uses the hazard ledger grant for the ledger instead of the workflow grant', async () => {
  const fixture = (pageKey: string) => Response.json({ data: {
    role: 'user',
    page_permissions: [{ page_key: pageKey, module_code: 'safety', permissions: ['access', 'query'] }],
  } })
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(fixture('safety:risk-hazard:risk-grading:hazard-ledger'))
    .mockResolvedValueOnce(fixture('safety:risk-hazard:risk-grading:hazard-identification')))
  const ledger = 'http://frontend.test/safety/hazard-identification/ledger'
  const allowed = await proxy(sessionRequest(ledger))
  expect(allowed.headers.get('x-middleware-next')).toBe('1')
  expect((await proxy(sessionRequest(ledger))).status).toBe(403)
})

function qualityMe(pageKey: string, permissions = ['access', 'query', 'operate']) {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: {
    role: 'user', page_permissions: [{ page_key: pageKey, module_code: 'quality', permissions }],
  } }))))
}

it('renders the deviation dashboard using its saved ledger grant', async () => {
  qualityMe('quality:deviations:deviation-ledger')
  const result = await proxy(sessionRequest('http://frontend.test/quality/deviations'))
  expect(result.headers.get('x-middleware-next')).toBe('1')
  expect(result.headers.get('x-middleware-request-x-dazah-page-path')).toBe('/quality/deviations')
  expect((await proxy(sessionRequest('http://frontend.test/quality/deviations/records'))).status).toBe(403)
})

it('directs a partially authorized directory to its queryable child without granting dashboard data', async () => {
  qualityMe('quality:deviations:deviation-records')
  const result = await proxy(sessionRequest('http://frontend.test/quality/deviations'))
  expect(result.headers.get('location')).toBe('http://frontend.test/quality/deviations/records')
  expect((await proxy(sessionRequest('http://frontend.test/quality/deviations', { method: 'POST' }))).status).toBe(403)
})

it('does not turn directory visibility or access-only grants into query authorization', async () => {
  qualityMe('quality:deviations:deviation-ledger', ['access'])
  expectAccessNotice(await proxy(sessionRequest('http://frontend.test/quality/deviations')))
  qualityMe('quality:capas:capa-ledger')
  expect((await proxy(sessionRequest('http://frontend.test/quality/deviations'))).status).toBe(403)
})

function me(permissions: string[], status = 'enforced', role = 'user') {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: {
    role, module_codes: ['hr'], page_permission_rollouts: { hr: status },
    page_permissions: [{ page_key: 'hr:employee-management:profile', module_code: 'hr', permissions }],
  } }))))
}

it('blocks unauthorized pages before Server Components can execute', async () => {
  me([])
  const denied = await proxy(sessionRequest('http://frontend.test/hr/profile'))
  expect(denied.status).toBe(403)
  expect(denied.headers.get('x-middleware-next')).toBeNull()
  expect(denied.headers.get(noticeRequestHeader)).toBeNull()
})

it.each(['GET', 'HEAD'])('rewrites access-only %s requests to the notice and preserves query context', async (method) => {
  me(['access'])
  const response = await proxy(sessionRequest('http://frontend.test/hr/profile?page=2', { method }))
  expectAccessNotice(response)
  expect(response.headers.get('x-middleware-request-x-dazah-page-path')).toBe('/hr/profile')
})

it('returns 403 for access-only writes without rewriting or redirecting', async () => {
  me(['access'])
  for (const path of ['/hr/profile', '/hr']) {
    const response = await proxy(sessionRequest(`http://frontend.test${path}`, { method: 'POST' }))
    expect(response.status).toBe(403)
    expect(response.headers.get('x-middleware-rewrite')).toBeNull()
    expect(response.headers.get('location')).toBeNull()
  }
})

it.each(['', '/hr/profile'])('rejects direct notice requests even with a spoofed notice marker: %s', async (suffix) => {
  const response = await proxy(sessionRequest(`http://frontend.test${PAGE_ACCESS_NOTICE_PATH}${suffix}`, {
    headers: { [PAGE_ACCESS_NOTICE_HEADER]: QUERY_PERMISSION_REQUIRED },
  }))
  expect(response.status).toBe(404)
  expect(response.headers.get('x-middleware-next')).toBeNull()
})

it('strips a URL token without accepting it as a session', async () => {
  const response = await proxy(new NextRequest('http://frontend.test/production?auth_token=stolen'))
  expect(response.headers.get('location')).toBe('http://frontend.test/production')
  expect(response.headers.get('set-cookie')).toBeNull()
})

it('marks a query-authorized menu path for routing fallback and replaces a forged query notice', async () => {
  me(['access', 'query'])
  const response = await proxy(sessionRequest('http://frontend.test/hr/profile', {
    headers: { [PAGE_ACCESS_NOTICE_HEADER]: QUERY_PERMISSION_REQUIRED },
  }))
  expect(response.headers.get('x-middleware-next')).toBe('1')
  expect(response.headers.get('x-middleware-request-x-dazah-page-path')).toBe('/hr/profile')
  expect(response.headers.get(noticeRequestHeader)).toBe(MENU_PAGE_UNAVAILABLE)
})

it.each([
  { path: '/production/batches/workshop/102-2', method: 'GET', marker: MENU_PAGE_UNAVAILABLE },
  { path: '/production/batches/workshop/102-2', method: 'HEAD', marker: MENU_PAGE_UNAVAILABLE },
  { path: '/production/batches/workshop/102-2', method: 'POST', marker: null },
  { path: '/production/batches/workshop/102-2/unregistered', method: 'GET', marker: PAGE_NOT_FOUND },
  { path: '/unregistered', method: 'GET', marker: null },
])('only marks module GET or HEAD requests for the appropriate fallback: $method $path', async ({ path, method, marker }) => {
  me([], 'enforced', 'admin')
  const response = await proxy(sessionRequest(`http://frontend.test${path}`, {
    method,
    headers: { [PAGE_ACCESS_NOTICE_HEADER]: MENU_PAGE_UNAVAILABLE },
  }))
  expect(response.headers.get('x-middleware-next')).toBe('1')
  expect(response.headers.get(noticeRequestHeader)).toBe(marker)
})

it('derives module landing from an authorized child and enforces saved grants in draft status', async () => {
  me(['access', 'query'])
  expect((await proxy(sessionRequest('http://frontend.test/hr'))).headers.get('location'))
    .toBe('http://frontend.test/hr/employee-management')
  me([], 'draft')
  expect((await proxy(sessionRequest('http://frontend.test/hr/profile'))).status).toBe(403)
})

it('fails closed when authorization cannot be checked', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
  expect((await proxy(sessionRequest('http://frontend.test/hr/profile'))).status).toBe(503)
})

it('allows the system administrator to render without explicit page grants', async () => {
  me([], 'enforced', 'admin')
  expect((await proxy(sessionRequest('http://frontend.test/hr/profile'))).headers.get('x-middleware-next')).toBe('1')
})

it('lets an enforced module root render when its overview entry is authorized', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ data: {
    role: 'user',
    module_codes: ['production'],
    page_permission_rollouts: { production: 'enforced' },
    page_permissions: [
      { page_key: 'production:overview', module_code: 'production', permissions: ['access', 'query'] },
    ],
  } }))))
  const response = await proxy(sessionRequest('http://frontend.test/production'))
  expect(response.headers.get('x-middleware-next')).toBe('1')
  expect(response.headers.get('location')).toBeNull()
})

it('restores the workshop landing while keeping the plant-wide trace restricted', async () => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: {
    role: 'user', page_permissions: [{
      page_key: 'production:batches:workshop-203', module_code: 'production', permissions: ['access', 'query'],
    }],
  } }))))
  const root = 'http://frontend.test/production'
  const workshop = root + '/batches/workshop/203'
  expect((await proxy(sessionRequest(root + '/workbench?product=FA'))).headers.get('location')).toBe(root)
  expect((await proxy(sessionRequest(root))).headers.get('location')).toBe(workshop)
  expect((await proxy(sessionRequest(workshop))).headers.get('x-middleware-next')).toBe('1')
  expect((await proxy(sessionRequest(workshop + '/traceability'))).status).toBe(403)
})

it('rewrites an access-only overview and denies a write to it', async () => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: {
    role: 'user', page_permissions: [{
      page_key: 'production:overview', module_code: 'production', permissions: ['access'],
    }],
  } }))))
  const url = 'http://frontend.test/production'
  expectAccessNotice(await proxy(sessionRequest(url)))
  expect((await proxy(sessionRequest(url, { method: 'POST' }))).status).toBe(403)
})

it.each([false, true])('gates the equipment console by selected or queryable tabs (query grant: %s)', async (withQuery) => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: {
    role: 'user', page_permissions: [
      { page_key: 'equipment:workshop-103:assets-103', module_code: 'equipment', permissions: ['access'] },
      ...(withQuery ? [{ page_key: 'equipment:inspection', module_code: 'equipment', permissions: ['access', 'query'] }] : []),
    ],
  } }))))

  const consoleUrl = 'http://frontend.test/equipment'
  const search = '?workshop=103&module=assets'
  expectAccessNotice(await proxy(sessionRequest(consoleUrl + search)))
  const unknownTab = '?module=unknown'
  for (const query of ['', unknownTab]) {
    const response = await proxy(sessionRequest(consoleUrl + query))
    if (withQuery) expect(response.headers.get('x-middleware-next')).toBe('1')
    else expectAccessNotice(response)
  }
})

it('redirects an enforced module root without an overview grant to the first authorized child', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ data: {
    role: 'user',
    module_codes: ['production'],
    page_permission_rollouts: { production: 'enforced' },
    page_permissions: [
      { page_key: 'production:batches:workshop-201-2', module_code: 'production', permissions: ['access', 'query'] },
    ],
  } }))))
  const response = await proxy(sessionRequest('http://frontend.test/production'))
  expect(response.headers.get('location')).toBe('http://frontend.test/production/batches/workshop/201-2')
})

it.each([
  { roles: ['ordinary_admin'], expectedStatus: 403 },
  { roles: ['super_admin'], expectedStatus: 200 },
])('checks system settings access before rendering: $roles', async ({ roles, expectedStatus }) => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: { role: 'admin', roles },
  }), { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  const response = await proxy(sessionRequest('http://frontend.test/settings'))
  expect(response.status).toBe(expectedStatus)
  expect(fetchMock).toHaveBeenCalledOnce()
})

it('blocks direct access to system permission pages for ordinary administrators', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
    data: { role: 'admin', roles: ['ordinary_admin'] },
  }))))
  expect((await proxy(sessionRequest('http://frontend.test/system/roles'))).status).toBe(403)
})

it.each([
  { method: 'GET', path: '/settings?tab=permissions', status: 307 },
  { method: 'HEAD', path: '/system/roles', status: 307 },
  { method: 'POST', path: '/settings', status: 403 },
])('uses recovery only for safe settings navigation during impersonation: $method $path', async ({ method, path, status }) => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ data: { role: 'user' } })))
  vi.stubGlobal('fetch', fetchMock)
  const response = await proxy(new NextRequest(`https://frontend.test${path}`, {
    method,
    headers: { cookie: 'auth_token=admin-fixture; impersonation_token=simulation-fixture' },
  }))
  expect(response.status).toBe(status)
  expect(response.headers.get('location')).toBe(status === 307
    ? 'https://frontend.test/auth/impersonation?reason=system-settings'
    : null)
  expect(response.headers.get('cache-control')).toContain('no-store')
  expect(new Headers(fetchMock.mock.calls[0][1].headers).get('Authorization')).toBe('Bearer simulation-fixture')
})

it.each([
  ['equipment', 'equipment:maintenance'],
  ['production', 'production:plan:scheduling'],
])('guards the %s sync route with the user’s own queryable pages', async (module, page) => {
  const path = 'http://frontend.test/' + module + '/feishu-sync'
  const request = async (key: string, permissions: string[]) => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ data: {
      role: 'user', page_permissions: [{ page_key: key, module_code: module, permissions }],
    } })))
    return proxy(sessionRequest(path))
  }
  expect((await request(page, ['access', 'query'])).headers.get('x-middleware-next')).toBe('1')
  expectAccessNotice(await request(page, ['access']))
  expect((await request(module + ':unrelated', ['access', 'query'])).status).toBe(403)
})
