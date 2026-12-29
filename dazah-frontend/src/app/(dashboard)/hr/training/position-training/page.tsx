import { PageHeading } from '@/components/shared/PageHeading'
import { Suspense } from 'react'
import { Spin } from 'antd'
import { PositionTrainingListClient } from '@/components/hr'

export const dynamic = 'force-dynamic'

export default function PositionTrainingPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="岗位培训清单" description="按部门和岗位管理培训教材清单（APP9-SMP-HR-002-14）" />

      <Suspense fallback={<Spin size="large" className="flex justify-center py-12" />}>
        <PositionTrainingListClient />
      </Suspense>
    </div>
  )
}
