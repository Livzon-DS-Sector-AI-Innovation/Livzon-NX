import { redirect } from 'next/navigation'
import { IdentityUnavailable } from '@/components/auth/IdentityUnavailable'
import { getCurrentSession } from '@/lib/auth'
import { getFirstAuthorizedModulePath } from '@/lib/menu-config'

export const dynamic = 'force-dynamic'

export default async function RootPage() {
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />
  redirect(user ? getFirstAuthorizedModulePath(user) : '/login')
}
