'use client'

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

type ProcurementSettingsTabsProps = { importsOnly: true } | {
  importsOnly?: false
  initialConfig: MaterialSourceConfigResponse | null
  initialLoadFailed: boolean
  initialLedgerConfig: ContractLedgerConfigResponse | null
  initialLedgerLoadFailed: boolean
}

export function ProcurementSettingsTabs(props: ProcurementSettingsTabsProps) {
  const imports = [
    { key: 'suppliers', label: '供应商资料', children: <ProcurementSupplierImportSettings /> },
    { key: 'templates', label: '合同模板', children: <ProcurementContractTemplateSettings /> },
  ]
  if (props.importsOnly) return <Tabs items={imports} />
  const { initialConfig, initialLoadFailed, initialLedgerConfig, initialLedgerLoadFailed } = props

  return (
    <Tabs
      defaultActiveKey="source"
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
        ...imports,
      ]}
    />
  )
}
