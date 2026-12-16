'use client'

import { useState } from 'react'
import { Tabs } from 'antd'
import { ProcurementContractLedgerSettings } from './ProcurementContractLedgerSettings'
import { ProcurementContractTemplateSettings } from './ProcurementContractTemplateSettings'
import { ProcurementMaterialSourceSettingsClient } from './ProcurementMaterialSourceSettingsClient'
import { ProcurementPriceImportSettings } from './ProcurementPriceImportSettings'
import { ProcurementSupplierImportSettings } from './ProcurementSupplierImportSettings'
import type {
  ContractLedgerConfigResponse,
  MaterialSourceConfigResponse,
} from '@/types/purchasing'

type ProcurementSettingsTabsProps = {
  initialConfig: MaterialSourceConfigResponse | null
  initialLoadFailed: boolean
  initialLedgerConfig: ContractLedgerConfigResponse | null
  initialLedgerLoadFailed: boolean
}

export function ProcurementSettingsTabs({
  initialConfig,
  initialLoadFailed,
  initialLedgerConfig,
  initialLedgerLoadFailed,
}: ProcurementSettingsTabsProps) {
  const [activeKey, setActiveKey] = useState('source')

  return (
    <Tabs
      activeKey={activeKey}
      onChange={setActiveKey}
      items={[
        {
          key: 'source',
          label: '物料数据源',
          children: (
            <ProcurementMaterialSourceSettingsClient
              initialConfig={initialConfig}
              initialLoadFailed={initialLoadFailed}
            />
          ),
        },
        {
          key: 'import',
          label: '历史价格导入',
          children: <ProcurementPriceImportSettings />,
        },
        {
          key: 'ledger',
          label: '合同台账',
          children: (
            <ProcurementContractLedgerSettings
              initialConfig={initialLedgerConfig}
              initialLoadFailed={initialLedgerLoadFailed}
            />
          ),
        },
        {
          key: 'suppliers',
          label: '供应商资料',
          children: <ProcurementSupplierImportSettings />,
        },
        {
          key: 'templates',
          label: '合同模板',
          children: <ProcurementContractTemplateSettings />,
        },
      ]}
    />
  )
}
