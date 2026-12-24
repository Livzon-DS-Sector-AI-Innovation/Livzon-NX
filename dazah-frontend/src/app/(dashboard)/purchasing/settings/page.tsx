import { notFound, redirect } from 'next/navigation'
import { IdentityUnavailable } from '@/components/auth/IdentityUnavailable'
import { ProcurementSettingsTabs } from '@/components/purchasing'
import {
  fetchContractLedgerConfig,
  fetchMaterialSourceConfig,
} from '@/lib/api/purchasing'
import { getAuthHeaders, getCurrentSession } from '@/lib/auth'
import { canManageProcurementImports } from '@/lib/menu-config'

export const dynamic = 'force-dynamic'

export default async function ProcurementSettingsPage() {
  const { user, status } = await getCurrentSession()
  if (status === 'unavailable') return <IdentityUnavailable />
  if (!user) redirect('/login')
  if (user.role !== 'admin') {
    if (!canManageProcurementImports(user.page_permissions)) notFound()
    return <ProcurementSettingsTabs importsOnly />
  }

  const headers = await getAuthHeaders()
  const [response, ledgerResponse] = await Promise.all([
    fetchMaterialSourceConfig(headers).catch(() => null),
    fetchContractLedgerConfig(headers).catch(() => null),
  ])

  return (
    <ProcurementSettingsTabs
      initialConfig={response?.data ?? null}
      initialLoadFailed={response === null}
      initialLedgerConfig={ledgerResponse?.data ?? null}
      initialLedgerLoadFailed={ledgerResponse === null}
    />
  )
}
