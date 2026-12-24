import { expect, it } from 'vitest'
import { IPC_PHOTO_PAGE_KEY } from './production-overview-sections'
import {
  canViewProductPhotos, canViewProductTrace, FA_EXTRACTION_PAGE_KEY, FA_FERMENTATION_PAGE_KEY,
  getOverviewProductStages, allowedInsights, insightKey, INSIGHTS_PAGE_KEY, WORKSHOP_1012, WORKSHOP_1021,
} from './production-workbench'

const grant = (page_key: string, visible_sections?: string[]) => ({
  page_key, permissions: ['access', 'query'], visible_sections, data_scope: { scope_type: 'all' },
})

it('keeps merged overview grants paired with their own product and stage', () => {
  const reader = { page_permissions: [{
    ...grant('production:overview', ['MC', 'DR']),
    source: 'role',
    role_sources: [
      { ...grant('production:overview', ['MC']), data_scope: { scope_type: 'production_fermentation' } },
      { ...grant('production:overview', ['DR']), data_scope: { scope_type: 'production_extraction' } },
    ],
  }] }
  expect(getOverviewProductStages(reader, 'MC')).toEqual({ fermentation: true, extraction: false })
  expect(getOverviewProductStages(reader, 'DR')).toEqual({ fermentation: false, extraction: true })
})

it('isolates insights by the original role, page, product and stage', () => {
  const roles = [
    { ...grant('production:overview', ['MC']), data_scope: { scope_type: 'production_fermentation' } },
    { ...grant('production:overview', ['DR']), data_scope: { scope_type: 'production_extraction' } },
  ]
  const overview = { ...grant('production:overview', ['MC','DR']), source: 'role', role_sources: roles }
  const pages = [overview, grant(WORKSHOP_1012), grant(WORKSHOP_1021), grant('production:batches:workshop-201-2'), grant('production:batches:workshop-201-3')]
  expect(allowedInsights({page_permissions: pages})).toEqual([])
  expect(allowedInsights({page_permissions: [...pages, grant(INSIGHTS_PAGE_KEY)]}).map(insightKey)).toEqual(['101-2/MC','201-3/DR'])
  expect(allowedInsights({page_permissions: [...pages, grant(INSIGHTS_PAGE_KEY,['DR'])]}).map(insightKey)).toEqual(['201-3/DR'])
  const admin = allowedInsights({role:'admin'})
  expect(admin).toHaveLength(15)
  expect(new Set(admin.map(insightKey)).size).toBe(15)
  expect(admin.filter(scope=>scope.stage==='extraction')).toHaveLength(7)
})

it('does not borrow a query permission from another product or role', () => {
  const overview = { ...grant('production:overview', ['MV','LV']), data_scope: { scope_type:'production_extraction' } }
  const insights = { ...grant(INSIGHTS_PAGE_KEY, ['MV','LV']), source:'role',
    role_sources:[grant(INSIGHTS_PAGE_KEY, ['MV']), { ...grant(INSIGHTS_PAGE_KEY, ['LV']), permissions:['access'] }] }
  expect(allowedInsights({page_permissions:[overview, insights]}).map(insightKey)).toEqual(['pending-extract/MV'])
})

it('keeps the four unassigned extraction products separate from fermentation and other products', () => {
  for (const product of ['LV','MV','LN','TY']) {
    const overview = { ...grant('production:overview',[product]), data_scope:{scope_type:'production_extraction'} }
    expect(allowedInsights({page_permissions:[overview,grant(INSIGHTS_PAGE_KEY)]}).map(insightKey))
      .toEqual(['pending-extract/'+product])
  }
})

it('requires fermentation access for FA photos and both stages for traceability', () => {
  const fermentation = grant(FA_FERMENTATION_PAGE_KEY)
  const extraction = grant(FA_EXTRACTION_PAGE_KEY)
  const photos = grant(IPC_PHOTO_PAGE_KEY, ['FA'])
  expect(canViewProductPhotos({ page_permissions: [extraction, photos] }, 'FA')).toBe(false)
  expect(canViewProductPhotos({ page_permissions: [fermentation, photos] }, 'FA')).toBe(true)
  expect(canViewProductPhotos({ page_permissions: [fermentation, grant(IPC_PHOTO_PAGE_KEY, ['MC'])] }, 'FA')).toBe(false)
  expect(canViewProductTrace({ page_permissions: [extraction] }, 'FA')).toBe(false)
  expect(canViewProductTrace({ page_permissions: [extraction, fermentation] }, 'FA')).toBe(true)
})
