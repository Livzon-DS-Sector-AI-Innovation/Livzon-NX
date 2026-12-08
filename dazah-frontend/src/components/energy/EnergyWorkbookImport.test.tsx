/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'

const invalidate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ invalidateQueries: invalidate }),
}))
vi.mock('./EnergyImportClient', () => ({
  EnergyImportClient: ({ initialYear, onChanged }: { initialYear: number; onChanged: () => unknown }) =>
    <button onClick={() => void onChanged()}>Excel 导入 {initialYear}</button>,
}))

import { EnergyWorkbookImport } from './EnergyWorkbookImport'

it('opens the importer without fetching field configuration and refreshes ledger data', async () => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(<EnergyWorkbookImport year={2026} />))
    expect(host.textContent).toContain('Excel 导入 2026')
    await act(async () => host.querySelector('button')?.click())
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['energy-ledger'] })
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})
