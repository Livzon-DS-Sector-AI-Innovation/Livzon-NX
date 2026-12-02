import type { NextRequest } from "next/server"

import { handleLocalLogin } from "./handler"

export async function POST(request: NextRequest) {
  return handleLocalLogin(request)
}
