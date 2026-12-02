import { NextRequest, NextResponse } from "next/server"

import { getFeishuLoginTarget } from "@/lib/login-target"
import { getPublicOrigin } from "@/lib/public-origin"
import { serverApiUrl } from "@/lib/server-api"

export async function GET(request: NextRequest) {
  const origin = getPublicOrigin(request)
  const { oauthNext, retryNext } = getFeishuLoginTarget(request.nextUrl.searchParams.get("next"))

  try {
    const url = new URL(serverApiUrl("/identity/auth/login"))
    url.searchParams.set("next", oauthNext)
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
  retry.searchParams.set("next", retryNext)
  retry.searchParams.set("error", "feishu_service_unavailable")
  return NextResponse.redirect(retry, { status: 303, headers: { "Cache-Control": "no-store" } })
}
