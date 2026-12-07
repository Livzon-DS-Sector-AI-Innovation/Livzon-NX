import { DeviationPage } from '@/components/quality/DeviationPage'
import { QualityQueryProvider } from '@/components/quality/QualityQueryProvider'

export default function DeviationLedgerPage() {
  return (
    <QualityQueryProvider>
      <DeviationPage />
    </QualityQueryProvider>
  )
}
