'use client'

import { useState } from 'react'
import { usePathname, useSearchParams } from 'next/navigation'
import { useQuery } from '@tanstack/react-query'
import { Button, Space } from 'antd'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { DAILY_USAGE_DATASET, ledgerRequest, reportQuery, workbookDatasetName, type WorkbookDataset } from '@/lib/api/energy-ledger'
import { EnergyPeriodSelect } from './EnergyPeriodSelect'
import { EnergyWorkbookClient } from './EnergyWorkbookClient'
import { EnergyReportNavigator } from './EnergyReportNavigator'
import { resolveMonth } from './energy-period'
import styles from './EnergyWorkspace.module.css'
import workbookStyles from './EnergyWorkbookGrid.module.css'

export function EnergyReportsClient() {
  const params = useSearchParams()
  const pathname = usePathname()
  const selectedMonth = resolveMonth(new URLSearchParams(params))
  const [year, setYear] = useState(selectedMonth.year)
  const [month, setMonth] = useState(selectedMonth.month)
  const selectedDataset = workbookDatasetName(params.get('dataset') || DAILY_USAGE_DATASET)
  const datasets = useQuery({
    queryKey: ['energy-ledger', 'datasets'],
    queryFn: () => ledgerRequest<WorkbookDataset[]>('/reporting/datasets'),
  })

  function applyFilters(year: number, month: number, dataset: string) {
    // Keep worksheet and period navigation on the client.
    window.history.replaceState(null, '', `${pathname}?${reportQuery({ year, month, dataset })}`)
  }

  return <>
    <div className={styles.filters}>
      <EnergyPeriodSelect year={year} month={month} onYear={setYear} onMonth={setMonth} />
      <Space>
        <Button type="primary" onClick={() => applyFilters(year, month, selectedDataset)}>查询</Button>
        <Button onClick={() => window.history.replaceState(null, '', pathname)}>重置</Button>
      </Space>
    </div>
    {datasets.error && <PlatformNotice type="error" title={datasets.error.message} action={<Button onClick={() => void datasets.refetch()}>重试</Button>} />}
    <div className={workbookStyles.reportLayout}>
      <EnergyReportNavigator
        datasets={datasets.data ?? []}
        selected={selectedDataset}
        year={selectedMonth.year}
        month={selectedMonth.month}
        loading={datasets.isLoading}
        onSelect={name => applyFilters(selectedMonth.year, selectedMonth.month, name)}
      />
      <section className={workbookStyles.reportContent} aria-label="报表查询结果">
        <EnergyWorkbookClient key={`${selectedMonth.year}:${selectedMonth.month}:${selectedDataset}`} year={selectedMonth.year} month={selectedMonth.month} dataset={selectedDataset} />
      </section>
    </div>
  </>
}
