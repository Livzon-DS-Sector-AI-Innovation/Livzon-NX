import { getCurrentSession } from '@/lib/auth'
import type { ReactNode } from 'react'
import { PageViewState } from '@/components/shared/PageViewState'

export default async function EquipmentLayout({ children }: { children: ReactNode }) {
  const { user } = await getCurrentSession()
  return <PageViewState serverAccount={user?.id}>{children}</PageViewState>
}
