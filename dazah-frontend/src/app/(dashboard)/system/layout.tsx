import { IdentityUnavailable } from '@/components/auth/IdentityUnavailable'
import { getCurrentSession } from '@/lib/auth'
import { isSystemAdministrator } from '@/lib/administrator-role'
import { notFound } from 'next/navigation'

export default async function SystemSettingsLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />
  if (!user || !isSystemAdministrator(user)) notFound()
  return children
}
