const permitId = '31000000-0000-4000-8000-000000000001'
const pendingPermitId = '31000000-0000-4000-8000-000000000003'
const permitsPath = '/api/v1/safety/work-permits'
const certificatesPath = '/api/v1/safety/work-certificates'
const permitsKey = 'safety:ops-safety:work-permits'
const certificatesKey = 'safety:ops-safety:work-certificates'
const hazardIdentificationsPath = '/api/v1/safety/hazard-identifications'
const assetsKey = 'equipment:assets'

const workshops = [
  { code: '201-1', name: '201一车间', is_enabled: true },
  { code: '201-2-mc', name: '201二车间（MC）', is_enabled: true },
  { code: '203', name: '203车间', is_enabled: true },
]
const equipmentNames = { '201-1': '一车间测试真空泵', '201-2-mc': '二车间测试反应釜' }
const emptyEquipmentStats = { total: 0, by_status: {}, by_category: {}, by_location: {} }

const permitSteps = [
  { step_order: 1, step_name: '安全交底', approver_name: '测试审批人', sign_mode: 'user',
    status: 'approved', status_label: '已签署', comment: '同意',
    signed_at: '2026-12-03T01:02:13.099Z', signature_url: 'data:image/png;base64,AAAA' },
  { step_order: 2, step_name: '车间负责人', approver_name: '测试负责人', sign_mode: 'user',
    status: 'pending', status_label: '待审批', comment: null, signed_at: null, signature_url: null },
]
const permit = {
  id: permitId, permit_no: 'DH-E2E-001', permit_type: 'DH', permit_type_label: '动火',
  status: 'approved', status_label: '已通过', applicant_unit: '测试车间', work_unit: '检修班',
  content: '罐区动火核验', location: '测试罐区',
  planned_start: '2026-12-03T00:00:00Z', planned_end: '2026-12-03T08:00:00Z',
  created_at_miao: '2026-12-03T00:57:27.186Z', applicant_name: '测试申请人',
  current_step: 2, steps: permitSteps,
}
const pendingPermit = { ...permit, id: pendingPermitId, permit_no: 'DH-E2E-002', status: 'pending', status_label: '审批中' }
const permitDetail = {
  ...permit,
  guardian_name: '测试监护人',
  form_data: {
    'handover.date': '2026-12-03',
    'handover.remark': '注意防火',
    'handover.items': JSON.stringify([{ index: 0, result: 'done' }]),
    gasRows: JSON.stringify([{ sampleTime: '2026-12-03 09:00', representativeGas: '可燃气体', analysisResult: '0', analystName: '测试分析员' }]),
    'measure.processRisk.0.fill': '确认',
  },
  risk_selected: [4, 8],
  measures: { processRisk: [0] },
  gas_records: [{ sampleTime: '2026-12-03 10:00', result: '合格' }],
  measure_signs: [
    { id: 'ms-e2e-1', section_key: 'processRisk', item_index: 0, label: '作业负责人签字',
      measure_text: '作业负责人确认', signer_kind: 'external', signer_name: '测试签字人', cert_no: null,
      status: 'signed', signed_at: '2026-12-03T02:00:00Z', signature_url: 'data:image/png;base64,BBBB' },
  ],
  logs: [{ action: 'approve', operator_id: 'u-e2e', detail: '节点「安全交底」通过', created_at: '2026-12-03T01:02:13.110Z' }],
  detail_fetched_at: '2026-12-03T03:00:00Z',
}
const certificates = [
  { id: '31000000-0000-4000-8000-000000000004', person_name: '到期证件测试员', certificate_no: 'E2E-CERT-001', certificate_category: '焊接与热切割作业', status: 'expiring', days_to_expiry: 12, files: [] },
  { id: '31000000-0000-4000-8000-000000000005', person_name: '过期证件测试员', certificate_no: 'E2E-CERT-002', certificate_category: '焊接与热切割作业', status: 'expired', days_to_expiry: -5, files: [] },
]
const hazardRecord = {
  id: '31000000-0000-4000-8000-000000000006', hazard_id_no: 'HI-E2E-001',
  department: '危险源测试车间', position: '测试岗位',
  overall_status: 'completed', ai_node_progress: 'completed',
}
const equipmentRegistryReads = new Map()
const equipmentLedgerReads = new Map()

const grant = (moduleCode, pageKey, permissions, extra) => ({
  module_code: moduleCode, page_key: pageKey, permissions, source: 'user', data_scope: { scope_type: 'all' }, ...extra,
})

export async function handleCriticalBusiness(request, response, token, baseUser) {
  const equipment = token.startsWith('critical-equipment-')
  const safety = token.startsWith('critical-safety-')
  if (!equipment && !safety) return false

  const url = new URL(request.url, 'http://localhost')
  const path = url.pathname
  const reply = (data, status = 200, message = 'success', meta) => {
    response.statusCode = status
    response.end(JSON.stringify({ code: status, message, data, meta }))
    return true
  }
  const isHazardLedgerAdmin = token.startsWith('critical-safety-ledger-admin-')
  const read = ['access', 'query']
  if (path === '/api/v1/identity/me') {
    if (isHazardLedgerAdmin) return reply(baseUser)
    const moduleCode = equipment ? 'equipment' : 'safety'
    return reply({ ...baseUser, id: token, role: 'user', roles: [], module_codes: [moduleCode],
      page_permission_rollouts: { [moduleCode]: 'enforced' },
      page_permissions: equipment
        ? [grant(moduleCode, assetsKey, read, { visible_sections: ['201-1', '201-2-mc'] })]
        : [grant(moduleCode, permitsKey, read), grant(moduleCode, certificatesKey, read)],
    })
  }

  if (equipment) {
    const registryScenario = token.startsWith('critical-equipment-registry-')
    const counts = equipmentRegistryReads.get(token) ?? { registry: 0, ledgerWorkshops: [] }
    if (registryScenario) equipmentRegistryReads.set(token, counts)
    if (registryScenario && path === '/api/v1/equipment/__test/workshop-reads') return reply(counts)
    const ledgerScenario = token.startsWith('critical-equipment-ledger-')
    const ledgerReads = equipmentLedgerReads.get(token) ?? { ledger: [], statistics: [], completedFilters: [] }
    if (ledgerScenario) equipmentLedgerReads.set(token, ledgerReads)
    if (ledgerScenario && path === '/api/v1/equipment/__test/ledger-reads') return reply(ledgerReads)
    if (path === '/api/v1/equipment/workshops') {
      if (!registryScenario) return reply(workshops)
      counts.registry += 1
      if (token.startsWith('critical-equipment-registry-empty-')) return reply([])
      if (token.startsWith('critical-equipment-registry-retry-')) {
        if (counts.registry === 1) return reply(null, 503, '替身车间接口暂不可用')
        return reply([{ ...workshops[0], name: '恢复后的201一车间' }])
      }
      if (counts.registry > 1) return reply([{ ...workshops[1], name: '更新后的201二车间' }])
      return reply(workshops)
    }
    if (['categories', 'locations', 'departments'].some((resource) => path === `/api/v1/equipment/${resource}`)) return reply([])
    if (path === '/api/v1/equipment/equipments/statistics') {
      if (ledgerScenario) {
        ledgerReads.statistics.push(url.searchParams.get('workshop'))
        if (token.startsWith('critical-equipment-ledger-retry-')) {
          if (ledgerReads.statistics.length < 3) return reply(null, 503, '设备统计暂不可用')
          return reply({ ...emptyEquipmentStats, total: 7, by_status: { 在用: 7 } })
        }
      }
      return token.startsWith('critical-equipment-partial-')
        ? reply(null, 503, '设备统计暂不可用')
        : reply({ ...emptyEquipmentStats, total: 1, by_status: { 在用: 1 } })
    }
    if (path === '/api/v1/equipment/equipments') {
      const workshop = url.searchParams.get('workshop')
      if (registryScenario) counts.ledgerWorkshops.push(workshop)
      if (!Object.hasOwn(equipmentNames, workshop)) return reply(null, 403, '当前账号无权查询该车间')
      const keyword = url.searchParams.get('keyword')
      if (ledgerScenario) {
        ledgerReads.ledger.push({ workshop, keyword })
        if (keyword === '旧筛选') await new Promise((resolve) => setTimeout(resolve, 850))
        if (keyword) ledgerReads.completedFilters.push(keyword)
      }
      return reply([{ id: `equipment-${workshop}`, equipment_no: `E2E-${workshop}`,
        name: keyword && ledgerScenario ? `${keyword}设备` : equipmentNames[workshop],
        status: '在用', importance: 'B', category_ids: [], location_id: 'test-location',
      }], 200, 'success', { total: 1, page: 1, page_size: 20 })
    }
    return false
  }

  if (isHazardLedgerAdmin) {
    if (path === hazardIdentificationsPath) return reply([hazardRecord], 200, 'success', { total: 1, page: 1, page_size: 20 })
    if (path === `${hazardIdentificationsPath}/filter-options`) return reply({ departments: [], positions: [] })
    if (path === `${hazardIdentificationsPath}/ledger-stats`) return reply({ total: 1, level_1: 0, level_2: 0, level_3: 0, level_4: 0 })
    if (path === `${hazardIdentificationsPath}/${hazardRecord.id}`) return reply(hazardRecord)
    return false
  }

  if (path === `${permitsPath}/stats`) {
    return reply({ total: 2, by_status: { approved: 1, pending: 1 }, by_type: { DH: 2 } })
  }
  if (path === permitsPath) {
    const status = url.searchParams.get('status')
    const items = [permit, pendingPermit].filter((item) => !status || item.status === status)
    return reply({ items, total: items.length, page: 1, page_size: 20 })
  }
  if (request.method === 'POST' && path === `${permitsPath}/mirror-sync`) {
    return reply({ status: 'ok', synced: 2, removed: 0, error: null })
  }
  if (path === `${permitsPath}/${permitId}`) return reply(permitDetail)
  if (path === `${permitsPath}/${pendingPermitId}`) {
    return reply({ ...permitDetail, ...pendingPermit, form_data: {}, risk_selected: [], measures: {},
      gas_records: [], measure_signs: [], logs: [], guardian_name: null })
  }
  if (path === `${certificatesPath}/categories`) return reply({ categories: [] })
  if (path === `${certificatesPath}/expiry-summary`) return reply({ total: 2, valid: 0, expiring_in_30d: 1, expired: 1 })
  if (path === certificatesPath) {
    const status = url.searchParams.get('status')
    const items = certificates.filter((item) => !status || item.status === status)
    return reply({ items, total: items.length })
  }
  return false
}
