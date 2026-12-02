import { NextRequest, NextResponse } from "next/server"

import { buildLoginCompletionPath, normalizeLoginTarget } from "@/lib/login-target"
import { getPublicOrigin, isSecurePublicRequest, isTrustedBrowserWriteRequest } from "@/lib/public-origin"
import { getLocalLoginMode } from "@/lib/local-auth"
import { serverApiUrl } from "@/lib/server-api"

const AUTH_COOKIE_MAX_AGE = 60 * 60 * 24
const LOCAL_LOGIN_TIMEOUT_MS = 10_000
const LOCAL_LOGIN_ERRORS: Readonly<Partial<Record<number, string>>> = {
  401: "local_login_failed",
  403: "local_login_forbidden",
  422: "local_login_invalid",
  429: "local_login_rate_limited",
}

export function loginRedirect(request: NextRequest, error: string, nextPath?: string) {
  const url = new URL("/login", getPublicOrigin(request))
  url.searchParams.set("error", error)
  if (nextPath) url.searchParams.set("next", nextPath)
  return NextResponse.redirect(url, 303)
}

export async function handleLocalLogin(request: NextRequest) {
  if (!isTrustedBrowserWriteRequest(request)) {
    return new NextResponse("请求来源未经授权", { status: 403 })
  }
  const formData = await request.formData().catch(() => null)
  const rawNext = formData?.get("next")
  const nextPath = normalizeLoginTarget(rawNext)
  const retryNext = rawNext == null ? undefined : nextPath
  if (getLocalLoginMode() === "disabled") {
    return loginRedirect(request, "local_login_forbidden", retryNext)
  }
  if (!formData) {
    return loginRedirect(request, "local_login_invalid")
  }

  const username = formData.get("username")
  const password = formData.get("password")
  if (typeof username !== "string" || !username.trim() || typeof password !== "string" || !password) {
    return loginRedirect(request, "missing_credentials", retryNext)
  }

  try {
    const response = await fetch(serverApiUrl("/identity/auth/local/login"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: username.trim(), password }),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(LOCAL_LOGIN_TIMEOUT_MS),
    })

    if (!response.ok) {
      void response.body?.cancel().catch(() => {})
      const error = LOCAL_LOGIN_ERRORS[response.status] ?? "local_login_unavailable"
      return loginRedirect(request, error, retryNext)
    }

    const payload = await response.json()
    const token = payload?.data?.access_token
    if (typeof token !== "string" || token.length === 0) {
      return loginRedirect(request, "local_login_unavailable", retryNext)
    }

    const completionPath = buildLoginCompletionPath(nextPath)
    const redirectUrl = new URL(completionPath, getPublicOrigin(request))
    const redirectResponse = NextResponse.redirect(redirectUrl, 303)
    redirectResponse.cookies.set("auth_token", token, {
      httpOnly: true,
      maxAge: AUTH_COOKIE_MAX_AGE,
      path: "/",
      sameSite: "lax",
      secure: isSecurePublicRequest(request),
    })
    return redirectResponse
  } catch (error) {
    const reason = error instanceof Error && error.name === "TimeoutError" ? "timeout" : "unavailable"
    console.error("Local login backend request failed:", reason)
    return loginRedirect(request, "local_login_unavailable", retryNext)
  }
}
