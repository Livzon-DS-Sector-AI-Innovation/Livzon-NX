import { EnergyDashboard } from '@/components/energy/EnergyDashboard'
import EnergyLedgerPage from '@/components/energy/EnergyLedgerPage'

export const dynamic = 'force-dynamic'

export default function EnergyPage() {
  return <EnergyLedgerPage mode="overview"><EnergyDashboard /></EnergyLedgerPage>
}
