import { ContractLedgerClient } from '@/components/purchasing'
import { fetchContractLedger } from '@/lib/api/purchasing'
import { getAuthHeaders } from '@/lib/auth'
import type { ContractLedgerListResponse } from '@/types/purchasing'

export const dynamic = 'force-dynamic'

export default async function ContractSummaryPage() {
  let ledger: ContractLedgerListResponse | null = null
  let initialLedgerLoadFailed = false

  try {
    ledger = await fetchContractLedger({ page: 1, page_size: 20 }, await getAuthHeaders())
  } catch {
    initialLedgerLoadFailed = true
  }

  return (
    <div className="space-y-4">
      <div>
        <p className="mb-2 text-[13px] text-[var(--color-stone)]">采购管理 / 合同汇总</p>
        <h1 className="mb-2 text-[22px] font-semibold text-[var(--color-charcoal)]">
          合同汇总
        </h1>
      </div>
      <ContractLedgerClient
        initialResponse={ledger}
        initialLoadFailed={initialLedgerLoadFailed}
      />
    </div>
  )
}
