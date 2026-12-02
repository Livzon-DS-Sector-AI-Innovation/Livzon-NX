/* @vitest-environment happy-dom */

import { act, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ValidationAuditDetailResult, ValidationAuditFileListItem, ValidationAuditReport, ValidationAuditTask } from '@/types/validation-audit'
import ValidationAuditDetailClient from './ValidationAuditDetailClient'
import ValidationAuditNewClient from './ValidationAuditNewClient'

const mocks = vi.hoisted(() => ({
  create: vi.fn(), upload: vi.fn(), parse: vi.fn(), audit: vi.fn(), push: vi.fn(),
  detail: vi.fn(),
  exportReport: vi.fn(), download: vi.fn(),
}))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('@/actions/validation-audit', () => ({
  createValidationAuditTask: mocks.create,
  uploadValidationAuditFiles: mocks.upload,
  parseValidationAuditFiles: mocks.parse,
  runValidationAudit: mocks.audit,
  exportValidationAuditReport: mocks.exportReport,
}))
vi.mock('@/lib/download', () => ({ downloadBytes: mocks.download }))
vi.mock('@/lib/api/validation-audit', () => ({
  fetchValidationAuditDetail: mocks.detail,
}))

const task: ValidationAuditTask = {
  id: 'audit-1', task_name: '验证审核', product_name: '示例产品', method_name: '示例方法',
  source_company: '质量部', audit_mode: 'protocol', status: 'uploaded', conclusion: null,
  risk_level: null, serious_count: 0, general_count: 0, suggestion_count: 0,
  compliant_count: 0, non_compliant_count: 0,
  created_at: '2026-08-01', updated_at: '2026-08-01',
}
const pending: ValidationAuditFileListItem = {
  id: 'file-1', file_type: 'protocol', original_filename: '原始方案.pdf', file_size: 100,
  parse_status: 'pending', created_at: '2026-08-01', selected_for_audit: true,
}
const report: ValidationAuditReport = {
  id: 'report-1', task_id: task.id, report_title: '验证审核 - 审核报告 V1',
  report_markdown: '# 审核报告', source_files: null, issues_recorded: false, version: 1, created_at: '2026-08-01',
}
const denied = '没有执行此操作的权限，请联系管理员'
const internalError = 'TypeError: internal upload failure'
const succeeded = { filename: '方案.pdf', status: 'uploaded', file_id: 'file-2' }
const rejected = { filename: '补充.pdf', status: 'failed', status_code: 415 }

let host: HTMLDivElement
let root: Root

function detail(overrides: Partial<ValidationAuditDetailResult['data']> = {}): ValidationAuditDetailResult {
  return { code: 200, message: '获取成功', data: { task, files: [], issues: [], report: null, ...overrides } }
}

beforeEach(() => {
  vi.resetAllMocks()
  mocks.detail.mockResolvedValue(detail())
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

async function render(node: ReactNode, algorithm = theme.defaultAlgorithm) {
  await act(async () => root.render(
    <ConfigProvider theme={{ algorithm, token: { motion: false } }}><App>{node}</App></ConfigProvider>,
  ))
}

async function click(text: string) {
  const button = Array.from(host.querySelectorAll('button'))
    .find((el) => el.textContent?.replace(/\s/g, '') === text.replace(/\s/g, ''))
  expect(button).toBeDefined()
  await act(async () => button?.click())
}

async function selectFiles(...filenames: string[]) {
  const picker = host.querySelector<HTMLInputElement>('input[type="file"]')
  expect(picker).not.toBeNull()
  const files = filenames.map(name => new File(['audit fixture'], name, { type: 'application/pdf' }))
  Object.defineProperty(picker, 'files', { configurable: true, value: files })
  await act(async () => picker?.dispatchEvent(new Event('change', { bubbles: true })))
}

async function fillTaskFields() {
  await act(async () => {
    for (const field of ['task_name', 'product_name', 'method_name', 'source_company']) {
      const input = host.querySelector<HTMLInputElement>(`#${field}`)
      expect(input).not.toBeNull()
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '验证用内容')
      input?.dispatchEvent(new Event('input', { bubbles: true }))
    }
  })
}

it('keeps the new task form and selected file after task creation is denied', async () => {
  mocks.create.mockResolvedValue({ ok: false, message: denied })
  await render(<ValidationAuditNewClient />)
  await fillTaskFields()
  await selectFiles('方案.pdf')
  await click('创建并开始审核')

  expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ task_name: '验证用内容' }))
  expect(host.querySelector<HTMLInputElement>('#task_name')?.value).toBe('验证用内容')
  expect(host.textContent).toContain('方案.pdf')
  expect(document.body.textContent).toContain(denied)
  expect(mocks.upload).not.toHaveBeenCalled()
  expect(mocks.push).not.toHaveBeenCalled()
})

it.each([
  { title: 'complete success', result: [succeeded], notice: '任务创建成功' },
  { title: 'partial success', result: [succeeded, rejected], notice: '任务已创建。上传成功 1 个，失败 1 个' },
  { title: 'unconfirmed upload', result: null, notice: '任务已创建。暂未确认审核文件上传结果' },
])('opens the existing task after $title', async ({ result, notice }) => {
  mocks.create.mockResolvedValue({ ok: true, data: task })
  if (result) mocks.upload.mockResolvedValue({ ok: true, data: result })
  else mocks.upload.mockRejectedValue(new Error(internalError))
  await render(<ValidationAuditNewClient />)
  await fillTaskFields()
  await selectFiles('方案.pdf', '补充.pdf')
  await click('创建并开始审核')

  const [taskId, request] = mocks.upload.mock.calls[0] as [string, FormData]
  expect(taskId).toBe(task.id)
  expect(request.get('file_type')).toBe('protocol')
  expect(request.getAll('files')).toHaveLength(2)
  expect(mocks.push).toHaveBeenCalledWith(expect.stringContaining(`/registration/validation-audit/${task.id}`))
  expect(document.body.textContent).toContain(notice)
  expect(document.body.textContent).not.toContain(internalError)
})

it('keeps only failed files selected after a partial upload and allows retry', async () => {
  mocks.upload
    .mockResolvedValueOnce({ ok: true, data: [succeeded, rejected] })
    .mockRejectedValueOnce(new Error(internalError))
    .mockResolvedValueOnce({ ok: true, data: [{ ...succeeded, filename: rejected.filename }] })
  await render(<ValidationAuditDetailClient task={task} initialFiles={[]} initialIssues={[]} initialReport={null} />)
  await selectFiles('方案.pdf', '补充.pdf')
  await click('上传 (2)')
  expect(document.body.textContent).toContain('上传成功 1 个，失败 1 个')

  await click('上传 (1)')
  expect(document.body.textContent).toContain('暂未确认审核文件上传结果')
  expect(document.body.textContent).not.toContain(internalError)

  await click('上传 (1)')
  const [, retry] = mocks.upload.mock.lastCall as [string, FormData]
  expect(retry.getAll('files').map(file => (file as File).name)).toEqual(['补充.pdf'])
  expect(document.body.textContent).toContain('已上传 1 个文件')
})

it.each([
  ['开始解析', 'pending', 'parse', '文件解析完成'],
  ['开始审核', 'completed', 'audit', '审核完成'],
] as const)('preserves files after %s is denied and re-enables retry', async (label, status, action, success) => {
  const files = [{ ...pending, parse_status: status }]
  mocks.detail.mockResolvedValue(detail({ files }))
  mocks[action].mockResolvedValueOnce({ ok: false, message: denied }).mockResolvedValueOnce({ ok: true, data: {} })
  await render(<ValidationAuditDetailClient task={task} initialFiles={files} initialIssues={[]} initialReport={null} />)

  await click(label)
  expect(document.body.textContent).toContain(denied)
  expect(host.textContent).toContain(pending.original_filename)
  await click(label)
  expect(mocks[action]).toHaveBeenCalledTimes(2)
  expect(document.body.textContent).toContain(success)
})

it.each([
  { appearance: 'light', algorithm: theme.defaultAlgorithm },
  { appearance: 'dark', algorithm: theme.darkAlgorithm },
])('refreshes file statuses after a partial parse in $appearance mode', async ({ algorithm }) => {
  const ready = { ...pending, id: 'file-2', original_filename: '补充方案.pdf', parse_status: 'completed', selected_for_audit: false } as const
  const failedTask = { ...task, status: 'failed' } as const
  const failedFile = { ...pending, parse_status: 'failed' } as const
  mocks.detail.mockResolvedValueOnce(detail({ files: [pending, ready] }))
    .mockResolvedValueOnce(detail({ task: failedTask, files: [failedFile, ready] }))
    .mockResolvedValue(detail({ files: [{ ...pending, parse_status: 'completed' }, ready] }))
  mocks.parse.mockResolvedValueOnce({ ok: false, message: '无法读取审核文件' })
    .mockResolvedValueOnce({ ok: true, data: task })
  await render(<ValidationAuditDetailClient task={task} initialFiles={[pending, ready]} initialIssues={[]} initialReport={null} />, algorithm)

  await click('开始解析')
  expect(document.body.textContent).toContain('无法读取审核文件')
  expect(host.textContent).toContain('解析失败')
  expect(host.textContent).toContain('补充方案.pdf')
  await click('开始解析')
  expect(mocks.parse).toHaveBeenCalledTimes(2)
  expect(host.textContent).not.toContain('解析失败')
  expect(host.textContent).toContain('开始审核')
})

it('reads the saved failure status and lets the first audit retry', async () => {
  const files = [{ ...pending, parse_status: 'completed' } as const]
  mocks.detail.mockResolvedValueOnce(detail({ files }))
    .mockResolvedValueOnce(detail({ files, task: { ...task, status: 'failed' } }))
    .mockResolvedValue(detail({ files, task: { ...task, status: 'completed' } }))
  mocks.audit.mockResolvedValueOnce({ ok: false, message: '审核服务暂时不可用' })
    .mockResolvedValueOnce({ ok: true, data: {} })
  await render(<ValidationAuditDetailClient task={task} initialFiles={files} initialIssues={[]} initialReport={null} />)

  await click('开始审核')
  expect(host.textContent).toContain('失败')
  expect(document.body.textContent).toContain('审核服务暂时不可用')
  await click('开始审核')
  expect(mocks.audit).toHaveBeenCalledTimes(2)
  expect(host.textContent).toContain('已完成')
})

it.each([
  { appearance: 'light', algorithm: theme.defaultAlgorithm },
  { appearance: 'dark', algorithm: theme.darkAlgorithm },
])('waits for the selected replacement in $appearance mode', async ({ algorithm }) => {
  const previous = { ...pending, parse_status: 'completed', selected_for_audit: false }
  const replacement = { ...pending, id: 'file-2', original_filename: '新版方案.pdf' }
  const optional = { ...pending, id: 'file-3', file_type: 'attachment', parse_status: 'failed', selected_for_audit: false }
  const ready = { ...replacement, parse_status: 'completed' }
  mocks.detail.mockResolvedValueOnce(detail({ files: [previous, replacement, optional] }))
    .mockResolvedValue(detail({ files: [previous, ready, optional] }))
  mocks.parse.mockResolvedValue({ ok: true })
  await render(<ValidationAuditDetailClient task={task} initialFiles={[previous, replacement, optional]} initialIssues={[]} initialReport={null} />, algorithm)

  expect(host.textContent).toContain('下次审核使用')
  expect(host.textContent).not.toContain('开始审核')
  await click('开始解析')
  expect(host.textContent).toContain('开始审核')
  expect(host.textContent).toContain('解析失败')
})

it('requires a second selected file for a joint audit', async () => {
  const joint = { ...task, audit_mode: 'protocol_report' } as const
  const files = [{ ...pending, parse_status: 'completed' }]
  mocks.detail.mockResolvedValue(detail({ task: joint, files }))
  await render(<ValidationAuditDetailClient task={joint} initialFiles={files} initialIssues={[]} initialReport={null} />)

  expect(host.textContent).toContain('下次审核使用')
  expect(host.textContent).not.toContain('开始审核')
})

it('uploads a replacement to a completed task using its current single-file mode', async () => {
  const completed = { ...task, status: 'completed', audit_mode: 'report' } as const
  mocks.detail.mockResolvedValue(detail({ task: completed }))
  mocks.upload.mockResolvedValue({ ok: true, data: [succeeded] })
  await render(<ValidationAuditDetailClient task={{ ...task, status: 'completed' }} initialFiles={[]} initialIssues={[]} initialReport={null} />)

  await selectFiles('新版报告.pdf')
  await click('上传 (1)')
  const [taskId, request] = mocks.upload.mock.lastCall as [string, FormData]
  expect(taskId).toBe(completed.id)
  expect(request.get('file_type')).toBe('report')
})

it.each([
  { appearance: 'light', algorithm: theme.defaultAlgorithm },
  { appearance: 'dark', algorithm: theme.darkAlgorithm },
])('downloads through the export action after an initial denial in $appearance mode', async ({ algorithm }) => {
  const bytes = new TextEncoder().encode(report.report_markdown ?? '').buffer
  mocks.exportReport.mockResolvedValueOnce({ ok: false, message: denied })
    .mockResolvedValueOnce({ ok: true, data: { bytes, filename: '审核报告.md' } })
  mocks.detail.mockResolvedValue(detail({ report }))
  await render(<ValidationAuditDetailClient task={task} initialFiles={[]} initialIssues={[]} initialReport={report} />, algorithm)

  await click('导出报告')
  expect(document.body.textContent).toContain(denied)
  expect(mocks.download).not.toHaveBeenCalled()
  await click('导出报告')
  expect(mocks.exportReport).toHaveBeenNthCalledWith(2, task.id, report.id)
  expect(mocks.download).toHaveBeenCalledOnce()
  expect(mocks.download).toHaveBeenCalledWith(bytes, '审核报告.md')
})

it.each([
  { appearance: 'light', algorithm: theme.defaultAlgorithm },
  { appearance: 'dark', algorithm: theme.darkAlgorithm },
])('shows the report version’s own sources in $appearance mode', async ({ algorithm }) => {
  const replacement = { ...pending, id: 'file-2', original_filename: '新版方案.pdf' }
  const savedReport: ValidationAuditReport = { ...report, source_files: [
    { file_id: pending.id, file_type: 'protocol', original_filename: '本版审核方案.pdf', parsed_text_sha256: 'a'.repeat(64) },
  ] }
  mocks.detail.mockResolvedValue(detail({ files: [replacement], report: savedReport }))
  await render(<ValidationAuditDetailClient task={task} initialFiles={[replacement]} initialIssues={[]} initialReport={savedReport} />, algorithm)

  expect(host.textContent).toContain('新版方案.pdf')
  expect(host.textContent).toContain('审核所用文件')
  expect(host.textContent).toContain('验证方案 · 本版审核方案.pdf')
})

it('shows that a legacy report has no recorded sources', async () => {
  mocks.detail.mockResolvedValue(detail({ report }))
  await render(<ValidationAuditDetailClient task={task} initialFiles={[]} initialIssues={[]} initialReport={report} />)

  expect(host.textContent).toContain('该版本未记录审核所用文件')
  expect(host.textContent).toContain('审核报告')
})

it('keeps the latest requested result when a previous refresh finishes later', async () => {
  const files = [{ ...pending, parse_status: 'completed' }]
  const earlierIssue = {
    id: 'issue-1', task_id: task.id, issue_no: 'P001', dimension: '来源', check_item: '记录',
    description: '第一版问题', issue_type: 'general', created_at: task.created_at,
  }
  const oldDetail = detail({ files, issues: [earlierIssue], report })
  const newDetail = detail({
    files,
    task: { ...task, status: 'completed', conclusion: 'fail' },
    issues: [{ ...earlierIssue, id: 'issue-2', issue_no: 'P002', description: '第二版问题' }],
    report: { ...report, id: 'report-2', version: 2, report_title: '验证审核 - 审核报告 V2' },
  })
  const pendingRefresh = Promise.withResolvers<ValidationAuditDetailResult>()
  mocks.detail.mockReturnValueOnce(pendingRefresh.promise).mockResolvedValue(newDetail)
  mocks.audit.mockResolvedValue({ ok: true })
  await render(<ValidationAuditDetailClient task={task} initialFiles={files} initialIssues={[earlierIssue]} initialReport={report} />)

  await click('开始审核')
  expect(host.textContent).toContain('审核报告 V2')
  expect(host.textContent).toContain('第二版问题')
  await act(async () => pendingRefresh.resolve(oldDetail))
  expect(host.textContent).toContain('审核报告 V2')
  expect(host.textContent).not.toContain('第一版问题')
})
