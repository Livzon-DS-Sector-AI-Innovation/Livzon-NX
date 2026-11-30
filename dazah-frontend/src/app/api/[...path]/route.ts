import { NextRequest, NextResponse } from 'next/server'

import { getBackendFallbackUrls } from '@/lib/server-api'
import { getUserErrorMessage, uncertainWriteMessage } from '@/lib/user-error'

export async function GET(request: NextRequest) {
  return proxyRequest(request)
}

export async function POST(request: NextRequest) {
  return proxyRequest(request)
}

export async function PUT(request: NextRequest) {
  return proxyRequest(request)
}

export async function DELETE(request: NextRequest) {
  return proxyRequest(request)
}

export async function PATCH(request: NextRequest) {
  return proxyRequest(request)
}

const FORWARDED_REQUEST_HEADERS = [
  'accept',
  'accept-language',
  'authorization',
  'content-type',
  'cookie',
  'last-event-id',
  'origin',
  'referer',
  'sec-fetch-site',
  'user-agent',
  'x-dazah-operation-id',
  'x-dazah-page-key',
  'x-dazah-page-path',
  'x-forwarded-for',
]

function buildForwardHeaders(request: NextRequest): Headers {
  const headers = new Headers()
  for (const name of FORWARDED_REQUEST_HEADERS) {
    const value = request.headers.get(name)
    if (value) headers.set(name, value)
  }
  return headers
}

async function proxyRequest(request: NextRequest) {
  const readOnly = ['GET', 'HEAD', 'OPTIONS'].includes(request.method)
  const pathname = request.nextUrl.pathname
  const searchParams = request.nextUrl.searchParams.toString()
  const backendPath = `${pathname}${searchParams ? `?${searchParams}` : ''}`
  const body =
    request.method !== 'GET' && request.method !== 'HEAD'
      ? await request.arrayBuffer()
      : undefined

  const fetchOptions: RequestInit = {
    method: request.method,
    headers: buildForwardHeaders(request),
    body,
    redirect: 'error',
  }

  let lastError: unknown
  for (const backendUrl of getBackendFallbackUrls()) {
    const url = `${backendUrl}${backendPath}`

    try {
      const response = await fetch(url, fetchOptions)

      // If backend returned a redirect, redirect browser to the same location
      if (response.redirected) {
        return NextResponse.redirect(response.url)
      }

      const contentType = response.headers.get('content-type') || ''
      const json = contentType.includes('application/json') || contentType.includes('+json')
      if (!response.ok && (!json || response.status >= 500)) {
        // An upstream failure may follow a committed change. Keep the originating status.
        const message = response.status >= 500 && !readOnly
          ? uncertainWriteMessage('操作')
          : getUserErrorMessage(undefined, '请求未完成，请稍后重试', response.status)
        await response.body?.cancel().catch(() => undefined)
        return NextResponse.json({ code: response.status, message, error: message }, { status: response.status })
      }

      if (contentType.includes('text/event-stream')) {
        return new NextResponse(response.body, {
          status: response.status,
          statusText: response.statusText,
          headers: {
            'Content-Type': 'text/event-stream',
            'Cache-Control': 'no-cache, no-transform',
            'X-Accel-Buffering': 'no',
            Connection: 'keep-alive',
          },
        })
      }

      if (!json) {
        const headers = new Headers()
        const forwardedHeaders = [
          'content-type',
          'content-disposition',
          'content-length',
          'cache-control',
        ]
        forwardedHeaders.forEach((headerName) => {
          const value = response.headers.get(headerName)
          if (value) headers.set(headerName, value)
        })

        return new NextResponse(response.body, {
          status: response.status,
          statusText: response.statusText,
          headers,
        })
      }

      const data = await response.json()
      // Keep the API shape and error code while translating user-facing error fields.
      if (data && typeof data === 'object' && !Array.isArray(data)) {
        const errorStatus = !response.ok ? response.status :
          typeof data.code === 'number' && data.code >= 400 ? data.code : undefined
        if (errorStatus) {
          for (const key of ['message', 'error', 'detail'] as const) {
            if (typeof data[key] === 'string') {
              data[key] = getUserErrorMessage(data[key], '请求未完成，请稍后重试', errorStatus)
            }
          }
          if (errorStatus === 422 && Array.isArray(data.detail)) {
            data.detail = data.detail.map((item: unknown) => {
              if (!item || typeof item !== 'object' || !('msg' in item) || typeof item.msg !== 'string') return item
              return { ...item, msg: getUserErrorMessage(item.msg, '填写内容有误，请检查后重试', 422) }
            })
          }
        }
      }
      const nextResponse = NextResponse.json(data, {
        status: response.status,
        statusText: response.statusText,
      })
      if (
        response.ok &&
        request.method === 'POST' &&
        pathname === '/api/v1/identity/auth/local/login'
      ) {
        const token = data?.data?.access_token
        if (typeof token === 'string' && token.length > 0) {
          nextResponse.cookies.set('auth_token', token, {
            httpOnly: true,
            maxAge: 60 * 60 * 24 * 7,
            path: '/',
            sameSite: 'lax',
            secure: request.nextUrl.protocol === 'https:',
          })
        }
      }
      return nextResponse
    } catch (error) {
      lastError = error
      // A missing acknowledgement can follow a committed write. Trying another
      // backend automatically could repeat the operation without a receipt.
      if (!readOnly) break
    }
  }

  console.error('Proxy error:', lastError instanceof Error ? lastError.name : 'UnknownError')
  const message = readOnly ? '服务暂时不可用，请稍后重试' :
    '请求响应中断，请先查看业务记录确认是否已保存，不要重复提交'
  return NextResponse.json({ error: message, message }, { status: 502 })
}
