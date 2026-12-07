'use client'

import { useQuery } from '@tanstack/react-query'
import { Button, Typography } from 'antd'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, type Options } from '@/lib/api/energy-ledger'
import { EnergyDashboard } from './EnergyDashboard'
import { EnergyReportsClient } from './EnergyReportsClient'
import { EnergySettingsClient } from './EnergySettingsClient'
import styles from './EnergyWorkspace.module.css'

export type EnergyMode = 'overview' | 'reports' | 'settings'
export function EnergyWorkspace({ mode }: { mode: EnergyMode }) {
  const options = useQuery({ queryKey: ['energy-ledger', 'options'], queryFn: () => ledgerRequest<Options>('/ledger-options') })
  const workspaceClass = mode === 'overview' ? styles.dashboardWorkspace : mode === 'reports' ? styles.reportsWorkspace : ''
  return <main className={`${styles.workspace} ${workspaceClass}`}>
    {mode === 'settings' && <Typography.Title level={3}>配置管理</Typography.Title>}
    {mode !== 'settings' && options.error && <PlatformNotice type="error" title={options.error.message} action={<Button onClick={() => void options.refetch()}>重试</Button>} />}
    {mode === 'overview' ? <EnergyDashboard />
      : mode === 'settings' ? <EnergySettingsClient options={options.data} optionsError={options.error} reloadOptions={() => void options.refetch()} />
        : <EnergyReportsClient />}
  </main>
}
