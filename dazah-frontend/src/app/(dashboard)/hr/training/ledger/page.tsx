import { PageHeading } from '@/components/shared/PageHeading'
export const dynamic = 'force-dynamic'

import TrainingLedgerPageClient from '@/components/hr/TrainingLedgerPageClient'

export default function TrainingLedgerPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="培训台账" description="年度培训统计表与 ESG 培训报表（SMP-HR-002-14）" />
      <TrainingLedgerPageClient />
    </div>
  )
}
