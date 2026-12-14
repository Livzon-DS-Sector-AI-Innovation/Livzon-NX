import { describe, expect, it } from 'vitest'
import { mvProcessSeries } from './mv-process-series'
import { MV_FERMENTATION_TEMPLATE } from './mv-fermentation-template'

describe('MV process curves', () => {
  it('uses the original sampling positions and separates seed and fermentation readings', () => {
    const oxygen = MV_FERMENTATION_TEMPLATE.find(sheet => sheet.key === 'oxygen')!
    const [seed, fermentation] = mvProcessSeries(oxygen.groups, {
      A: '10001', B: 999, C: '0%', E: '24.5%', F: 11, G: 111,
      I: 4, J: '—', K: ' 12.5 ', L: 0, H: 222,
    })
    expect(seed.points.map(point => [point.label, point.value])).toEqual([
      ['消后', 0], ['40h', null], ['50h', 24.5], ['出罐', 11],
    ])
    expect(fermentation.points.slice(0, 4).map(point => [point.label, point.value])).toEqual([
      ['接后', 4], ['14h', null], ['38h', 12.5], ['63h', 0],
    ])
  })

  it('plots glycerol amounts and omits start/end cycles and the total', () => {
    const glycerol = MV_FERMENTATION_TEMPLATE.find(sheet => sheet.key === 'glycerol')!
    const [series] = mvProcessSeries(glycerol.groups, { B: 12, C: '1,200.5', D: 5, L: 999, M: 1999 })
    expect(series.points.slice(0, 2).map(point => [point.label, point.value])).toEqual([
      ['开始补甘油', 1200.5], ['76h', 5],
    ])
    expect(series.points).toHaveLength(9)
    expect(series.points.every(point => point.value !== 1999 && point.value !== 999)).toBe(true)
  })

  it('keeps an empty template empty and rejects malformed numbers', () => {
    const air = MV_FERMENTATION_TEMPLATE.find(sheet => sheet.key === 'air')!
    const [seed] = mvProcessSeries(air.groups, { C: '12,3', D: 'N/A', E: '', F: null })
    expect(seed.hasValues).toBe(false)
    expect(seed.points.every(point => point.value === null)).toBe(true)
  })
})
