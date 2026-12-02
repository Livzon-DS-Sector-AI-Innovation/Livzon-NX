import { once } from 'node:events'
import { createServer } from 'node:http'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { NextRequest } from 'next/server'
import { fetchRegulatoryTrackerSyncStatusClient } from '@/lib/api/client/regulatoryTracker'

import { GET, POST } from './route'

beforeEach(() => vi.stubEnv('API_BASE_URL', 'http://backend.test/'))
afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe('API proxy user feedback', () => {
  const registrationBase = 'http://localhost/api/v1/registration'
  const documentId = '7ded8c26-c0ff-48c5-ad4e-34fddf146acd'
  const documentDownloads = [
    `${registrationBase}/authorization-letters/materials/download?file_key=sample.doc`,
    ...['authorization-letters', 'supplementary-replies', 'reference-standards'].map(
      family => `${registrationBase}/${family}/${documentId}/download`,
    ),
  ]

  it.each(documentDownloads)('forwards range requests and file validators for %s', async (url) => {
    const fetcher = vi.fn().mockResolvedValue(new Response('bytes', {
      status: 206,
      headers: {
        'content-type': 'application/msword',
        'content-range': 'bytes 0-4/15',
        'accept-ranges': 'bytes',
        etag: '"material-content"',
        'last-modified': 'Tue, 01 Dec 2026 12:00:00 GMT',
      },
    }))
    vi.stubGlobal('fetch', fetcher)

    const response = await GET(new NextRequest(url, {
      headers: { range: 'bytes=0-4', 'if-range': '"material-content"' },
    }))

    const headers = new Headers(fetcher.mock.calls[0][1].headers)
    expect(headers.get('range')).toBe('bytes=0-4')
    expect(headers.get('if-range')).toBe('"material-content"')
    expect(response.status).toBe(206)
    expect(response.headers.get('content-range')).toBe('bytes 0-4/15')
    expect(response.headers.get('accept-ranges')).toBe('bytes')
    expect(response.headers.get('etag')).toBe('"material-content"')
    expect(response.headers.get('last-modified')).toBe('Tue, 01 Dec 2026 12:00:00 GMT')
    expect(await response.text()).toBe('bytes')
  })

  it.each(documentDownloads)('keeps the file size for an unsatisfiable range on %s', async (url) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, {
      status: 416,
      headers: { 'content-range': 'bytes */15' },
    })))

    const response = await GET(new NextRequest(url, {
      headers: { range: 'bytes=100-' },
    }))

    expect(response.status).toBe(416)
    expect(response.headers.get('content-range')).toBe('bytes */15')
    expect((await response.json()).code).toBe(416)
  })

  it('translates an English backend error without changing its code or status', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ code: 403, message: 'Forbidden' }),
      { status: 403, headers: { 'content-type': 'application/json' } },
    )))

    const response = await GET(new NextRequest('http://localhost/api/v1/example'))
    expect(response.status).toBe(403)
    expect(await response.json()).toEqual({ code: 403, message: '没有执行此操作的权限，请联系管理员' })
  })

  it('returns a Chinese service error when the backend is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('fetch failed')))
    const response = await GET(new NextRequest('http://localhost/api/v1/example'))
    expect(response.status).toBe(502)
    expect((await response.json()).message).toBe('服务暂时不可用，请稍后重试')
  })

  it('normalizes a gateway HTML error without forwarding the upstream content', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>nginx upstream error</html>', {
      status: 413, headers: { 'content-type': 'text/html' },
    })))
    const response = await POST(new NextRequest('http://localhost/api/v1/example', { method: 'POST', body: '{}' }))
    expect(response.status).toBe(413)
    expect(await response.json()).toEqual({ code: 413, message: '文件过大，请缩小文件后重试', error: '文件过大，请缩小文件后重试' })
  })

  it.each([
    { status: 429, contentType: 'application/json', hint: '15' },
    { status: 503, contentType: 'application/json', hint: 'Wed, 02 Dec 2026 03:14:00 GMT' },
    { status: 503, contentType: 'text/html', hint: '5' },
  ])('preserves Retry-After on HTTP $status with $contentType', async ({ status, contentType, hint }) => {
    const body = contentType === 'application/json'
      ? JSON.stringify({ code: status, message: 'upstream diagnostic' })
      : '<html>upstream diagnostic</html>'
    const fetcher = vi.fn().mockResolvedValue(new Response(body, {
      status, headers: { 'content-type': contentType, 'Retry-After': hint, 'x-internal-debug': 'fixture' },
    }))
    vi.stubGlobal('fetch', fetcher)

    const response = await GET(new NextRequest('http://localhost/api/v1/regulatory-documents/sync/status?jobId=fixture'))

    expect(response.status).toBe(status)
    expect(response.headers.get('Retry-After')).toBe(hint)
    expect(response.headers.get('x-internal-debug')).toBeNull()
    expect(await response.text()).not.toContain('upstream diagnostic')
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('delivers the proxied retry hint to the browser status client', async () => {
    const upstream = vi.fn().mockResolvedValue(Response.json(
      { code: 503, message: 'upstream diagnostic' },
      { status: 503, headers: { 'Retry-After': '14' } },
    ))
    vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
      if (url.startsWith('/api/')) {
        return GET(new NextRequest(`http://localhost${url}`, {
          headers: init?.headers, signal: init?.signal ?? undefined,
        }))
      }
      return upstream(url, init)
    })

    await expect(fetchRegulatoryTrackerSyncStatusClient('sync-1', new AbortController().signal))
      .resolves.toEqual({ retryAfterMs: 14_000 })
    expect(upstream).toHaveBeenCalledExactlyOnceWith(
      'http://backend.test/api/v1/regulatory-documents/sync/status?jobId=sync-1',
      expect.objectContaining({ method: 'GET' }),
    )
  })

  it('keeps a write failure ambiguous and never returns upstream 5xx diagnostics', async () => {
    const fetcher = vi.fn().mockResolvedValue(Response.json(
      { code: 504, message: '内部信息', data: { secret: 'synthetic' } },
      { status: 504, headers: { 'Retry-After': '15' } },
    ))
    vi.stubGlobal('fetch', fetcher)
    const response = await POST(new NextRequest('http://localhost/api/v1/example', { method: 'POST', body: '{}' }))
    expect(response.status).toBe(504)
    expect(response.headers.get('Retry-After')).toBe('15')
    expect(await response.json()).toEqual({ code: 504, message: '暂未确认操作结果，请先查看业务记录后再决定是否重试', error: '暂未确认操作结果，请先查看业务记录后再决定是否重试' })
    expect(fetcher).toHaveBeenCalledTimes(1)
  })

  it('never retries a write on another backend after a lost acknowledgement', async () => {
    const controller = new AbortController()
    const fetcher = vi.fn().mockImplementationOnce(async () => {
      controller.abort()
      throw new Error('fixture lost response after commit')
    })
    vi.stubGlobal('fetch', fetcher)
    const response = await POST(new NextRequest('http://localhost/api/v1/equipment/work-orders', {
      method: 'POST', body: '{}', headers: { 'X-Dazah-Operation-ID': 'fixture-operation' },
      signal: controller.signal,
    }))
    expect(response.status).toBe(502)
    const data = await response.json()
    expect(data.message).toContain('不要重复提交')
    expect(data.message).not.toContain('查询操作结果')
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(new Headers(fetcher.mock.calls[0][1].headers).get('X-Dazah-Operation-ID')).toBe('fixture-operation')
    expect(fetcher.mock.calls[0][1].signal).toBeUndefined()
  })

  it('attempts a failed read once at the configured backend', async () => {
    const fetcher = vi.fn().mockRejectedValue(new Error('fixture unavailable'))
    vi.stubGlobal('fetch', fetcher)
    const response = await GET(new NextRequest('http://localhost/api/v1/example?q=sample'))
    expect(response.status).toBe(502)
    expect(fetcher).toHaveBeenCalledExactlyOnceWith(
      'http://backend.test/api/v1/example?q=sample', expect.objectContaining({ method: 'GET' }),
    )
  })

  it('stops a cancelled read before dispatching it', async () => {
    const controller = new AbortController()
    controller.abort()
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data: [] }))
    vi.stubGlobal('fetch', fetcher)
    const response = await GET(new NextRequest('http://localhost/api/v1/example', {
      signal: controller.signal,
    }))

    expect(response.status).toBe(499)
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('stops the upstream read when the browser cancels after dispatch', async () => {
    const controller = new AbortController()
    const fetcher = vi.fn()
      .mockImplementationOnce(async () => {
        controller.abort()
        throw new DOMException('client disconnected', 'AbortError')
      })
      .mockResolvedValueOnce(Response.json({ data: ['stale'] }))
    vi.stubGlobal('fetch', fetcher)
    const request = new NextRequest('http://localhost/api/v1/example', { signal: controller.signal })

    const response = await GET(request)

    expect(response.status).toBe(499)
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('http://backend.test/api/v1/example',
      expect.objectContaining({ signal: request.signal }),
    )
  })

  it('closes a real upstream connection when the browser cancels the read', async () => {
    const server = createServer()
    server.listen(0, '127.0.0.1')
    await once(server, 'listening')
    try {
      const address = server.address()
      if (!address || typeof address === 'string') throw new Error('Expected a loopback TCP listener')
      const nativeFetch = globalThis.fetch
      const fetcher = vi.fn((url: string, options: RequestInit) =>
        nativeFetch(`http://127.0.0.1:${address.port}${new URL(url).pathname}`, options))
      vi.stubGlobal('fetch', fetcher)

      const controller = new AbortController()
      const requested = once(server, 'request')
      const routed = GET(new NextRequest('http://localhost/api/v1/regulatory-documents/sync/status', {
        signal: controller.signal,
      }))
      const [, upstreamResponse] = await requested
      const upstreamClosed = once(upstreamResponse, 'close')
      controller.abort()

      expect((await routed).status).toBe(499)
      await upstreamClosed
      expect(upstreamResponse.writableFinished).toBe(false)
      expect(fetcher).toHaveBeenCalledTimes(1)
    } finally {
      server.closeAllConnections()
      await new Promise<void>((resolve, reject) => {
        server.close(error => error ? reject(error) : resolve())
      })
    }
  })

  it('translates validation details while keeping field locations', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: [{ loc: ['body', 'name'], msg: 'Field required', type: 'missing' }] }),
      { status: 422, headers: { 'content-type': 'application/json' } },
    )))
    const response = await GET(new NextRequest('http://localhost/api/v1/example'))
    expect(await response.json()).toEqual({
      detail: [{ loc: ['body', 'name'], msg: '填写内容有误，请检查后重试', type: 'missing' }],
    })
  })

  it('forwards only allowlisted request headers to the backend', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ data: [] }),
      { headers: { 'content-type': 'application/json' } },
    ))
    vi.stubGlobal('fetch', fetcher)

    await GET(new NextRequest('http://localhost/api/v1/example', {
      headers: {
        cookie: 'auth_token=secret',
        'x-forwarded-host': 'evil.example',
        'x-forwarded-for': '198.51.100.23, 172.19.0.2',
        'x-dazah-operation-id': 'operation-1',
        range: 'bytes=0-4',
        'if-range': '"foreign-resource"',
      },
    }))

    const forwarded = new Headers(fetcher.mock.calls[0][1].headers)
    expect(forwarded.get('cookie')).toBe('auth_token=secret')
    expect(forwarded.get('x-dazah-operation-id')).toBe('operation-1')
    expect(forwarded.get('x-forwarded-host')).toBeNull()
    expect(forwarded.get('x-forwarded-for')).toBe('198.51.100.23, 172.19.0.2')
    expect(forwarded.get('range')).toBeNull()
    expect(forwarded.get('if-range')).toBeNull()
  })

  it('preserves browser source evidence for backend cookie and CSRF checks', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response('{}', {
      headers: { 'content-type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetcher)
    await POST(new NextRequest('https://factory.test/api/v1/example', {
      method: 'POST', body: '{}', headers: {
        cookie: 'auth_token=synthetic', origin: 'https://factory.test',
        referer: 'https://factory.test/production', 'sec-fetch-site': 'same-origin',
      },
    }))
    const headers = new Headers(fetcher.mock.calls[0][1].headers)
    expect(headers.get('origin')).toBe('https://factory.test')
    expect(headers.get('referer')).toBe('https://factory.test/production')
    expect(headers.get('sec-fetch-site')).toBe('same-origin')
  })
})
