'use client'

import { useSearchParams } from 'next/navigation'
import { useQuery } from '@tanstack/react-query'
import { Button, Typography } from 'antd'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, type Options } from '@/lib/api/energy-ledger'
import { EnergyDashboard } from './EnergyDashboard'
import { EnergyReportsClient } from './EnergyReportsClient'
import { EnergySettingsClient } from './EnergySettingsClient'
import styles from './EnergyWorkspace.module.css'

export type EnergyMode = 'overview' | 'reports' | 'settings'
const TITLES = { reports: '能源报表', settings: '配置管理' }

export function EnergyWorkspace({ mode }: { mode: EnergyMode }) {
  const params = useSearchParams()
  const options = useQuery({ queryKey: ['energy-ledger', 'options'], queryFn: () => ledgerRequest<Options>('/ledger-options') })
  return <main className={`${styles.workspace}${mode === 'overview' ? ` ${styles.dashboardWorkspace}` : ''}`}>
    {mode !== 'overview' && <Typography.Title level={3}>{TITLES[mode]}</Typography.Title>}
    {options.error && <PlatformNotice type="error" title={options.error.message} action={<Button onClick={() => void options.refetch()}>重试</Button>} />}
    {mode === 'overview' ? <EnergyDashboard />
      : mode === 'settings' ? <EnergySettingsClient options={options.data} />
        : <EnergyReportsClient key={params.toString()} />}
  </main>
}
