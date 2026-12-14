'use client'

import { Tabs } from 'antd'
import { EnvironmentSettingsForm } from './EnvironmentSettingsForm'
import { HazardLedgerSettings } from './HazardLedgerSettings'
import { InspectionLedgerSettings } from './InspectionLedgerSettings'

export function EnvironmentSettingsTabs() {
  return (
    <section>
      <h1 className="mb-4 text-[22px] font-semibold text-[var(--color-ink)]">环保设置</h1>
      <Tabs
        items={[
          { key: 'monitoring', label: '自动监控', children: <EnvironmentSettingsForm /> },
          { key: 'hazards', label: '环保隐患', children: <HazardLedgerSettings /> },
          { key: 'inspections', label: '设施巡查', children: <InspectionLedgerSettings /> },
        ]}
      />
    </section>
  )
}
