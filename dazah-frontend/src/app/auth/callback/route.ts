import type { NextRequest } from "next/server"

import { handleLocalLogin, loginRedirect } from "../local-login/handler"

export async function GET(request: NextRequest) {
  return loginRedirect(request, "invalid_login_link")
}

export async function POST(request: NextRequest) {
  return handleLocalLogin(request)
}
