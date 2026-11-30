import { NextRequest, NextResponse } from "next/server"

import { getPublicOrigin } from "@/lib/public-origin"
import { serverApiUrl } from "@/lib/server-api"

const DEFAULT_DESTINATION = "/production"
const LOGIN_COMPLETION = "/login/complete"

function parseNextPath(value: string | null, origin: string): URL {
  const fallback = new URL(DEFAULT_DESTINATION, origin)
  if (!value?.startsWith("/") || value.startsWith("//") || /[\\\p{Cc}]/u.test(value)) return fallback

  const target = new URL(value, origin)
  if (target.origin !== fallback.origin || target.pathname.startsWith("//") || /^\/(?:api|auth)(?:\/|$)/.test(target.pathname)) return fallback
  return target
}

function relativePath(target: URL): string {
  return target.pathname + target.search + target.hash
}

export async function GET(request: NextRequest) {
  const origin = getPublicOrigin(request)
  const next = parseNextPath(request.nextUrl.searchParams.get("next"), origin)

  try {
    const url = new URL(serverApiUrl("/identity/auth/login"))
    url.searchParams.set("next", relativePath(next))
    const upstream = await fetch(url, {
      cache: "no-store",
      redirect: "manual",
      headers: { "X-Forwarded-Proto": new URL(origin).protocol.slice(0, -1) },
      signal: AbortSignal.timeout(5000),
    })
    await upstream.body?.cancel().catch(() => undefined)
    const location = upstream.headers.get("location")
    if (upstream.status === 302 && location) {
      const headers = new Headers({ Location: location, "Cache-Control": "no-store" })
      for (const cookie of upstream.headers.getSetCookie()) headers.append("Set-Cookie", cookie)
      return new NextResponse(null, { status: upstream.status, headers })
    }
    console.error("Unexpected Feishu login backend response:", upstream.status)
  } catch (error) {
    console.error("Feishu login backend request failed:", error instanceof Error && error.name === "TimeoutError" ? "timeout" : "unavailable")
  }

  const retry = new URL("/login", origin)
  const destination = next.pathname === LOGIN_COMPLETION ? parseNextPath(next.searchParams.get("next"), origin) : next
  retry.searchParams.set("next", /^\/login(?:\/|$)/.test(destination.pathname) ? DEFAULT_DESTINATION : relativePath(destination))
  retry.searchParams.set("error", "feishu_service_unavailable")
  return NextResponse.redirect(retry, { status: 303, headers: { "Cache-Control": "no-store" } })
}
