import { redirect } from 'next/navigation'
import { getCurrentSession } from '@/lib/auth'
import { LoginPanel } from '@/components/auth/LoginPanel'
import { getLocalLoginMode } from '@/lib/local-auth'
import { normalizeLoginTarget } from '@/lib/login-target'
import { getPostLoginPath } from '@/lib/menu-config'

export const dynamic = 'force-dynamic'

interface LoginPageProps {
  searchParams: Promise<{
    error?: string | string[]
    next?: string | string[]
  }>
}

export default async function LoginPage({ searchParams }: LoginPageProps) {
  const params = await searchParams
  const error = Array.isArray(params.error) ? params.error[0] : params.error
  const { user, status } = await getCurrentSession()

  if (user) {
    redirect(getPostLoginPath(user, params.next))
  }

  return (
    <LoginPanel
      error={error ?? (status === 'unavailable' ? 'session_unavailable' : undefined)}
      nextPath={normalizeLoginTarget(params.next)}
      localLoginMode={getLocalLoginMode()}
    />
  )
}
