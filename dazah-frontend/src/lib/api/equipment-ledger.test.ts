import { describe, expect, it } from 'vitest'
import {
  equipmentLedgerPath,
  equipmentStatisticsPath,
  readEquipmentDepartments,
  readEquipmentLedger,
  readEquipmentStatistics,
} from './equipment-ledger'

describe('equipment ledger contract', () => {
  it('builds one paginated query with the selected workshop and filters', () => {
    const path = equipmentLedgerPath({ workshop: '201-1', department_id: 'dept', keyword: '泵 & 阀', page: 2, page_size: 50 })
    const url = new URL(path, 'http://localhost')

    expect(url.pathname).toBe('/api/v1/equipment/equipments')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      workshop: '201-1', department_id: 'dept', keyword: '泵 & 阀', page: '2', page_size: '50',
    })
    expect(equipmentStatisticsPath('201-1')).toBe('/api/v1/equipment/equipments/statistics?workshop=201-1')
  })

  it('preserves the server pagination metadata and accepts a successful empty page', async () => {
    await expect(readEquipmentLedger(Response.json({
      data: [], meta: { total: 51, page: 3, page_size: 20 },
    }))).resolves.toEqual({ items: [], total: 51, page: 3, page_size: 20 })
    await expect(readEquipmentDepartments(Response.json({ data: [] }))).resolves.toEqual([])
  })

  it('rejects missing payloads and retains the status of an access failure', async () => {
    await expect(readEquipmentLedger(Response.json({ data: null }))).rejects.toMatchObject({ status: 502 })
    await expect(readEquipmentStatistics(Response.json({ data: { total: 0 } }))).rejects.toMatchObject({ status: 502 })
    await expect(readEquipmentStatistics(Response.json({ data: null }, { status: 403 }))).rejects.toMatchObject({ status: 403 })
  })
})
