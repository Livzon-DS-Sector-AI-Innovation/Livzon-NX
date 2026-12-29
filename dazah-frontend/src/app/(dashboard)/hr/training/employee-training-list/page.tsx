import { PageHeading } from '@/components/shared/PageHeading'
import { Suspense } from 'react'
import { Spin } from 'antd'
import { EmployeeTrainingListClient } from '@/components/hr'

export const dynamic = 'force-dynamic'

export default function EmployeeTrainingListPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="员工培训清单" description="按人员汇总培训台账培训信息（HR-QD-01），支持配置人员、筛选与导出" />

      <Suspense fallback={<Spin size="large" className="flex justify-center py-12" />}>
        <EmployeeTrainingListClient />
      </Suspense>
    </div>
  )
}