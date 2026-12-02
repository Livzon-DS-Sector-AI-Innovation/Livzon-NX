import { RegulationTrackerPage, RegistrationQueryProvider } from '@/components/registration'
import {
  fetchRegulatoryTrackerDocumentsServer,
  fetchRegulatoryTrackerNotificationStatusServer,
} from '@/lib/api/server/regulatoryTracker'

export const dynamic = 'force-dynamic'

export default async function Page() {
  const today = new Date()
  const publishDateTo = today.toISOString().slice(0, 10)
  const publishDateFromDate = new Date(today)
  publishDateFromDate.setDate(today.getDate() - 6)
  const publishDateFrom = publishDateFromDate.toISOString().slice(0, 10)

  const [initialResult, notificationSettings] = await Promise.all([
    // 主数据不降级：失败时抛出异常由错误边界展示，避免静默吞错
    fetchRegulatoryTrackerDocumentsServer({
      page: 1,
      pageSize: 20,
      publishDateFrom,
      publishDateTo,
    }),
    fetchRegulatoryTrackerNotificationStatusServer().catch(() => null),
  ])

  return (
    <RegistrationQueryProvider>
      <RegulationTrackerPage
        initialResult={initialResult}
        initialNotificationSettings={notificationSettings}
      />
    </RegistrationQueryProvider>
  )
}
