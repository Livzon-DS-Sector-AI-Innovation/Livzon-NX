/* @vitest-environment happy-dom */
/* @vitest-environment-options {"settings":{"disableIframePageLoading":true,"handleDisabledFileLoadingAsSuccess":true}} */
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'

const mocks = vi.hoisted(() => ({ report: vi.fn(), investigation: vi.fn(), capa: vi.fn(), createPlan: vi.fn(), saveDetail: vi.fn(), product: vi.fn(), fetch: vi.fn(), pullCapaPlans: vi.fn(), pushCapaPlan: vi.fn() }))
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(), useParams: () => ({ id: 'capa' }), usePathname: () => '/quality/capas/plans', useRouter: () => ({ push: vi.fn() }) }))
vi.mock('next/link', () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }))
vi.mock('@/actions/quality', () => ({
  updateOosOotReportRecord: mocks.report, updateOosOotInvestigationPushRecord: mocks.investigation,
  pullOosOotReportRecords: vi.fn(), deleteOosOotReportRecord: vi.fn(),
  pullOosOotInvestigationPushRecords: vi.fn(), deleteOosOotInvestigationPushRecord: vi.fn(),
  updateProductDepartmentRecord: mocks.product, createProductDepartmentRecord: vi.fn(),
  pullProductDepartmentRecords: vi.fn(), deleteProductDepartmentRecord: vi.fn(),
}))
vi.mock('@/actions/quality-capa', () => ({ updateCapaPlanTrack: mocks.capa, createCapaPlanTrack: mocks.createPlan, updateCapa: mocks.saveDetail, deleteCapa: vi.fn(), deleteCapaPlanTrack: vi.fn(), syncCapaPlanTracksFromFeishu: mocks.pullCapaPlans, syncCapaPlanTrackToFeishu: mocks.pushCapaPlan }))
vi.mock('@/lib/api/client/quality', () => ({
  fetchQualityFeishuAppSettings: async () => ({}),
  fetchQualityPersonDirectory: async () => [
    { name: '原人员', open_id: 'ou_old', department: 'QC' },
    { name: '新人员', open_id: 'ou_new', department: 'QC' },
    { name: '主管', open_id: 'ou_head', department: 'QC' },
  ],
  fetchOosOotReportRecords: async () => ({ data: [{ record_id: 'rec_report', content: '报告内容', report_department: 'QC', reporter: '原人员', attachments: [{ name: '报告.doc', file_token: 'ft_doc' }, { name: '外部链接', url: 'https://example.test/report' }] }] }),
  fetchOosOotInvestigationPushRecords: async () => ({ data: [{ record_id: 'rec_push', oos_oot_code: 'OOS-1', push_round: '第1次', department: 'QC', submitter: '原人员', department_head_direct: '主管', investigation_report_url: 'https://example.test/investigation' }] }),
  fetchOosLedgerRecords: async () => ({ data: [{ investigation_code: 'OOS-1' }] }),
  fetchOotLedgerRecords: async () => ({ data: [] }),
  fetchCapaPlanTracks: async () => ({ items: [{ id: 'plan', capa_id: 'capa', capa_code: 'CA-1', plan_content: '计划内容', owner_name: '原人员', department: 'QC', department_head: '主管', owner_confirmed: false, department_head_confirmed: false, reminder_status: 'pending' }] }),
  fetchCapa: async () => ({
    id: 'capa', title: '措施', capa_code: 'CA-1', status: '进行中',
    department: 'QC', affected_product: '产品A', source_code: 'PC-1',
    evaluation_result: '进行中', created_at: '2026-07-03T00:00:00Z',
    qa_confirmer: '杨小芹', qa_confirm_date: '2026-07-03T00:00:00Z',
    linked_plan_contents: ['变更LN成品检验文件（涉及残留溶剂项下GC循环时间）'],
  }),
  fetchCapas: async () => ({ items: [{ id: 'capa', capa_code: 'CA-1', title: '措施' }] }),
  fetchProductDepartmentRecords: async () => ({ data: [{ record_id: 'rec_product', product_code: 'MV', fermentation_department: 'QC', fermentation_head: '原人员', extraction_department: 'QC', extraction_head: '主管' }] }),
}))
vi.mock('@/components/shared/FeishuAttachmentPreviewModal', () => ({ FeishuAttachmentPreviewModal: ({ previewSrc, downloadSrc }: { previewSrc: string; downloadSrc: string }) => <div role="document" data-preview={previewSrc} data-download={downloadSrc} /> }))
vi.mock('./CapaImportDrawer', () => ({ CapaImportDrawer: () => null }))

import { feishuColumnLayouts } from './feishuColumnLayout'
import OosOotReportRecordPage from './OosOotReportRecordPage'
import OosOotInvestigationPushPage from './OosOotInvestigationPushPage'
import { CapaDetail } from './CapaDetail'
import { CapaTable } from './CapaTable'
import { CapaPlanTrackPage } from './CapaPlanTrackPage'
import { OosOotLedgerPageBase, type OosOotLedgerRecord } from './OosOotLedgerPageBase'
import OosOotProductDepartmentPage from './OosOotProductDepartmentPage'

let root: Root
let container: HTMLDivElement
let client: QueryClient
beforeEach(() => {
  vi.clearAllMocks()
  mocks.report.mockResolvedValue({})
  mocks.investigation.mockResolvedValue({})
  mocks.capa.mockResolvedValue({})
  mocks.product.mockResolvedValue({})
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(async () => {
  await act(async () => root.unmount())
  useAuthStore.getState().clearUser()
  client.clear()
  container.remove()
  vi.restoreAllMocks()
})
async function renderPage(page: React.ReactNode) {
  await act(async () => root.render(<ConfigProvider locale={zhCN}><App><QueryClientProvider client={client}>{page}</QueryClientProvider></App></ConfigProvider>))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 50)) })
}
async function button(text: string) {
  const element = Array.from(document.querySelectorAll('button')).find(button => button.textContent?.replace(/\s/g, '') === text)
  expect(element).toBeTruthy()
  await act(async () => element!.click())
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
}
async function choose(field: string, text: string) {
  const input = document.querySelector(`#${field}`)!
  expect(input).toBeTruthy()
  await act(async () => input.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
  const option = Array.from(document.querySelectorAll('.ant-select-item-option')).find(el => el.textContent?.includes(text))
  expect(option).toBeTruthy()
  await act(async () => option!.dispatchEvent(new MouseEvent('click', { bubbles: true })))
}

async function setInput(field: string, value: string) {
  const element = document.querySelector(`#${field}`) as HTMLInputElement | HTMLTextAreaElement
  expect(element).toBeTruthy()
  const prototype = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  await act(async () => {
    Object.getOwnPropertyDescriptor(prototype, 'value')!.set!.call(element, value)
    element.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
}

it('CAPA plan pull requires the page action grant and reports partial results', async () => {
  await renderPage(<CapaPlanTrackPage />)
  expect(container.textContent).not.toContain('拉取飞书')
  expect(container.textContent).not.toContain('删除')
  await button('详情')
  expect(document.body.textContent).not.toContain('回写飞书')

  mocks.pullCapaPlans.mockResolvedValueOnce({
    ok: true,
    data: {
      synced: 2, failed: 1, conflicts: 3, skipped_deleted: 4,
      skipped_unchanged: 5, skipped_unversioned: 6,
    },
  })
  await act(async () => useAuthStore.getState().setUser({
    id: 'sync-operator',
    name: '同步操作员',
    page_permissions: [{
      page_key: 'quality:capas:capa-plans',
      module_code: 'quality',
      permissions: ['access', 'query', 'operate'],
      sensitive_actions: ['sync_config'],
      data_scope: { scope_type: 'all' },
      source: 'user',
    }],
  }))

  await button('拉取飞书')
  expect(mocks.pullCapaPlans).toHaveBeenCalledOnce()
  expect(document.querySelector('.ant-message-warning')?.textContent).toContain(
    '同步 2 条，失败 1 条，冲突 3 条，跳过本地已删除 4 条，跳过旧版或重复记录 5 条，跳过无法核对版本的记录 6 条',
  )
  expect(container.textContent).not.toContain('删除')

  mocks.pushCapaPlan.mockResolvedValueOnce({ ok: true })
  await button('回写飞书')
  expect(document.body.textContent).toContain('以本地计划回写飞书？')
  expect(mocks.pushCapaPlan).not.toHaveBeenCalled()
  await button('确定')
  expect(mocks.pushCapaPlan).toHaveBeenCalledExactlyOnceWith('plan')
})

it('OOS report changes reporter without sending attachment fields', async () => {
  await renderPage(<OosOotReportRecordPage />)
  const headers = Array.from(container.querySelectorAll('th')).map(el => el.textContent)
  expect(headers).toEqual([...feishuColumnLayouts.oosReport, '操作'])
  // 详情抽屉使用 antd v6 的 size 属性（由 width 迁移而来），应应用 600px 宽度
  await button('详情')
  expect(document.body.textContent ?? '').toContain('报告记录详情')
  const drawerWrapper = document.querySelector('.ant-drawer-content-wrapper') as HTMLElement | null
  expect(drawerWrapper).toBeTruthy()
  expect(drawerWrapper!.style.width).toBe('600px')
  const closeButton = document.querySelector('.ant-drawer-close') as HTMLElement | null
  expect(closeButton).toBeTruthy()
  await act(async () => closeButton!.click())
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
  await button('修改')
  await choose('reporter', '新人员')
  await button('确定')
  expect(mocks.report).toHaveBeenCalledWith('rec_report', expect.objectContaining({ reporter: 'ou_new' }))
  expect(mocks.report.mock.calls[0][1]).not.toHaveProperty('attachments')
})

it('CAPA ledger renders every Feishu column in order and keeps local-only columns out of the list', async () => {
  await renderPage(<CapaTable capas={[]} total={0} />)
  const headers = Array.from(container.querySelectorAll('th')).map(node => node.textContent).filter(Boolean)
  expect(headers).toEqual([...feishuColumnLayouts.capaLedger, '操作'])
  // QA 确认信息与关联计划只在详情展示，列表不再占用列宽
  for (const removed of ['QA质量员', 'QA质量员确认日期', 'CAPA状态', '关联CAPA计划']) {
    expect(headers).not.toContain(removed)
  }
})

it('CAPA ledger page no longer offers a pull-from-Feishu action', async () => {
  // 台账已本地化：页面文案与操作都不再出现飞书拉取入口
  await renderPage(<CapaTable capas={[]} total={0} />)
  for (const text of ['拉取飞书', '从飞书拉取']) {
    expect(document.body.textContent).not.toContain(text)
  }
})

it('OOS report keeps existing reporter if only text was edited', async () => {
  await renderPage(<OosOotReportRecordPage />)
  await button('修改')
  await button('确定')
  expect(mocks.report).toHaveBeenCalled()
  expect(mocks.report.mock.calls[0][1]).not.toHaveProperty('reporter')
})

it('OOS uploaded documents use protected preview and real links open directly', async () => {
  await renderPage(<OosOotReportRecordPage />)
  const open = vi.spyOn(window, 'open').mockReturnValue(null)
  await button('外部链接')
  expect(open).toHaveBeenCalledWith('https://example.test/report', '_blank', 'noopener,noreferrer')
  await button('报告.doc')
  const preview = document.querySelector('[role="document"]')!
  expect(preview.getAttribute('data-preview')).toBe('/api/v1/quality/oos-oot/report-records/rec_report/attachments/ft_doc/preview')
  expect(preview.getAttribute('data-download')).toBe('/api/v1/quality/oos-oot/report-records/rec_report/attachments/ft_doc/content')
})

it('OOS investigation saves selected submitter without clearing head or report URL', async () => {
  await renderPage(<OosOotInvestigationPushPage />)
  expect(Array.from(container.querySelectorAll('th')).map(el => el.textContent)).toEqual([...feishuColumnLayouts.oosInvestigation, '操作'])
  expect(container.querySelector('a[href="https://example.test/investigation"]')?.getAttribute('target')).toBe('_blank')
  await button('修改')
  await choose('submitter', '新人员')
  await button('确定')
  expect(mocks.investigation).toHaveBeenCalledWith('rec_push', expect.objectContaining({ submitter: 'ou_new' }))
  expect(mocks.investigation.mock.calls[0][1]).not.toHaveProperty('department_head_direct')
  expect(mocks.investigation.mock.calls[0][1]).not.toHaveProperty('investigation_report_url')
})

it('OOS investigation keeps validation errors in the form without attempting a save', async () => {
  await renderPage(<OosOotInvestigationPushPage />)
  await button('修改')
  const clear = document.querySelector('#oos_oot_code')!.closest('.ant-select')!.querySelector('.ant-select-clear')!
  expect(clear).toBeTruthy()
  await act(async () => clear.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })))
  await button('确定')
  expect(mocks.investigation).not.toHaveBeenCalled()
  expect(document.querySelector('.ant-form-item-explain-error')?.textContent).toBe('请选择OOS/OOT编号')
  expect(document.querySelector('.ant-modal-title')?.textContent).toBe('修改调查推送记录')
})

it('CAPA owner switch preserves department head and existing confirmation values', async () => {
  await renderPage(<CapaPlanTrackPage />)
  const headers = Array.from(container.querySelectorAll('th')).map(el => el.textContent)
  expect(headers).toEqual([...feishuColumnLayouts.capaPlan, '操作'])
  // 预计完成时间为空时与其他列一样显示占位符
  const firstRowCells = container.querySelectorAll('tbody tr.ant-table-row')[0].querySelectorAll('td')
  expect(firstRowCells[2].textContent).toBe('-')
  await button('编辑')
  expect(document.querySelector<HTMLInputElement>('input[aria-label="部门负责人"]')?.readOnly).toBe(true)
  expect(Array.from(document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')).every(input => input.disabled)).toBe(true)
  await choose('owner_name', '新人员')
  await button('确定')
  expect(mocks.capa).toHaveBeenCalledWith('plan', expect.objectContaining({ owner_name: '新人员', department: 'QC', capa_code: 'CA-1' }))
  expect(mocks.capa.mock.calls[0][1]).not.toHaveProperty('department_head')
  expect(mocks.capa.mock.calls[0][1]).not.toHaveProperty('owner_confirmed')
  expect(mocks.capa.mock.calls[0][1]).not.toHaveProperty('department_head_confirmed')
})

it('CAPA plan details keep the linked CAPA navigation', async () => {
  await renderPage(<CapaPlanTrackPage />)
  await button('详情')
  const drawer = document.querySelector('.ant-drawer')!
  expect(drawer.textContent).toContain('CAPA计划跟踪详情')
  expect(drawer.textContent).toContain('计划内容')
  expect(drawer.textContent).toContain('主管')
  expect(drawer.querySelector('a[href="/quality/capas/capa"]')?.textContent).toBe('CA-1')
})

it.each(['OOS', 'OOT'] as const)('%s ledger saves a selected registrant ID and retains edited information', async (label) => {
  const update = vi.fn().mockResolvedValue({})
  const record: OosOotLedgerRecord = {
    record_id: 'rec_ledger', serial_number: '1', date: '2026-09-22', material_name: '物料',
    batch_number: 'B-1', investigation_code: 'INV-1', problem_description: '问题', root_cause: '原因',
    corrective_actions: '措施', final_disposition: '处理', registrant: '原人员', remark: '备注',
  }
  await renderPage(<OosOotLedgerPageBase config={{
    label, queryKeyPrefix: 'ledger', exportUrl: '/export', fetchRecords: async () => ({ data: [record] }),
    pullRecords: vi.fn(), createRecord: vi.fn(), updateRecord: update, deleteRecord: vi.fn(),
  }} />)
  expect(Array.from(container.querySelectorAll('th')).map(el => el.textContent)).toEqual([...feishuColumnLayouts.oosLedger, '操作'])
  await button('修改')
  await choose('registrant', '新人员')
  await button('保存')
  expect(update).toHaveBeenCalledWith('rec_ledger', expect.objectContaining({ registrant: 'ou_new', problem_description: '问题', remark: '备注' }))
})

it('product departments change one person without rewriting the other existing person', async () => {
  await renderPage(<OosOotProductDepartmentPage />)
  expect(Array.from(container.querySelectorAll('th')).map(el => el.textContent)).toEqual([...feishuColumnLayouts.productDepartment, '操作'])
  await button('修改')
  await choose('fermentation_head', '新人员')
  await button('确定')
  expect(mocks.product).toHaveBeenCalledWith('rec_product', expect.objectContaining({ fermentation_head: 'ou_new', product_code: 'MV' }))
  expect(mocks.product.mock.calls[0][1]).not.toHaveProperty('extraction_head')
})

it.each([
  ['failed', '计划已保存，但飞书同步失败'],
  ['conflict', '本地计划已保存，请在详情中核对飞书同步冲突'],
])('CAPA save reports the Feishu %s status', async (status, message) => {
  mocks.capa.mockResolvedValue({ feishu_sync_status: status })
  await renderPage(<CapaPlanTrackPage />)
  await button('编辑')
  await button('确定')
  expect(document.body.textContent).toContain(message)
  expect(document.body.textContent).not.toContain('CAPA计划跟踪已更新')
})


it('CAPA detail saves locally without any Feishu sync messaging', async () => {
  mocks.saveDetail.mockResolvedValue({ success: true })
  await renderPage(<CapaDetail />)
  await button('编辑')
  await button('保存')
  expect(mocks.saveDetail).toHaveBeenCalled()
  expect(document.body.textContent).toContain('保存成功')
  expect(document.body.textContent).not.toContain('飞书同步失败')
})

it('CAPA plan creation sends handwritten code and department but never writes automation confirmations', async () => {
  mocks.createPlan.mockResolvedValue({ feishu_sync_status: 'failed' })
  await renderPage(<CapaPlanTrackPage />)
  await button('新增计划跟踪')
  // 表单字段与表格列一一对应且无必填校验标记
  for (const label of ['CAPA编号', '计划内容', '预计完成时间', '责任人', '部门', '部门负责人', '进度', '提醒状态']) {
    expect(document.querySelector('.ant-modal')?.textContent).toContain(label)
  }
  expect(document.querySelector('.ant-modal .ant-form-item-required')).toBeNull()
  await setInput('capa_code', 'CAPA-HAND-001')
  const input = document.querySelector<HTMLTextAreaElement>('#plan_content')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, '新计划')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await choose('department', 'QC')
  await button('确定')
  expect(mocks.createPlan).toHaveBeenCalledWith(expect.objectContaining({ capa_code: 'CAPA-HAND-001', department: 'QC', plan_content: '新计划' }))
  expect(mocks.createPlan.mock.calls[0][0]).not.toHaveProperty('capa_id')
  expect(mocks.createPlan.mock.calls[0][0]).not.toHaveProperty('department_head')
  expect(mocks.createPlan.mock.calls[0][0]).not.toHaveProperty('owner_confirmed')
  expect(mocks.createPlan.mock.calls[0][0]).not.toHaveProperty('department_head_confirmed')
  // 提示在异步保存完成后渲染，轮询等待，避免整文件运行时的时序抖动
  await vi.waitFor(() => {
    expect(document.body.textContent).toContain('计划已创建，但飞书同步失败')
  })
})

it('CAPA plan creation submits an empty form without required-field blocking', async () => {
  mocks.createPlan.mockResolvedValue({})
  await renderPage(<CapaPlanTrackPage />)
  await button('新增计划跟踪')
  await button('确定')
  expect(mocks.createPlan).toHaveBeenCalledWith(expect.objectContaining({
    capa_code: null,
    plan_content: '',
    due_date: null,
    owner_name: null,
    department: null,
    reminder_status: 'pending',
  }))
  expect(document.querySelector('.ant-form-item-explain-error')).toBeNull()
})

it('CAPA detail shows ledger columns, stays editable and hides platform workflow sections', async () => {
  await renderPage(<CapaDetail />)
  // 台账列齐全
  for (const label of [
    'CAPA编号', '启动日期', '事件部门', '涉及产品', '来源编号', 'CAPA简述',
    'CAPA效果评估', '关闭日期', 'QA质量员', 'QA质量员确认日期', '关联CAPA计划',
  ]) {
    expect(container.textContent).toContain(label)
  }
  expect(container.textContent).toContain('QC')
  expect(container.textContent).toContain('产品A')
  expect(container.textContent).toContain('杨小芹')
  expect(container.textContent).toContain('2026-07-03')
  // 台账不承载平台流程：流程卡片不出现
  for (const removed of ['效果评价', '评价目标', 'CAPA项目', '部门主管确认', '执行记录', 'QA审核意见', '质量主管审批意见']) {
    expect(container.textContent).not.toContain(removed)
  }
  // 列表里不显示的计划内容在详情中换行展示
  const planText = '变更LN成品检验文件（涉及残留溶剂项下GC循环时间）'
  const matches = Array.from(container.querySelectorAll('div')).filter(
    node => node.textContent === planText,
  )
  const plan = matches[matches.length - 1]
  expect(plan).toBeDefined()
  expect(plan!.style.whiteSpace).toBe('pre-wrap')
  expect(plan!.style.wordBreak).toBe('break-word')
})

it('CAPA detail edits every ledger column and saves them together', async () => {
  mocks.saveDetail.mockResolvedValue({ success: true })
  await renderPage(<CapaDetail />)
  await button('编辑')
  for (const field of ['capa_code', 'expected_completion_date', 'department', 'affected_product', 'source_code', 'title', 'closure_date', 'qa_confirmer', 'qa_confirm_date']) {
    expect(container.querySelector(`#${field}`)).not.toBeNull()
  }
  setInput('department', 'QA')
  setInput('qa_confirmer', '李四')
  setInput('closure_date', '2026-07-20')
  await button('保存')
  expect(mocks.saveDetail).toHaveBeenCalledWith('capa', expect.objectContaining({
    capa_code: 'CA-1',
    department: 'QA',
    qa_confirmer: '李四',
    evaluation_result: '进行中',
  }))
  const payload = mocks.saveDetail.mock.calls[0][1]
  expect(payload.closure_date).toBe(new Date('2026-07-20').toISOString())
  // 保存后的详情刷新是异步的，等它落地再结束本用例
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 50)) })
})
