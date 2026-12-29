import { PageHeading } from '@/components/shared/PageHeading'
import { Suspense } from 'react'
import { Spin } from 'antd'
import { TrainerListClient } from '@/components/hr'

export const dynamic = 'force-dynamic'

export default function TrainerPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="培训师管理" description="管理企业内部培训师清单（APP8-SMP-HR-002-14）" />

      <Suspense fallback={<Spin size="large" className="flex justify-center py-12" />}>
        <TrainerListClient />
      </Suspense>
    </div>
  )
}
