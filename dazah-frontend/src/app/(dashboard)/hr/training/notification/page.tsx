import { PageHeading } from '@/components/shared/PageHeading'
import TrainingNotificationClient from '@/components/hr/TrainingNotificationClient'

export default function TrainingNotificationPage() {
  return (
    <div className="space-y-6">
      <PageHeading title="培训通知" description="填写培训信息，自动生成培训通知 Word 文档" />

      <TrainingNotificationClient />
    </div>
  )
}
