import { PageHeading } from '@/components/shared/PageHeading'
import AnnualPlanForm from '@/components/hr/AnnualPlanForm'

export const metadata = {
  title: '新建年度培训计划',
}

export default function NewAnnualPlanPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="新建年度培训计划" description="选择部门并创建新的年度培训计划" />

      <AnnualPlanForm />
    </div>
  )
}
