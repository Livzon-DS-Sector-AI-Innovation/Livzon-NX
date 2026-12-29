// A display hint only. The server still decides whether a session is valid.
const VERIFIED = 'dazah.login.verified'

export function markVerifiedSession() {
  try {
    localStorage.setItem(VERIFIED, '1')
  } catch {
    // Optional storage may be disabled.
  }
}

export function consumeSessionFeedback(): 'signedOut' | 'expired' | undefined {
  let signedOut = false
  try {
    const time = Number(sessionStorage.getItem('dazah.logoutTransition'))
    sessionStorage.removeItem('dazah.logoutTransition')
    const navigation = performance.getEntriesByType?.('navigation')[0]
    signedOut = Boolean(
      time &&
      Date.now() - time < 30000 &&
      typeof PerformanceNavigationTiming !== 'undefined' &&
      navigation instanceof PerformanceNavigationTiming &&
      navigation.redirectCount &&
      navigation.type === 'navigate',
    )
  } catch {
    // Continue even when session storage is blocked.
  }
  try {
    const verified = localStorage.getItem(VERIFIED) === '1'
    localStorage.removeItem(VERIFIED)
    if (!signedOut && verified) return 'expired'
  } catch {
    // The logout redirect is independent of persistent storage.
  }
  return signedOut ? 'signedOut' : undefined
}

export function loginIssue(code?: string) {
  switch (code) {
    case 'timeout':
    case 'invalid_state':
      return {
        icon: 'clock',
        title: code === 'timeout' ? '授权已超时' : '授权已失效',
        description: '本次授权已失效，请重新发起飞书授权。',
        action: '重新授权',
      } as const
    case 'feishu_service_unavailable':
      return {
        icon: 'info',
        title: '暂时无法连接飞书',
        description: '请检查网络连接后重试。',
        action: '重试',
      } as const
    case 'session_unavailable':
      return {
        icon: 'info',
        title: '暂时无法验证登录状态',
        description: '请检查网络连接后重试。',
        action: '重试',
      } as const
    case 'account_disabled':
      return {
        icon: 'shield',
        title: '账号已停用',
        description: '请联系系统管理员或切换飞书账号。',
        action: '切换飞书账号',
      } as const
  }
}
