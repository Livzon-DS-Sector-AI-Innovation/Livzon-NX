import { IPC_PHOTO_PAGE_KEY, IPC_PHOTO_PRODUCTS } from './production-overview-sections'

export const PRODUCTION_WORKBENCH_PATH = '/production/workbench'
export const FA_PHOTO_PATH = '/production/workbench/intermediate'
export const FA_FERMENTATION_PAGE_KEY = 'production:batches:workshop-103:ws103-phenylalanine'
export const INSIGHTS_PAGE_KEY = 'production:insights'
export const INSIGHT_QUESTION_LIMIT = 2000
export const FA_EXTRACTION_PAGE_KEY = 'production:batches:workshop-203'
export const FA_EXTRACTION_PATH = '/production/batches/workshop/203'
export const WORKSHOP_1012 = 'production:batches:workshop-101-2'
export const WORKSHOP_1021 = 'production:batches:workshop-102-1'
export const WORKSHOP_STATINS = 'production:batches:workshop-103:ws103-lovastatin'
const MC_EXTRACTION = 'production:batches:workshop-201-2'
const DR_EXTRACTION = 'production:batches:workshop-201-3'
const OVERVIEW = 'production:overview'

export type ProductionProductCode = (typeof IPC_PHOTO_PRODUCTS)[number]['key']

type ProductPermission = 'query' | 'operate'

type ProductGrant = {
  permissions?: ReadonlyArray<string>
  visible_sections?: ReadonlyArray<string> | null
  data_scope?: { scope_type: string }
}

export type WorkbenchUser = {
  role?: string
  page_permissions?: ReadonlyArray<ProductGrant & {
    page_key: string
    source?: string
    role_sources?: ReadonlyArray<ProductGrant>
  }>
}

export function productionPageGrant(
  user: WorkbenchUser | null | undefined, key: string, permission: ProductPermission = 'query',
) {
  return user?.page_permissions?.find((grant) =>
    grant.page_key === key && grant.permissions?.includes('access') && grant.permissions.includes(permission),
  )
}

export function getFaWorkbenchAccess(user: WorkbenchUser | null | undefined) {
  const admin = user?.role === 'admin'
  const fermentation = admin || Boolean(productionPageGrant(user, FA_FERMENTATION_PAGE_KEY))
  const extraction = admin || Boolean(productionPageGrant(user, FA_EXTRACTION_PAGE_KEY))
  return { fermentation, extraction, canEnter: fermentation || extraction }
}

export type InsightScope = {
  workshop: string
  product: ProductionProductCode
  stage: 'fermentation' | 'extraction' | 'premix'
  page?: string
}

const insightScopes: InsightScope[] = [
  { workshop: '101-2', product: 'MC', stage: 'fermentation', page: WORKSHOP_1012 },
  { workshop: '101-2', product: 'LN', stage: 'fermentation', page: WORKSHOP_1012 },
  { workshop: '102-1', product: 'DR', stage: 'fermentation', page: WORKSHOP_1021 },
  { workshop: '103', product: 'FA', stage: 'fermentation', page: FA_FERMENTATION_PAGE_KEY },
  { workshop: '103', product: 'LV', stage: 'fermentation', page: WORKSHOP_STATINS },
  { workshop: '103', product: 'MV', stage: 'fermentation', page: WORKSHOP_STATINS },
  { workshop: 'unassigned', product: 'TY', stage: 'fermentation' },
  { workshop: 'unassigned', product: 'FL', stage: 'premix' },
  { workshop: '201-2-mc', product: 'MC', stage: 'extraction', page: MC_EXTRACTION },
  { workshop: '201-3', product: 'DR', stage: 'extraction', page: DR_EXTRACTION },
  { workshop: '203', product: 'FA', stage: 'extraction', page: FA_EXTRACTION_PAGE_KEY },
  { workshop: 'pending-extract', product: 'LN', stage: 'extraction' },
  { workshop: 'pending-extract', product: 'MV', stage: 'extraction' },
  { workshop: 'pending-extract', product: 'LV', stage: 'extraction' },
  { workshop: 'pending-extract', product: 'TY', stage: 'extraction' },
]

export function insightKey(scope: InsightScope) {
  return scope.workshop + '/' + scope.product
}

export function insightPath(key: string) {
  const scope = insightScopes.find(item => insightKey(item) === key)
  if (!scope) throw new Error('无效的智能分析范围')
  return '/api/v1/production/insights/' + insightKey(scope)
}

export function insightLabel({ workshop, product, stage }: InsightScope) {
  if (stage === 'extraction' && (product === 'DR' || product === 'MC')) {
    return '201二车间（' + product + '） · 提炼'
  }
  const site = workshop === 'unassigned' || workshop === 'pending-extract' ? '车间待确认' : workshop + ' 车间'
  return site + ' · ' + { fermentation: '发酵', extraction: '提炼', premix: '预混生产' }[stage]
}

export function allowedInsights(user: WorkbenchUser | null | undefined) {
  if (user?.role === 'admin') return insightScopes
  const insights = productionPageGrant(user, INSIGHTS_PAGE_KEY)
  const overview = productionPageGrant(user, OVERVIEW)
  if (!insights || !overview) return []
  const sources = insights.source === 'role' ? insights.role_sources ?? [] : [insights]
  return insightScopes.filter(({ product, page, stage }) =>
    sources.some(item => item.permissions?.includes('query') &&
      (item.visible_sections == null || item.visible_sections.includes(product))) &&
    (overview.visible_sections == null || overview.visible_sections.includes(product)) &&
    (insights.visible_sections == null || insights.visible_sections.includes(product)) &&
    (!page || productionPageGrant(user, page)) &&
    getOverviewProductStages(user, product)[stage === 'fermentation' ? 'fermentation' : 'extraction'],
  )
}

export function canViewInsights(user: WorkbenchUser | null | undefined) {
  return allowedInsights(user).length > 0
}

export function canViewFaInsights(user: WorkbenchUser | null | undefined) {
  return allowedInsights(user).some(scope => insightKey(scope) === '103/FA')
}

export function getOverviewProductStages(
  user: WorkbenchUser | null | undefined, code: string, permission: ProductPermission = 'query',
) {
  if (user?.role === 'admin') return { fermentation: code !== 'FL', extraction: true }
  const grant = productionPageGrant(user, OVERVIEW, permission)
  const sources = grant?.source === 'role' ? grant.role_sources ?? [] : grant ? [grant] : []
  const matching = sources.filter((item) => item.permissions?.includes(permission)
    && (item.visible_sections == null || item.visible_sections.includes(code)))
  const hasStage = (stage: 'fermentation' | 'extraction') => matching.some(
    ({ data_scope }) => data_scope?.scope_type === 'all' || data_scope?.scope_type === `production_${stage}`,
  )
  const fa = code === 'FA' ? {
    fermentation: Boolean(productionPageGrant(user, FA_FERMENTATION_PAGE_KEY, permission)),
    extraction: Boolean(productionPageGrant(user, FA_EXTRACTION_PAGE_KEY, permission)),
  } : undefined
  return {
    fermentation: code !== 'FL' && hasStage('fermentation') && (fa?.fermentation ?? true),
    extraction: hasStage('extraction') && (fa?.extraction ?? true),
  }
}

export function isProductionProductCode(value: string | null | undefined): value is ProductionProductCode {
  return IPC_PHOTO_PRODUCTS.some(({ key }) => key === value)
}

export function needsFaCrossStageAccess(pathname: string) {
  const path = pathname.replace(/\/$/, '')
  return [
    `${FA_EXTRACTION_PATH}/traceability`,
    `${FA_EXTRACTION_PATH}/fermentation`,
    `${FA_EXTRACTION_PATH}/intermediate`,
  ].includes(path)
}

const TRACE_PERMISSIONS = {
  MC: { extractionKey: MC_EXTRACTION, fermentationKey: WORKSHOP_1012 },
  DR: { extractionKey: DR_EXTRACTION, fermentationKey: WORKSHOP_1021 },
  FA: { extractionKey: FA_EXTRACTION_PAGE_KEY, fermentationKey: FA_FERMENTATION_PAGE_KEY },
} as const

const WORKSHOP_ROOT = '/production/batches/workshop'
const FERMENTATION_PAGE_KEYS: Record<ProductionProductCode, readonly string[]> = {
  MC: [WORKSHOP_1012], LN: [WORKSHOP_1012],
  DR: [WORKSHOP_1021], FA: [FA_FERMENTATION_PAGE_KEY],
  LV: [WORKSHOP_STATINS, WORKSHOP_1012], MV: [WORKSHOP_STATINS, WORKSHOP_1012],
  TY: [], FL: [],
}

export function canViewWorkshopFermentation(
  user: WorkbenchUser | null | undefined, pageKey: string, code: ProductionProductCode,
  permission: ProductPermission = 'query',
) {
  if (!FERMENTATION_PAGE_KEYS[code].includes(pageKey)) return false
  return user?.role === 'admin' || (Boolean(productionPageGrant(user, pageKey, permission))
    && ((pageKey !== WORKSHOP_1012 && pageKey !== WORKSHOP_STATINS)
      || getOverviewProductStages(user, code, permission).fermentation))
}

export function canViewProductPhotos(
  user: WorkbenchUser | null | undefined, code: ProductionProductCode,
  permission: ProductPermission = 'query',
) {
  if (user?.role === 'admin') return true
  const photoGrant = productionPageGrant(user, IPC_PHOTO_PAGE_KEY, permission)
  return Boolean(photoGrant?.visible_sections?.includes(code)) && (
    code === 'FL'
    || getOverviewProductStages(user, code, permission).fermentation
    || FERMENTATION_PAGE_KEYS[code].some((key) => canViewWorkshopFermentation(user, key, code, permission))
  )
}

export function canViewProductTrace(user: WorkbenchUser | null | undefined, code: 'FA' | 'MC' | 'DR') {
  const { extractionKey, fermentationKey } = TRACE_PERMISSIONS[code]
  return user?.role === 'admin' || (Boolean(productionPageGrant(user, extractionKey))
    && canViewWorkshopFermentation(user, fermentationKey, code))
}

export function crossStageProductForPath(pathname: string) {
  if (needsFaCrossStageAccess(pathname)) return 'FA'
  const path = pathname.replace(/\/$/, '')
  if (path === `${WORKSHOP_ROOT}/201-2/traceability`) return 'MC'
  if (path === `${WORKSHOP_ROOT}/201-3/traceability`) return 'DR'
}
