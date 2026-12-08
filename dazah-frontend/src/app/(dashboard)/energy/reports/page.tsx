import EnergyLedgerPage from '@/components/energy/EnergyLedgerPage'
import { EnergyReportsClient } from '@/components/energy/EnergyReportsClient'

export default function Page() {
  return <EnergyLedgerPage mode="reports"><EnergyReportsClient /></EnergyLedgerPage>
}
