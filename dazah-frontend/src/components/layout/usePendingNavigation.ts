import { useEffect, useState } from "react"

export function usePendingNavigation(currentHref: string, timeoutMs = 15_000) {
  const [request, setRequest] = useState<{ from: string; target: string }>()

  // Discard a completed request even when history immediately returns to its origin.
  if (request && request.from !== currentHref) setRequest(undefined)

  useEffect(() => {
    if (!request) return
    const timer = window.setTimeout(() => setRequest(undefined), timeoutMs)
    return () => window.clearTimeout(timer)
  }, [request, timeoutMs])

  function setPending(target?: string) {
    setRequest(target ? { from: currentHref, target } : undefined)
  }

  return [request?.target, setPending] as const
}
