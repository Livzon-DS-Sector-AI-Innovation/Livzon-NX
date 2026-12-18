'use client'

import { useState } from 'react'
import { Button } from 'antd'
import { getMvWorkbookSnapshot, getLvWorkbookSnapshot, syncMvWorkbook, syncLvWorkbook } from '@/actions/production'
import type { Source } from '@/lib/feishu-sync-dashboard'
import type { Fa450Snapshot } from '@/lib/fa450-source'
import { InspectionFeishuConfigDrawer } from '@/components/equipment/inspection/InspectionFeishuConfigDrawer'
import { RepairLedgerConfigDrawer } from '@/components/equipment/repair/RepairLedgerConfigDrawer'
import Fa450SourceControls from '@/components/production/Fa450SourceControls'
import IpcPhotoFeishuSettings from '@/components/production/IpcPhotoFeishuSettings'
import SyncSettingsButton from '@/components/production/SyncSettingsButton'
import type { ProductionPageKey } from '@/components/production/useProductionPermissions'

const books = {
  MV: { read: getMvWorkbookSnapshot, sync: syncMvWorkbook },
  LV: { read: getLvWorkbookSnapshot, sync: syncLvWorkbook },
}

export default function SourceSettings({ row, refresh }: { row: Source; refresh: () => void }) {
  const [open, setOpen] = useState(false)
  const [snapshot, setSnapshot] = useState<Fa450Snapshot | null>(null)
  const buttonText = row.state === 'missing' ? '去配置' : '设置'
  if (row.page.startsWith('equipment:')) {
    const Drawer = row.page === 'equipment:inspection' ? InspectionFeishuConfigDrawer : RepairLedgerConfigDrawer
    return <>
      <Button type="link" size="small" onClick={() => setOpen(true)}>{buttonText}</Button>
      {open && <Drawer open workshopCode={row.code} workshopLabel={row.name}
        onSaved={refresh} onClose={() => { setOpen(false); refresh() }} />}
    </>
  }
  if (row.code === 'ipc') return <IpcPhotoFeishuSettings buttonText={buttonText} changed={refresh} />
  if (row.page.endsWith('ws103-phenylalanine') || (row.page === 'production:overview' && row.code !== 'FL')) {
    const operations = row.code === 'MV' || row.code === 'LV' ? books[row.code] : undefined
    return <Fa450SourceControls buttonText={buttonText} canSync managed operations={operations}
      label={row.code === 'FA' ? '450' : row.code} snapshot={snapshot}
      onChange={value => { setSnapshot(value); refresh() }} />
  }
  const target = row.page === 'production:plan:scheduling' ? 'schedule_excel'
    : row.page.endsWith('workshop-101-1') ? 'seed_culture'
      : row.page.endsWith('workshop-201-3') ? 'dr_ledger'
        : row.code === 'FL' ? 'fl_batch' : row.code === 'sales' ? 'sales_plan' : 'production_plan'
  return <SyncSettingsButton buttonText={buttonText} productName={row.name} syncTarget={target}
    tableIdOptional={target === 'fl_batch' || target === 'sales_plan'}
    pageKey={row.page as ProductionPageKey} onConfigSaved={refresh} onSync={refresh} />
}
