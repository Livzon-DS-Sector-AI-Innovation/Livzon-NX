import { PageHeading } from '@/components/shared/PageHeading'
import { Suspense } from 'react'
import { Spin } from 'antd'
import { PlanTrackingClient } from '@/components/hr'

export const dynamic = 'force-dynamic'

export default function PlanTrackingPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="培训计划跟踪" description="按年按月跟踪公司级/部门级年度培训计划执行情况（APP11-SMP-HR-002-14）" />

      <Suspense fallback={<Spin size="large" className="flex justify-center py-12" />}>
        <PlanTrackingClient />
      </Suspense>
    </div>
  )
}
