import { getUserErrorMessage } from '@/lib/user-error'
import Alert from '@/components/shared/PlatformNotice'

import { RegistrationSettingsPage, RegistrationQueryProvider } from '@/components/registration'
import {
  fetchCertificateReminderRecipientsServer,
  fetchCertificateReminderSettingsServer,
} from '@/lib/api/server/registration'
import {
  fetchRegulatoryTrackerNotificationRecipientsServer,
  fetchRegulatoryTrackerNotificationSettingsServer,
} from '@/lib/api/server/regulatoryTracker'
import type {
  CertificateReminderRecipientOption,
  CertificateReminderSetting,
} from '@/types/registration'

export const dynamic = 'force-dynamic'

export default async function RegistrationSettingsPageRoute() {
  let reminderSettings: CertificateReminderSetting
  let reminderRecipients: CertificateReminderRecipientOption[]

  try {
    ;[reminderSettings, reminderRecipients] = await Promise.all([
      fetchCertificateReminderSettingsServer(),
      fetchCertificateReminderRecipientsServer(),
    ])
  } catch (error) {
    return (
      <Alert
        type="error"
        showIcon
        title="注册设置加载失败"
        description={getUserErrorMessage(error instanceof Error ? error.message : '注册设置加载失败', '注册设置加载失败')}
      />
    )
  }

  const [notificationSettings, notificationRecipients] = await Promise.all([
    fetchRegulatoryTrackerNotificationSettingsServer().catch(() => null),
    fetchRegulatoryTrackerNotificationRecipientsServer().catch(() => null),
  ])

  return (
    <RegistrationQueryProvider>
      <RegistrationSettingsPage
        reminderSettings={reminderSettings}
        reminderRecipients={reminderRecipients}
        notificationSettings={notificationSettings}
        notificationRecipients={notificationRecipients}
      />
    </RegistrationQueryProvider>
  )
}
