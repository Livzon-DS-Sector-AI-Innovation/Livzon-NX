import { readAuthorizationFdaRecords, readAuthorizationLedgerRecords } from '@/actions/registration'
import { AuthorizationLetterClient } from '@/components/registration'

export const dynamic = 'force-dynamic'

export default async function AuthorizationLetterPage() {
  const [initialLedger, initialFda] = await Promise.all([
    readAuthorizationLedgerRecords(),
    readAuthorizationFdaRecords(),
  ])

  return (
    <AuthorizationLetterClient
      initialLedger={initialLedger}
      initialFda={initialFda}
    />
  )
}
