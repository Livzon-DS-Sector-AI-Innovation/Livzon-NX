import Link from 'next/link'
import { cookies } from 'next/headers'
import { redirect } from 'next/navigation'

import { AuthLayout } from '@/components/auth/AuthLayout'
import styles from '@/components/auth/AuthLayout.module.css'
import { LogoutForm } from '@/components/auth/LogoutForm'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { IMPERSONATION_COOKIE, IMPERSONATION_RECOVERY_PATH } from '@/lib/impersonation'

export default async function LogoutPage({ searchParams }: {
  searchParams: Promise<{ error?: string | string[] }>
}) {
  const session = await cookies()
  if (session.get(IMPERSONATION_COOKIE)) redirect(IMPERSONATION_RECOVERY_PATH)
  if (!session.get('auth_token')?.value) redirect('/login')
  const unconfirmed = (await searchParams).error === 'unconfirmed'

  return (
    <AuthLayout>
      <div className={styles.completionCard}>
        <h2>确认退出登录</h2>
        <p className={styles.completionDescription}>退出将结束此账号在所有设备上的登录。</p>
        {unconfirmed && (
          <PlatformNotice type="error" className="mt-4" title="暂时无法确认退出结果，请重试。" showRulesLink={false} />
        )}
        <div className={styles.completionActions}>
          <LogoutForm buttonClassName={styles.primaryButton} label={unconfirmed ? '重试退出' : '退出登录'} />
          <Link href="/" className={styles.secondaryButton}>返回工作台</Link>
        </div>
      </div>
    </AuthLayout>
  )
}
