import { Suspense, type ReactNode } from 'react'
import { EnergyQueryProvider } from './EnergyQueryProvider'
import { EnergyWorkspace, type EnergyMode } from './EnergyWorkspace'

export default function EnergyLedgerPage({ mode, children }: { mode: EnergyMode; children: ReactNode }) {
  return <EnergyQueryProvider>
    <Suspense fallback={<p role="status">正在加载能源工作台…</p>}>
      <EnergyWorkspace mode={mode}>{children}</EnergyWorkspace>
    </Suspense>
  </EnergyQueryProvider>
}
