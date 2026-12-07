import type { ImportPreview } from '@/lib/api/energy-ledger'

export interface ImportColumn {
  key: string
  sheet: string
  column: string
  label: string
  count: number
  sample: string
}

function record(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value))
}

export function previewColumns(preview?: ImportPreview): ImportColumn[] {
  const sheets = preview?.payload.sheets
  if (!Array.isArray(sheets)) return []
  const columns: ImportColumn[] = []
  for (const sheet of sheets) {
    if (!record(sheet) || typeof sheet.name !== 'string' || !Array.isArray(sheet.headers) || !Array.isArray(sheet.cells)) continue
    const fields = new Map<number, ImportColumn>()
    for (const cell of sheet.cells) {
      if (!record(cell) || typeof cell.column !== 'number' || typeof cell.value !== 'string' || typeof cell.cell !== 'string') continue
      const existing = fields.get(cell.column)
      if (existing) { existing.count += 1; continue }
      const column = cell.cell.replace(/\d+$/, '')
      const title = sheet.headers[cell.column - 1]
      fields.set(cell.column, {
        key: `${sheet.name}:${cell.column}`, sheet: sheet.name, column,
        label: typeof title === 'string' && title ? title : `${column}列`, count: 1, sample: cell.value,
      })
    }
    columns.push(...[...fields.entries()].sort(([left], [right]) => left - right).map(([, item]) => item))
  }
  return columns
}
