import { notFound, redirect } from 'next/navigation'
import { IdentityUnavailable } from '@/components/auth/IdentityUnavailable'
import {
  ProcurementMaterialSourceSettingsClient,
  ProcurementPriceImportSettings,
} from '@/components/purchasing'
import { fetchMaterialSourceConfig } from '@/lib/api/purchasing'
import { getAuthHeaders, getCurrentSession } from '@/lib/auth'

export const dynamic = 'force-dynamic'

export default async function ProcurementSettingsPage() {
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />
  if (!user) redirect('/login')
  if (user.role !== 'admin') notFound()

  const response = await fetchMaterialSourceConfig(await getAuthHeaders()).catch(() => null)
  const initialLoadFailed = response === null

  return (
    <div className="space-y-6">
      <ProcurementMaterialSourceSettingsClient
        initialConfig={response?.data ?? null}
        initialLoadFailed={initialLoadFailed}
      />
      <ProcurementPriceImportSettings />
    </div>
  )
}
