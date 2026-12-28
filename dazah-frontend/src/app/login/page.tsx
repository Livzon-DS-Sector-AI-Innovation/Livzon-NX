import { redirect } from 'next/navigation'
import { getCurrentSession } from '@/lib/auth'
import { LoginPanel } from '@/components/auth/LoginPanel'
import { getLocalLoginMode } from '@/lib/local-auth'
import { normalizeLoginTarget } from '@/lib/login-target'
import { getPostLoginPath } from '@/lib/menu-config'

export const dynamic = 'force-dynamic'

interface LoginPageProps {
  searchParams: Promise<{
    view?: string
    error?: string | string[]
    next?: string | string[]
  }>
}

export default async function LoginPage({ searchParams }: LoginPageProps) {
  const params = await searchParams
  const error = Array.isArray(params.error) ? params.error[0] : params.error
  const { user, status } = await getCurrentSession()

  if (user) {
    const destination = getPostLoginPath(user, params.next)
    if (!user.impersonation && (params.view === 'resume' || !params.next || error)) {
      return (
        <LoginPanel
          resume
          error={error}
          accountId={user.id}
          feishuAccount={user.auth_source === 'feishu'}
          displayName={user.name || user.username || undefined}
          nextPath={destination}
          localLoginMode="disabled"
        />
      )
    }
    redirect(destination)
  }

  return (
    <LoginPanel
      error={error ?? (status === 'unavailable' ? 'session_unavailable' : undefined)}
      nextPath={normalizeLoginTarget(params.next)}
      localLoginMode={getLocalLoginMode()}
    />
  )
}
