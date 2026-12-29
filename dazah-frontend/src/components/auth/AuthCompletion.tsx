'use client'

import PlatformNotice from '@/components/shared/PlatformNotice'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'

import { reportFeishuPopup } from './feishuPopup'
import { markVerifiedSession } from './loginFeedback'
import { rememberAccount, takeRedirectAccount } from './recentAccounts'
import { AuthEmblem } from './AuthIcon'
import type { User } from '@/types/user'
import { IDENTITY_ME_PATH, readIdentitySession } from '@/lib/identity-session'
import { getPostLoginPath } from '@/lib/menu-config'

import { AuthLayout } from './AuthLayout'
import { useWorkspaceEntryTransition } from './WorkspaceEntryTransition'
import styles from './AuthLayout.module.css'

interface AuthCompletionProps {
  nextPath: string
  expectedUserId?: User['id']
}

const READY_DURATION_MS = 360
const IDENTITY_TIMEOUT_MS = 10_000

export type AuthCompletionState = 'checking' | 'ready' | 'entering' | 'error' | 'expired'

interface AuthCompletionPresentation {
  title: string
  description: string
  tone: 'primary' | 'success' | 'error'
}

export function getAuthCompletionPresentation(state: AuthCompletionState): AuthCompletionPresentation {
  switch (state) {
    case 'ready':
    case 'entering':
      return {
        title: '登录成功',
        description: '正在打开你的工作台…',
        tone: 'success',
      }
    case 'expired':
      return {
        title: '登录已过期',
        description: '请重新验证企业身份。',
        tone: 'error',
      }
    case 'error':
      return {
        title: '身份验证未完成',
        description: '请检查认证状态后重新登录。',
        tone: 'error',
      }
    default:
      return {
        title: '正在核验访问权限',
        description: '正在确认企业身份…',
        tone: 'primary',
      }
  }
}

function AuthCompletionStatus({ state, user }: { state: AuthCompletionState; user: User | null }) {
  const presentation = getAuthCompletionPresentation(state)
  return (
    <>
      {state === 'checking' ? (
        <div className={styles.busy} aria-hidden="true">
          <span className={styles.bird} />
        </div>
      ) : (
        <AuthEmblem name={state === 'expired' ? 'clock' : state === 'error' ? 'info' : 'check'} />
      )}
      <h2>{presentation.title}</h2>
      <p>{presentation.description}</p>
      {(state === 'ready' || state === 'entering') && (user?.name || user?.username) && (
        <span className={styles.sr}>{user.name || user.username}</span>
      )}
    </>
  )
}

export function AuthCompletion({ nextPath, expectedUserId }: AuthCompletionProps) {
  const router = useRouter()
  const expected = useRef(expectedUserId)
  const beginWorkspaceEntry = useWorkspaceEntryTransition()
  const abortController = useRef<AbortController | null>(null)
  const readyTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [state, setState] = useState<AuthCompletionState>('checking')
  const [user, setUser] = useState<User | null>(null)
  const [failureMessage, setFailureMessage] = useState<string | null>(null)

  const clearPendingWork = useCallback(() => {
    abortController.current?.abort()
    if (readyTimer.current) clearTimeout(readyTimer.current)
  }, [])

  const verifyIdentity = useCallback(async () => {
    clearPendingWork()
    const controller = new AbortController()
    abortController.current = controller
    setFailureMessage(null)
    setState('checking')
    const verificationTimeout = setTimeout(() => {
      setFailureMessage('身份验证超时，请重新验证或返回登录。')
      setState('error')
      controller.abort()
    }, IDENTITY_TIMEOUT_MS)
    controller.signal.addEventListener('abort', () => clearTimeout(verificationTimeout), { once: true })

    try {
      const session = await readIdentitySession(IDENTITY_ME_PATH, {
        credentials: 'same-origin',
        signal: controller.signal,
      })
      if (controller.signal.aborted) return

      if (session.status !== 'authenticated') {
        if (session.status === 'anonymous' && expected.current) {
          setState('expired')
          return
        }
        throw new Error(
          session.status === 'anonymous' || session.upstreamStatus === 403
            ? '登录状态已失效，请返回登录后重试。'
            : '暂时无法确认登录状态，请重新验证。',
        )
      }

      const verifiedUser = session.user
      // A different tab may have changed the shared session after this
      // account was displayed. Ask for a fresh confirmation in that case.
      if (expected.current && (verifiedUser.id !== expected.current || verifiedUser.impersonation)) {
        setFailureMessage('当前登录账号已变更，请返回登录页重新确认。')
        setState('error')
        return
      }
      if (!verifiedUser.impersonation) markVerifiedSession()
      if (!verifiedUser.impersonation && verifiedUser.auth_source === 'feishu') {
        rememberAccount(verifiedUser.id, verifiedUser.name || verifiedUser.username || '')
      }
      setUser(verifiedUser)
      const landingPath = getPostLoginPath(verifiedUser, nextPath)
      router.prefetch(landingPath)
      setState('ready')
      readyTimer.current = setTimeout(() => {
        setState('entering')
        beginWorkspaceEntry(
          landingPath,
          <AuthLayout step="entering">
            <div className={styles.completionCard} data-state="entering">
              <AuthCompletionStatus state="entering" user={verifiedUser} />
            </div>
          </AuthLayout>,
        )
        // Navigation does not depend on browser snapshot APIs or animation
        // events; the retained authentication screen unveils on route commit.
        router.replace(landingPath)
      }, READY_DURATION_MS)
    } catch (error) {
      if (controller.signal.aborted) return
      setFailureMessage(error instanceof Error ? error.message : '暂时无法确认登录状态，请重新验证。')
      setState('error')
    } finally {
      clearTimeout(verificationTimeout)
    }
  }, [beginWorkspaceEntry, clearPendingWork, nextPath, router])

  useEffect(() => {
    const startTimer = window.setTimeout(() => {
      if (reportFeishuPopup()) return
      if (window.location.pathname === '/login/complete') expected.current ??= takeRedirectAccount()
      void verifyIdentity()
    }, 0)
    return () => {
      window.clearTimeout(startTimer)
      clearPendingWork()
    }
  }, [clearPendingWork, verifyIdentity])

  function restartLogin() {
    const loginUrl = `/login?next=${encodeURIComponent(nextPath)}`
    // Inline verification lives on /login. Re-enter it as a new document so
    // the server rechecks the session even if the URL has not changed.
    if (window.location.pathname === '/login' || expected.current)
      window.location.replace(expected.current ? loginUrl + '&view=resume' : loginUrl)
    else router.replace(loginUrl)
  }

  return (
    <AuthLayout step={state}>
      <div className={styles.completionCard} data-state={state} aria-live="polite" aria-atomic="true">
        <AuthCompletionStatus state={state} user={user} />

        {failureMessage && (
          <PlatformNotice type="error" className="mt-4" title={<>{failureMessage}</>} />
        )}

        {state === 'expired' && (
          <button type="button" className={styles.primary} onClick={restartLogin}>返回登录</button>
        )}
        {state === 'error' && (
          <div className={styles.choices}>
            <button type="button" className={styles.primary} onClick={restartLogin}>
              返回登录
            </button>
            <button type="button" className={styles.alt} onClick={() => void verifyIdentity()}>
              重新验证
            </button>
          </div>
        )}
      </div>
    </AuthLayout>
  )
}
