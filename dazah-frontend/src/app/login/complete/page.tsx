import { AuthCompletion } from '@/components/auth/AuthCompletion'
import { normalizeLoginTarget } from '@/lib/login-target'

export const dynamic = 'force-dynamic'

interface AuthCompletionPageProps {
  searchParams: Promise<{
    next?: string | string[]
  }>
}

export default async function AuthCompletionPage({
  searchParams,
}: AuthCompletionPageProps) {
  const params = await searchParams
  return <AuthCompletion nextPath={normalizeLoginTarget(params.next)} />
}
