'use client'

import PlatformNotice from '@/components/shared/PlatformNotice'

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { consumeSessionFeedback, loginIssue, markVerifiedSession } from './loginFeedback'
import { AuthEmblem, AuthIcon } from './AuthIcon'
import { AuthCompletion } from './AuthCompletion'
import { openFeishuPopup, reportFeishuPopup } from './feishuPopup'
import { expectRedirectAccount, forgetAccount, rememberAccount, useRecentAccounts } from './recentAccounts'

import type { LocalLoginMode } from '@/lib/local-auth'
import { buildLoginCompletionPath } from '@/lib/login-target'

import { AuthLayout } from './AuthLayout'
import s from './AuthLayout.module.css'

const errorMessages: Record<string, string> = {
  session_unavailable: '暂时无法验证已有登录状态，请刷新页面或重新登录。',
  feishu_service_unavailable: '飞书登录服务暂时不可用，请稍后重试。',
  feishu_not_configured: '飞书应用凭证未配置，请联系系统管理员。',
  redirect_uri_missing: '飞书回调地址未配置，请联系系统管理员。',
  invalid_state: '登录状态已失效，请重新发起授权。',
  missing_code: '飞书未返回授权码，请重新登录。',
  access_denied: '你已取消飞书授权。',
  account_disabled: '账号已停用，请联系系统管理员。',
  callback_failed: '飞书授权登录失败，请稍后重试。',
  local_login_failed: '账号或密码不正确，请重新输入。',
  local_login_forbidden: '本地登录当前不可用，或该账号无权使用本地登录。',
  local_login_invalid: '账号或密码格式不正确，请检查后重试。',
  local_login_rate_limited: '登录尝试过于频繁，请稍后重试。',
  local_login_unavailable: '本地登录服务暂时不可用，请稍后重试。',
  missing_credentials: '请输入账号和密码。',
}

interface LoginPanelProps {
  resume?: boolean
  accountId?: string
  feishuAccount?: boolean
  displayName?: string
  error?: string
  nextPath: string
  localLoginMode: LocalLoginMode
}

export function LoginPanel({
  resume,
  accountId,
  feishuAccount,
  displayName,
  error,
  nextPath,
  localLoginMode,
}: LoginPanelProps) {
  const closePopup = useRef<(() => void) | null>(null)
  const accounts = useRecentAccounts()
  const [choosing, setChoosing] = useState(false)
  const [selectedId, setSelectedId] = useState<string>()
  const history = accounts.filter((account) => account.id !== accountId)
  const selected = history.find((account) => account.id === selectedId) ?? (resume ? undefined : history[0])
  const active = resume && !selected
  const [issueCode, setIssueCode] = useState(error)
  const [feedback, setFeedback] = useState<ReturnType<typeof consumeSessionFeedback>>()
  const feedbackConsumed = useRef(false)
  const [expectedAccount, setExpectedAccount] = useState<string>()
  useEffect(() => {
    if (resume) markVerifiedSession()
    if (resume && feishuAccount && accountId && displayName) rememberAccount(accountId, displayName)
  }, [resume, feishuAccount, accountId, displayName])
  const [popupOpen, setPopupOpen] = useState(false)
  const [checking, setChecking] = useState<'quick' | 'feishu' | null>(null)
  const redirectTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const recoveryTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const pending = useRef(false)
  const localError = Boolean(error?.startsWith('local_') || error === 'missing_credentials')
  const [showLocalLogin, setShowLocalLogin] = useState(localError)
  const [isRedirecting, setIsRedirecting] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [navigationError, setNavigationError] = useState<string | null>(null)
  const isBusy = isRedirecting || isSubmitting

  const message = getLoginErrorMessage(issueCode)
  const feishuHref = buildFeishuLoginHref(nextPath)
  const localLoginAvailable = localLoginMode !== 'disabled'
  const emergencyOnly = localLoginMode === 'admin_only'

  useEffect(() => {
    expectRedirectAccount()
    if (error) reportFeishuPopup(error)
  }, [error])

  useEffect(() => {
    function resetNavigation(event: PageTransitionEvent) {
      if (closePopup.current && !event.persisted) return
      closePopup.current?.()
      closePopup.current = null
      setPopupOpen(false)
      pending.current = false
      setIsRedirecting(false)
      setIsSubmitting(false)
      if (redirectTimer.current) clearTimeout(redirectTimer.current)
      if (recoveryTimer.current) clearTimeout(recoveryTimer.current)
    }
    window.addEventListener('pageshow', resetNavigation)
    return () => {
      window.removeEventListener('pageshow', resetNavigation)
      closePopup.current?.()
      if (redirectTimer.current) clearTimeout(redirectTimer.current)
      if (recoveryTimer.current) clearTimeout(recoveryTimer.current)
    }
  }, [])

  function beginNavigation() {
    if (pending.current) return false
    pending.current = true
    setNavigationError(null)
    recoveryTimer.current = setTimeout(() => {
      pending.current = false
      setIsRedirecting(false)
      setIsSubmitting(false)
      setNavigationError('页面跳转耗时较长，请检查网络后重试。')
    }, 12000)
    return true
  }

  function startFeishuLogin() {
    authorize()
  }

  function authorize(id?: string) {
    if (!beginNavigation()) return
    setIssueCode(undefined)
    setFeedback(undefined)
    setExpectedAccount(id)
    setChoosing(false)
    setIsRedirecting(true)
    // Open synchronously during the click, before the browser drops activation.
    closePopup.current = openFeishuPopup(feishuHref, (result) => {
      closePopup.current = null
      pending.current = false
      setPopupOpen(false)
      setIsRedirecting(false)
      if (result === 'complete') {
        setChecking('feishu')
      } else if (result === 'access_denied') {
        setCancelled(true)
        if (resume || id) setNavigationError(getLoginErrorMessage(result))
      } else {
        setIssueCode(result)
      }
    })
    if (closePopup.current) {
      if (recoveryTimer.current) clearTimeout(recoveryTimer.current)
      setPopupOpen(true)
      return
    }
    redirectTimer.current = setTimeout(() => {
      if (!expectRedirectAccount(id) && id) {
        if (recoveryTimer.current) clearTimeout(recoveryTimer.current)
        pending.current = false
        setIsRedirecting(false)
        setNavigationError('无法核对所选账号，请允许弹窗或使用其他飞书账号登录。')
        return
      }
      window.location.assign(feishuHref)
    }, 420)
  }

  useLayoutEffect(() => {
    if (resume || error) return
    let live = true
    queueMicrotask(() => {
      // React can reconnect layout effects after the one-time storage hint has been removed.
      if (!live || feedbackConsumed.current) return
      feedbackConsumed.current = true
      setFeedback(consumeSessionFeedback())
    })
    return () => {
      live = false
    }
  }, [resume, error])
  const signedOut = feedback === 'signedOut'
  const expired = feedback === 'expired'
  const [help, setHelp] = useState(false)
  const [cancelled, setCancelled] = useState(error === 'access_denied')
  const local = localLoginAvailable && showLocalLogin
  const issue = !local && !help ? loginIssue(issueCode) : undefined
  const showAccount = active || (selected && !local && !help)
  const step = isRedirecting
    ? 'connecting'
    : issue
      ? 'issue'
      : expired && !local && !help && !choosing
        ? 'expired'
        : choosing
          ? 'accounts'
          : showAccount
            ? 'resume'
            : local
              ? 'local'
              : help
                ? 'help'
                : cancelled
                  ? 'cancel'
                  : signedOut
                    ? 'signedOut'
                    : 'idle'
  const footer =
    localLoginAvailable && !resume ? (
      <button
        type="button"
        className={s.toggle}
        aria-controls="local-login-form"
        aria-expanded={local}
        disabled={isBusy}
        onClick={() => {
          setHelp(false)
          setFeedback(undefined)
          setChoosing(false)
          setShowLocalLogin(!local)
        }}
      >
        {emergencyOnly ? '管理员应急登录' : '本地账号登录'}
        <AuthIcon name="up" />
      </button>
    ) : null
  const notice = navigationError || (showAccount ? message : localError === local && !cancelled && message)
  const alert = notice && !isBusy && <PlatformNotice type="error" className="mt-4" title={notice} />
  const arrow = (
    <span className={s.arrow}>
      <AuthIcon name="next" />
    </span>
  )
  if (checking) {
    return (
      <AuthCompletion
        nextPath={nextPath}
        expectedUserId={checking === 'quick' ? accountId : expectedAccount}
      />
    )
  }
  return (
    <AuthLayout cycle showAppearance={false} step={step} footer={footer}>
      {isRedirecting ? (
        <>
          <div className={s.busy} aria-hidden="true">
            <span className={s.bird} />
          </div>
          <h2 role="status">{popupOpen ? '等待飞书授权' : '正在连接飞书'}</h2>
          <p>{popupOpen ? '请在飞书窗口确认授权。取消时请同时关闭该窗口。' : '准备企业身份授权'}</p>
          <button
            type="button"
            className={s.sub}
            onClick={() => {
              if (redirectTimer.current) clearTimeout(redirectTimer.current)
              if (recoveryTimer.current) clearTimeout(recoveryTimer.current)
              closePopup.current?.()
              closePopup.current = null
              setPopupOpen(false)
              pending.current = false
              setIsRedirecting(false)
              setCancelled(true)
            }}
          >
            <span>取消</span>
          </button>
        </>
      ) : issue ? (
        <>
          <AuthEmblem name={issue.icon} />
          <h2>{issue.title}</h2>
          <p>{issue.description}</p>
          <button
            type="button"
            className={s.primary}
            onClick={() => {
              if (issueCode === 'session_unavailable') window.location.reload()
              else authorize(issueCode === 'account_disabled' ? undefined : expectedAccount)
            }}
          >
            {issue.action === '重新授权' && <span className={s.bird} aria-hidden="true" />}
            {issue.action}
            {arrow}
          </button>
          <button
            className={s.sub}
            type="button"
            onClick={() => {
              setIssueCode(undefined)
              setCancelled(false)
              const url = new URL(window.location.href)
              if (url.searchParams.has('error')) {
                url.searchParams.delete('error')
                window.history.replaceState(window.history.state, '', url)
              }
            }}
          >
            <span>返回登录页</span>
          </button>
        </>
      ) : choosing ? (
        <>
          <h2>选择企业账号</h2>
          <div className={s.history}>
            {resume && (
              <button
                type="button"
                className={s.account}
                onClick={() => {
                  setSelectedId(undefined)
                  setChoosing(false)
                }}
              >
                <AccountLabel name={displayName} status="当前账号已登录" />
              </button>
            )}
            {history.map((account) => (
              <div className={s.historyRow} key={account.id}>
                <button
                  type="button"
                  className={s.account}
                  onClick={() => {
                    setSelectedId(account.id)
                    setNavigationError(null)
                    setChoosing(false)
                  }}
                >
                  <AccountLabel name={account.name} status="需飞书授权" />
                </button>
                <button
                  type="button"
                  className={s.remove}
                  aria-label={'移除历史账号 ' + account.name}
                  onClick={() => {
                    if (!forgetAccount(account.id)) {
                      setNavigationError('无法移除本机登录记录，请检查浏览器存储权限。')
                      return
                    }
                    setNavigationError(null)
                    if (account.id === selectedId) setSelectedId(undefined)
                    if (history.length === 1) setChoosing(false)
                  }}
                >
                  移除
                </button>
              </div>
            ))}
          </div>
          {alert}
          <button type="button" className={s.primary} onClick={startFeishuLogin}>
            <span>使用其他飞书账号</span>
          </button>
          <button type="button" className={s.sub} onClick={() => setChoosing(false)}>
            <AuthIcon name="back" />
            <span>返回</span>
          </button>
        </>
      ) : showAccount ? (
        <>
          {expired ? <AuthEmblem name="clock" /> : <Badge />}
          <h2>{active ? '欢迎回来' : expired ? '登录已过期' : signedOut ? '已退出登录' : '欢迎登录'}</h2>
          {expired && <p>重新验证企业身份后，继续上次的工作。</p>}
          {signedOut && <p>已结束本次平台会话</p>}
          <button
            type="button"
            className={s.account}
            onClick={() => {
              setFeedback(undefined)
              if (history.length) setChoosing(true)
              else startFeishuLogin()
            }}
            aria-label="切换飞书账号"
          >
            <AccountLabel
              name={selected?.name ?? displayName}
              status={
                active ? '当前账号已登录' : selected === accounts[0] ? '上次登录的账号' : '历史登录账号'
              }
            />
            <span className={s.switchAccount}>
              切换 <AuthIcon name="next" />
            </span>
          </button>
          {alert}
          {active ? (
            <div className={s.choices}>
              <a className={s.alt} href="/auth/logout">
                <span>退出登录</span>
              </a>
              <a
                className={s.primary}
                href={nextPath}
                onClick={(event) => {
                  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                  event.preventDefault()
                  setChecking('quick')
                }}
              >
                继续进入工作台
              </a>
            </div>
          ) : (
            <>
              <button type="button" className={s.primary} onClick={() => authorize(selected?.id)}>
                <span className={s.bird} aria-hidden="true" />
                {expired ? '重新登录' : '重新授权登录'}
                {arrow}
              </button>
              <button type="button" className={s.sub}
                onClick={expired ? () => setFeedback(undefined) : startFeishuLogin}>
                <span>{expired ? '返回登录页' : '使用其他飞书账号'}</span>
              </button>
            </>
          )}
        </>
      ) : local ? (
        <>
          <h2>{emergencyOnly ? '管理员应急登录' : '本地账号登录'}</h2>
          {alert}
          <form
            id="local-login-form"
            action="/auth/local-login"
            method="post"
            className={s.localForm}
            onSubmit={(event) => {
              if (!beginNavigation()) {
                event.preventDefault()
                return
              }
              setIsSubmitting(true)
            }}
          >
            <input type="hidden" name="next" value={nextPath} />
            {emergencyOnly && (
              <p className={s.hint}>仅用于飞书认证故障期间的系统恢复，普通本地账号无法登录。</p>
            )}
            <label className={s.field}>
              <span>账号</span>
              <input name="username" autoComplete="username" required />
            </label>
            <label className={s.field}>
              <span>密码</span>
              <input name="password" type="password" autoComplete="current-password" required />
            </label>
            <button type="submit" className={s.primary} disabled={isBusy} aria-busy={isSubmitting}>
              {isSubmitting ? '正在验证账号…' : '验证并进入系统'}
            </button>
          </form>
          <button className={s.sub} type="button" disabled={isBusy} onClick={() => setShowLocalLogin(false)}>
            <AuthIcon name="back" />
            <span>返回</span>
          </button>
        </>
      ) : help ? (
        <>
          <h2>登录帮助</h2>
          <div className={s.guides}>
            {questions.map(([q, a], i) => (
              <details key={q} open={i === 0}>
                <summary>
                  <span>{q}</span>
                  <AuthIcon name="down" />
                </summary>
                <p>{a}</p>
              </details>
            ))}
          </div>
          <button type="button" className={s.sub} onClick={() => setHelp(false)}>
            <AuthIcon name="back" />
            <span>返回</span>
          </button>
        </>
      ) : (
        <>
          {expired ? <AuthEmblem name="clock" /> : <Badge />}
          <h2>{expired ? '登录已过期' : cancelled ? '已取消授权' : signedOut ? '已退出登录' : '欢迎登录'}</h2>
          <p>
            {expired
              ? '重新验证企业身份后，继续上次的工作。'
              : cancelled
                ? '未进入平台，可随时重新登录'
                : signedOut
                  ? '已结束本次平台会话'
                  : '仅限已获授权的企业成员访问'}
          </p>
          {alert}
          <button type="button" className={s.primary} onClick={startFeishuLogin}>
            <span className={s.bird} aria-hidden="true" />
            <span>{expired ? '重新登录' : cancelled ? '重新授权' : '使用飞书登录'}</span>
            {arrow}
          </button>
          <button className={s.sub} type="button"
            onClick={() => expired ? setFeedback(undefined) : setHelp(true)}>
            {!expired && <AuthIcon name="help" />}
            <span>{expired ? '返回登录页' : '登录遇到问题？'}</span>
          </button>
        </>
      )}
    </AuthLayout>
  )
}

const questions = [
  ['找不到企业账号怎么办？', '在飞书中切换到丽珠集团所属组织，再回到这里重新登录。'],
  ['授权后仍无法进入平台？', '先核对当前账号。若提示暂无权限，请联系企业管理员开通对应的业务权限。'],
  [
    '共用电脑如何退出？',
    '进入平台后，点击左下角的个人头像，选择“退出登录”。离开共用电脑前，也请退出飞书客户端。',
  ],
]

function Badge() {
  return (
    <div className={s.visual} data-emblem="badge">
      <div className={s.image} aria-hidden="true">
        <div className={s.shadow} />
        <div className={s.token}>
          <div className={s.violet} />
          <div className={s.pass}>
            <div className={s.halo} />
            <div className={s.head} />
            <div className={s.ink} />
            <div className={s.slot} />
            <div className={s.clip}>
              <i />
            </div>
          </div>
          <div className={s.seal}>
            <AuthIcon name="check" />
          </div>
        </div>
      </div>
    </div>
  )
}

function AccountLabel({ name, status }: { name?: string; status: string }) {
  return (
    <>
      <span className={s.avatar} aria-hidden="true">
        {Array.from(name || '企').at(-1)}
      </span>
      <span className={s.identity}>
        <strong>{name || '当前企业账号'}</strong>
        <small>{status}</small>
      </span>
    </>
  )
}

export function buildFeishuLoginHref(nextPath: string): string {
  const completionPath = buildLoginCompletionPath(nextPath)
  return `/auth/login?next=${encodeURIComponent(completionPath)}`
}

export function getLoginErrorMessage(error?: string): string | null {
  return error
    ? Object.hasOwn(errorMessages, error)
      ? errorMessages[error]
      : '登录失败，请重新尝试。'
    : null
}
