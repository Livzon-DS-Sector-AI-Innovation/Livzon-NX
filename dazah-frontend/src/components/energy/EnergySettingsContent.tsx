'use client'

import { EnergySettingsClient } from './EnergySettingsClient'
import { useEnergyLedgerOptions } from './EnergyWorkspace'

export function EnergySettingsContent() {
  const options = useEnergyLedgerOptions()

  return <EnergySettingsClient options={options.data} optionsError={options.error} reloadOptions={() => void options.refetch()} />
}
