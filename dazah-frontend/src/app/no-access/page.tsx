import { redirect } from 'next/navigation'
import { IdentityUnavailable } from '@/components/auth/IdentityUnavailable'
import { getCurrentSession } from '@/lib/auth'
import { getFirstAuthorizedModulePath, NO_AUTHORIZED_PAGE_PATH } from '@/lib/menu-config'
import { AntdProvider } from '@/components/AntdProvider'
import { ImpersonationBanner } from '@/components/auth/ImpersonationBanner'
import { LogoutForm } from '@/components/auth/LogoutForm'
import { AuthLayout } from '@/components/auth/AuthLayout'
import { AuthEmblem } from '@/components/auth/AuthIcon'
import { buildLoginCompletionPath } from '@/lib/login-target'
import styles from '@/components/auth/AuthLayout.module.css'

export default async function NoAccessPage() {
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />
  if (!user) redirect('/login')
  const landingPath = getFirstAuthorizedModulePath(user)
  if (landingPath !== NO_AUTHORIZED_PAGE_PATH) redirect(landingPath)

  if (!user.impersonation) {
    return (
      <AuthLayout step="denied">
        <AuthEmblem name="shield" />
        <h2>暂未开通平台权限</h2>
        <p>请联系管理员为你分配模块和页面权限。授权完成后，可重新检查权限进入系统。</p>
        <form action="/" method="get" className={styles.recheck}>
          <button type="submit" className={styles.primary}>
            重新检查权限
          </button>
        </form>
        <div className={styles.deniedActions}>
          <a
            className={styles.sub}
            href={'/auth/login?next=' + encodeURIComponent(buildLoginCompletionPath('/'))}
          >
            切换飞书账号
          </a>
          <LogoutForm buttonClassName={styles.sub} label="退出登录" />
        </div>
      </AuthLayout>
    )
  }

  return (
    <main className="flex min-h-screen flex-col bg-[var(--color-surface)] p-6">
      <AntdProvider>
        <ImpersonationBanner name={user.name} expiresAt={user.impersonation.expires_at} />
      </AntdProvider>
      <section className="m-auto w-full max-w-xl rounded-[var(--rounded-lg)] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-8 text-center">
        <h1 className="text-[22px] font-semibold text-[var(--color-charcoal)]">
          账号已登录，暂未分配可访问的业务页面
        </h1>
        <p className="mt-3 text-[14px] leading-6 text-[var(--color-steel)]">
          请联系管理员为你分配模块和页面权限。授权完成后，可重新检查权限进入系统。
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-4">
          <form action="/" method="get">
            <button
              type="submit"
              className="rounded-[var(--rounded-sm)] bg-[var(--color-primary)] px-4 py-2 text-[14px] font-medium text-white hover:bg-[var(--color-primary-pressed)]"
            >
              重新检查权限
            </button>
          </form>
        </div>
      </section>
    </main>
  )
}
