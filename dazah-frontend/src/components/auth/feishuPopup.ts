// The OAuth provider can sever window.opener under COOP. Keep the random
// channel name in this popup's own tab, never in the authorization URL.
const POPUP_KEY = 'dazah.feishu.popup'
const CHANNEL_PREFIX = 'dazah.feishu.'
const AUTHORIZATION_MS = 300_000 // Lifetime of the backend OAuth state cookie.

const results = [
  'complete',
  'access_denied',
  'invalid_state',
  'missing_code',
  'account_disabled',
  'callback_failed',
  'feishu_not_configured',
  'redirect_uri_missing',
  'feishu_service_unavailable',
] as const
type PopupResult = (typeof results)[number]

function isResult(value: unknown): value is PopupResult {
  return results.some((result) => result === value)
}

export function openFeishuPopup(href: string, finish: (result: PopupResult | 'timeout') => void) {
  if (!window.BroadcastChannel || !window.crypto?.getRandomValues) return null
  let popup: Window | null = null
  let channel: BroadcastChannel | undefined
  let timer: number | undefined
  let disposed = false
  function dispose() {
    if (disposed) return
    disposed = true
    window.clearTimeout(timer)
    channel?.close()
    try {
      popup?.close()
    } catch {
      /* COOP may already have detached the provider window. */
    }
  }
  try {
    const id = window.crypto.getRandomValues(new Uint32Array(4)).join('-')
    const left = Math.max(0, window.screenX + Math.round((window.outerWidth - 620) / 2))
    const top = Math.max(0, window.screenY + Math.round((window.outerHeight - 760) / 2))
    popup = window.open(
      'about:blank',
      '_blank',
      'popup,width=620,height=760,left=' + left + ',top=' + top,
    )
    if (!popup) return null
    popup.opener = null
    popup.sessionStorage.setItem(POPUP_KEY, id)
    channel = new BroadcastChannel(CHANNEL_PREFIX + id)
    channel.onmessage = ({ data, origin }: MessageEvent<unknown>) => {
      if (disposed || origin !== window.location.origin || !isResult(data)) return
      dispose()
      finish(data)
    }
    timer = window.setTimeout(() => {
      dispose()
      finish('timeout')
    }, AUTHORIZATION_MS)
    popup.location.replace(href)
    return dispose
  } catch {
    dispose()
    return null
  }
}

// A completion signal only tells the parent to re-read the server session.
// Neither the account, credentials nor the destination are sent over the channel.
export function reportFeishuPopup(error?: string): boolean {
  try {
    const id = window.sessionStorage.getItem(POPUP_KEY)
    if (!id || !window.BroadcastChannel) return false
    window.sessionStorage.removeItem(POPUP_KEY)
    const channel = new BroadcastChannel(CHANNEL_PREFIX + id)
    channel.postMessage(
      error === undefined
        ? 'complete'
        : isResult(error) && error !== 'complete'
          ? error
          : 'callback_failed',
    )
    channel.close()
    window.close()
    return true
  } catch {
    return false
  }
}
