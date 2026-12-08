'use client'

import { useQuery } from '@tanstack/react-query'
import { Button, Typography } from 'antd'
import type { ReactNode } from 'react'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, type Options } from '@/lib/api/energy-ledger'
import styles from './EnergyWorkspace.module.css'

export type EnergyMode = 'overview' | 'reports' | 'settings'

export function useEnergyLedgerOptions() {
  return useQuery({ queryKey: ['energy-ledger', 'options'], queryFn: () => ledgerRequest<Options>('/ledger-options') })
}

function EnergyOptionsNotice() {
  const options = useEnergyLedgerOptions()
  if (!options.error) return null

  return <PlatformNotice type="error" title={options.error.message} action={<Button onClick={() => void options.refetch()}>重试</Button>} />
}

export function EnergyWorkspace({ mode, children }: { mode: EnergyMode; children: ReactNode }) {
  const workspaceClass = mode === 'overview' ? styles.dashboardWorkspace : mode === 'reports' ? styles.reportsWorkspace : ''
  return <main className={`${styles.workspace} ${workspaceClass}`}>
    {mode === 'settings' ? <Typography.Title level={3}>配置管理</Typography.Title> : <EnergyOptionsNotice />}
    {children}
  </main>
}
