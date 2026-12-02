import { EquipmentPage } from '@/components/equipment'
import { EquipmentQueryFailure, isEquipmentQueryAccessError } from '@/components/equipment/EquipmentQueryFailure'
import { EQUIPMENT_LEDGER_PAGE_SIZE } from '@/lib/api/equipment-ledger'
import {
  fetchEquipments,
  fetchEquipmentStatistics,
  fetchDepartments,
} from '@/actions/equipment'

export default async function AssetsView({ workshopCode }: { workshopCode: string }) {
  const [equipmentsResult, statsResult, departmentsResult] = await Promise.allSettled([
    fetchEquipments({ workshop: workshopCode, page: 1, page_size: EQUIPMENT_LEDGER_PAGE_SIZE }),
    fetchEquipmentStatistics(workshopCode),
    fetchDepartments(),
  ])

  for (const result of [equipmentsResult, statsResult]) {
    if (result.status === 'rejected' && isEquipmentQueryAccessError(result.reason)) {
      return <EquipmentQueryFailure status={result.reason.status} />
    }
  }

  return (
    <EquipmentPage
      workshopCode={workshopCode}
      initialLedger={equipmentsResult.status === 'fulfilled' ? equipmentsResult.value : null}
      initialStatistics={statsResult.status === 'fulfilled' ? statsResult.value : null}
      initialDepartments={departmentsResult.status === 'fulfilled' ? departmentsResult.value : null}
    />
  )
}
