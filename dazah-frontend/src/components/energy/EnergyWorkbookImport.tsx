'use client'

import { useQueryClient } from '@tanstack/react-query'
import { EnergyImportClient } from './EnergyImportClient'

export function EnergyWorkbookImport({ year }: { year: number }) {
  const client = useQueryClient()
  return <EnergyImportClient initialYear={year} onChanged={() => client.invalidateQueries({ queryKey: ['energy-ledger'] })} />
}
