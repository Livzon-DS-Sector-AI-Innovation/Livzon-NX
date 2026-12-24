/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({
  uploadScheduleExcel: vi.fn(),
  syncScheduleFromFeishu: vi.fn(),
  getScheduleExcelArchives: vi.fn(),
  getScheduleFeishuConnectionStatus: vi.fn().mockResolvedValue({ kind: 'unconfigured' }),
  getScheduleExcelArchive: vi.fn(),
  deleteScheduleExcelArchive: vi.fn(),
  getScheduleValidation: vi.fn(),
  getScheduleConstraints: vi.fn(),
  saveScheduleConstraints: vi.fn(),
}))

vi.mock('@/actions/production', () => actions)

const readSources = vi.hoisted(() => vi.fn().mockResolvedValue([]))
const announceSyncChange = vi.hoisted(() => vi.fn())
const useSyncChanges = vi.hoisted(() => vi.fn())
vi.mock('@/lib/feishu-sync-dashboard', () => ({ readSources }))
vi.mock('@/components/shared/SourceSchedule', () => ({ announceSyncChange, useSyncChanges }))

const batchCheck = vi.hoisted(() => vi.fn())
vi.mock('@/actions/schedule-batch-number-check', () => ({ checkScheduleBatchNumbers: batchCheck }))

// Mock antd Upload so tests can drive beforeUpload deterministically.
const fakeUpload = vi.hoisted(() => ({
  trigger: null as null | ((file: unknown) => unknown),
}))

vi.mock('antd', async () => {
  const React = await import('react')
  const actual = await vi.importActual<typeof import('antd')>('antd')
  const Upload = (props: Record<string, unknown>) =>
    React.createElement(
      'div',
      { className: 'ant-upload' },
      props.children as React.ReactNode,
    )
  Upload.displayName = 'Upload'
  const UploadDragger = (props: Record<string, unknown>) => {
    fakeUpload.trigger = (file: unknown) =>
      (props.beforeUpload as (f: unknown) => unknown)?.(file)
    return React.createElement(
      'button',
      { type: 'button', className: 'ant-upload ant-upload-drag' },
      props.children as React.ReactNode,
    )
  }
  UploadDragger.displayName = 'Upload.Dragger'
  Upload.Dragger = UploadDragger
  return { ...actual, Upload }
})

import { setProductionAdminForTest } from '@/test/production-auth'
import { useAuthStore } from '@/stores/auth'
import { useProductContextStore } from '@/stores/product-context'
import SchedulingPage from './page'

afterEach(() => vi.restoreAllMocks())

async function expectDistinctReportRowsAcrossPages(dialog: Element) {
  const keys = () => Array.from(dialog.querySelectorAll('tbody tr[data-row-key]'), (row) => row.getAttribute('data-row-key'))
  const firstPage = keys()
  expect(firstPage).toHaveLength(10)
  expect(new Set(firstPage).size).toBe(10)
  await act(async () => {
    dialog.querySelector<HTMLElement>('.ant-pagination-next')?.click()
    await new Promise((resolve) => setTimeout(resolve, 30))
  })
  const secondPage = keys()
  expect(secondPage).toHaveLength(2)
  expect(new Set([...firstPage, ...secondPage]).size).toBe(12)
  await act(async () => {
    dialog.querySelector<HTMLElement>('.ant-pagination-prev')?.click()
    await new Promise((resolve) => setTimeout(resolve, 30))
  })
  expect(keys()).toEqual(firstPage)
}

const ARCHIVE_SUMMARY = [
  {
    id: 'a-1',
    file_name: '2026-09排产.xlsx',
    sheet_name: '排产快照',
    row_count: 301,
    col_count: 5,
    created_by_name: '张工',
    created_at: '2026-09-08T02:00:00+08:00',
  },
]

const UPLOAD_RESULT = {
  code: 200,
  message: 'success',
  data: {
    id: 'a-2',
    file_name: '9月排产.xlsx',
    sheet_name: '9月排产',
    rows: [['排产计划 2026年7月1日 至 7月15日', '备注'], ['5', 'x']],
    merges: [{ s: { r: 0, c: 0 }, e: { r: 0, c: 1 } }],
    col_widths: [120, 80],
    row_count: 2,
    col_count: 2,
    created_at: '2026-09-08T02:00:00+08:00',
  },
}

describe('SchedulingPage archive flow', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    setProductionAdminForTest()
    useProductContextStore.getState().setProductCode('MC')
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      message: 'success',
      data: ARCHIVE_SUMMARY,
    })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    vi.clearAllMocks()
  })

  async function render() {
    act(() => {
      root.render(<App><SchedulingPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
  }

  it('checks a draft against the latest archive without using the archive upload action', async () => {
    useProductContextStore.getState().setProductCode('FA')
    batchCheck.mockResolvedValueOnce({ ok: true, data: {
      checked_batch_count: 1,
      checked_reductions: true,
      sources: [
        { kind: 'archive', file_name: '飞书计划.xlsx', sheet_name: '当期', batch_count: 1, archived_at: '2026-12-01T05:00:00Z', archived_by: '排产员' },
        { kind: 'draft', file_name: '草稿.xlsx', sheet_name: '试排', batch_count: 1 },
      ],
      findings: [{
        batch_no: 'FA26099', conflicting_placements: true, reduction_date: '2026-12-02',
        occurrences: [
          { source_index: 0, planned_date: '2026-12-15', tank_no: '302A' },
          { source_index: 1, planned_date: '2026-12-16', tank_no: '303A' },
        ],
      }],
    } })
    await render()
    await act(async () => {
      Array.from(container.querySelectorAll('button')).find((button) => button.textContent === '批号查重')?.click()
    })
    const input = document.querySelector<HTMLInputElement>('input[aria-label="排产草稿 Excel"]')
    expect(input).not.toBeNull()
    Object.defineProperty(input, 'files', { value: [new File(['draft'], '草稿.xlsx')] })
    await act(async () => input?.dispatchEvent(new Event('change', { bubbles: true })))
    await act(async () => {
      const dialog = document.querySelector('[role="dialog"]')
      Array.from(dialog?.querySelectorAll('button') ?? []).find((button) => button.textContent === '开始查重')?.click()
    })
    const payload = batchCheck.mock.calls.at(-1)?.[0] as FormData
    expect((payload.get('draft_files') as File).name).toBe('草稿.xlsx')
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('FA26099')
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('有减批记录')
    expect(actions.uploadScheduleExcel).not.toHaveBeenCalled()
  })

  it('loads and renders the archive history list', async () => {
    await render()
    expect(actions.getScheduleExcelArchives).toHaveBeenCalled()
    const text = container.textContent || ''
    expect(text).toContain('排产计划')
    expect(text).toContain('历史存档')
    expect(text).toContain('2026-09排产.xlsx')
    expect(text).toContain('301 行 × 5 列')
    expect(text).toContain('张工')
    expect(text).toContain('不设行数上限')
  })

  it('keeps all four FA archive actions on one line with the longer Feishu download label', async () => {
    useProductContextStore.getState().setProductCode('FA')
    actions.getScheduleConstraints.mockResolvedValue({ code: 200, data: {} })
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      data: [{ ...ARCHIVE_SUMMARY[0], file_name: '飞书排产导出_20261210.xlsx', created_by_name: null }],
    })
    await render()
    const cell = container.querySelector('a[href$="/file"]')?.closest('td')
    expect(cell?.querySelectorAll('button, a')).toHaveLength(4)
    expect(cell?.textContent).toContain('下载飞书 Excel')
    expect(cell?.querySelector('[aria-label="删除排产存档"]')).not.toBeNull()
    // 按钮和间距实测 311px，另需两侧各 8px 的单元格内边距。
    const column = cell?.closest('table')?.querySelector<HTMLTableColElement>('colgroup col:last-child')
    expect(parseFloat(column?.style.width ?? '')).toBeGreaterThanOrEqual(327)
    expect((cell?.firstElementChild as HTMLElement).style.flexWrap).not.toBe('wrap')
  })

  it('identifies Feishu workbook exports, snapshots, and uploaded originals on the download links', async () => {
    useProductContextStore.getState().setProductCode('DR')
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      data: [
        ...ARCHIVE_SUMMARY,
        { ...ARCHIVE_SUMMARY[0], id: 'exported', file_name: '飞书排产导出_20261210.xlsx', created_by_name: null },
        { ...ARCHIVE_SUMMARY[0], id: 'snapshot', file_name: '飞书排产快照_20261210.xlsx', created_by_name: null },
        { ...ARCHIVE_SUMMARY[0], id: 'legacy', file_name: '飞书排产同步_20261209.xlsx', created_by_name: null },
        { ...ARCHIVE_SUMMARY[0], id: 'reuploaded', file_name: '飞书排产导出_20261210.xlsx' },
      ],
    })
    await render()
    const links = [...container.querySelectorAll('a[href$="/file"]')]
    expect(container.textContent).toContain('存档来源')
    expect(links.map(link => link.closest('tr')?.textContent?.includes('手动上传'))).toEqual(
      [true, false, false, false, true],
    )
    expect(links.map(link => [link.getAttribute('href')?.split('/').at(-2), link.textContent?.trim()])).toEqual([
      ['a-1', '下载原件'],
      ['exported', '下载飞书 Excel'],
      ['snapshot', '下载快照'],
      ['legacy', '下载快照'],
      ['reuploaded', '下载原件'],
    ])
  })

  function setVisibleProducts(
    sections: string[] | null,
    permissions: ('access' | 'query')[] = ['access', 'query'],
  ) {
    useAuthStore.getState().setUser({ id: 'scheduling-user', name: '排产用户', role: 'user',
      page_permissions: [{ page_key: 'production:plan:scheduling', module_code: 'production',
        source: 'user', permissions, sensitive_actions: [],
        visible_sections: sections, data_scope: { scope_type: 'all' } }] })
  }

  it('shows sync and setup progress to any user who can view the product', async () => {
    setVisibleProducts(['LN'])
    await render()
    expect(actions.getScheduleFeishuConnectionStatus).toHaveBeenCalledWith('盐酸林可霉素', 'LN')
    expect(container.textContent).toContain('待关联飞书排产表')
    expect(container.textContent).toContain('可在「飞书同步」中自行关联')
    expect(container.textContent).toContain('批次变动留痕待车间提供模板后适配')
    expect(container.querySelector('[data-testid="feishu-sync-entry"]')).not.toBeNull()
    expect(syncEntry.props).toMatchObject({ productName: '盐酸林可霉素', syncTarget: 'schedule_excel' })
  })

  it.each([
    ['飞书排产导出_20261210.xlsx', null, '已同步，整本 Excel 已存档'],
    ['飞书排产快照_20261210.xlsx', null, '已同步排产，整本导出未成功'],
    ['飞书排产导出_20261210.xlsx', '张工', '已关联，等待同步结果'],
  ])('shows connection progress for %s', async (fileName, creator, status) => {
    actions.getScheduleFeishuConnectionStatus.mockResolvedValueOnce({
      kind: 'configured', updatedAt: '2026-12-10T09:00:00+08:00',
    })
    actions.getScheduleExcelArchives.mockResolvedValueOnce({
      code: 200,
      data: [{
        ...ARCHIVE_SUMMARY[0], created_at: '2026-12-10T10:00:00+08:00',
        file_name: fileName, created_by_name: creator,
      }],
    })
    await render()
    expect(container.textContent).toContain(status)
  })

  it('分别显示最近一次检查与上次实际存档，不把无变化当成同步失败', async () => {
    setVisibleProducts(['FA'])
    actions.getScheduleFeishuConnectionStatus.mockResolvedValueOnce({
      kind: 'configured', updatedAt: '2026-12-10T09:00:00+08:00',
    })
    actions.getScheduleExcelArchives.mockResolvedValueOnce({ code: 200, data: [{
      ...ARCHIVE_SUMMARY[0], created_at: '2026-12-11T10:00:00+08:00', created_by_name: null,
      file_name: '飞书排产导出_20261211.xlsx', source: 'feishu',
    }] })
    readSources.mockResolvedValueOnce([{
      code: 'FA', state: 'success', automatic: true, cadence: '每 10 分钟',
      history: [
        { label: '策略修改', at: '2026-12-22T15:31:00+08:00' },
        { label: '定时同步', at: '2026-12-22T15:30:00+08:00', detail: '排产内容无变化，未重复存档' },
      ],
    }])
    await render()
    expect(container.textContent).toContain('每 10 分钟')
    expect(container.textContent).toMatch(/最近检查.*15:30/)
    expect(container.textContent).toMatch(/最近存档.*10:00/)
    expect(container.textContent).toContain('排产内容无变化，未重复存档')
  })

  it('管理页检查无变化时保留列表，有新存档时自动更新列表，手动刷新也更新检查时间', async () => {
    setVisibleProducts(['FA'])
    const connection = { kind: 'configured', updatedAt: '2026-12-10T09:00:00+08:00' }
    actions.getScheduleFeishuConnectionStatus.mockResolvedValueOnce(connection)
      .mockResolvedValueOnce({ ...connection })
    const source = { code: 'FA', state: 'success', automatic: true, cadence: '每 10 分钟' }
    const at = '2026-12-22T11:00:00+08:00'
    const latest = { ...source, records: [{ at }], history: [{ at, label: '手动同步' }] }
    readSources.mockResolvedValueOnce([source]).mockResolvedValueOnce([source])
      .mockResolvedValueOnce([latest]).mockResolvedValueOnce([{
        ...latest, history: [{ label: '定时同步', at: '2026-12-22T11:10:00+08:00' }],
      }])
    await render()
    const notify = () => useSyncChanges.mock.lastCall?.[0]('production:plan:scheduling')
    await act(async () => { notify() })
    expect(actions.getScheduleExcelArchives).toHaveBeenCalledTimes(1)
    const entry = { ...ARCHIVE_SUMMARY[0], source: 'feishu', created_at: at, file_name: '飞书排产导出_20261222.xlsx' }
    actions.getScheduleExcelArchives.mockResolvedValue({ code: 200, data: [entry] })
    await act(async () => { notify() })
    expect(container.textContent).toContain(entry.file_name)
    expect(actions.getScheduleExcelArchives).toHaveBeenCalledTimes(2)
    await act(async () => {
      Array.from(container.querySelectorAll('button')).find(el => el.textContent?.includes('刷新'))?.click()
    })
    expect(container.textContent).toMatch(/最近检查.*11:10/)
  })

  it('does not treat an older Feishu file as a successful sync of a new configuration', async () => {
    actions.getScheduleFeishuConnectionStatus.mockResolvedValueOnce({
      kind: 'configured', updatedAt: '2026-12-10T11:00:00+08:00',
    })
    actions.getScheduleExcelArchives.mockResolvedValueOnce({
      code: 200,
      data: [{
        ...ARCHIVE_SUMMARY[0],
        created_at: '2026-12-10T10:00:00+08:00',
        file_name: '飞书排产导出_20261210.xlsx',
        created_by_name: null,
      }],
    })
    await render()
    expect(container.textContent).toContain('已关联，等待同步结果')
  })

  it('refreshes the connection status after saving the linked worksheet', async () => {
    await render()
    expect(container.textContent).toContain('待关联飞书排产表')
    actions.getScheduleFeishuConnectionStatus.mockResolvedValueOnce({
      kind: 'configured', updatedAt: '2026-12-10T11:00:00+08:00',
    })
    const onConfigSaved = syncEntry.props?.onConfigSaved
    expect(typeof onConfigSaved).toBe('function')
    await act(async () => { if (typeof onConfigSaved === 'function') onConfigSaved() })
    expect(container.textContent).toContain('已关联，等待同步结果')
  })

  it('reports a status request failure without labeling the product unconfigured', async () => {
    actions.getScheduleFeishuConnectionStatus.mockRejectedValueOnce(new Error('Request failed'))
    await render()
    expect(container.textContent).toContain('暂时无法获取接入状态')
    expect(container.textContent).not.toContain('待关联飞书排产表')
  })

  it('shows only authorized products and never queries a hidden restored product', async () => {
    setVisibleProducts(['LN', 'TY'])
    await render()
    expect([...container.querySelectorAll('[data-testid^="nav-block:"]')].map((item) => item.getAttribute('data-testid')))
      .toEqual(['nav-block:LN', 'nav-block:TY'])
    expect(actions.getScheduleExcelArchives.mock.calls.every((call) => call[2] === 'LN')).toBe(true)
    actions.getScheduleExcelArchives.mockClear()
    await act(async () => { (container.querySelector('[data-testid="nav-block:TY"]') as HTMLElement).click() })
    expect(actions.getScheduleExcelArchives).toHaveBeenCalledWith(1, 50, 'TY')
  })

  it.each([[], null])('does not load archives without visible products or query permission (%s)', async (sections) => {
    setVisibleProducts(sections, sections === null ? ['access'] : ['access', 'query'])
    await render()
    expect(container.textContent).toContain('暂无可查看的排产产品')
    expect(actions.getScheduleExcelArchives).not.toHaveBeenCalled()
    expect(container.querySelector('.ant-upload')).toBeNull()
  })

  it('clears displayed archive data when product authorization is revoked', async () => {
    await render()
    expect(container.textContent).toContain('2026-09排产.xlsx')
    await act(async () => { setVisibleProducts([]) })
    expect(container.textContent).not.toContain('2026-09排产.xlsx')
    expect(container.textContent).toContain('暂无可查看的排产产品')
  })

  it('shows the empty state when there are no archives', async () => {
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [],
    })
    await render()
    const text = container.textContent || ''
    expect(text).toContain('暂无存档')
  })

  it('uploads a file to the backend and renders the archived table', async () => {
    actions.uploadScheduleExcel.mockResolvedValue(UPLOAD_RESULT)
    await render()

    // 上传区展示大小限制提示
    expect(container.textContent || '').toContain(
      '仅支持 .xlsx / .xls，文件大小不超过 1MB',
    )

    const file = new File(['fake'], '9月排产.xlsx')
    await act(async () => {
      fakeUpload.trigger?.(file)
      await new Promise((r) => setTimeout(r, 60))
    })

    expect(actions.uploadScheduleExcel).toHaveBeenCalledTimes(1)
    const formData = actions.uploadScheduleExcel.mock.calls[0][0] as FormData
    expect(formData.get('file')).toBe(file)

    const text = (container.textContent || '') + (document.body.textContent || '')
    // message 提示渲染在 body portal
    expect(text).toContain('已存档：9月排产.xlsx')
    // 后端返回的行数据渲染成表格
    expect(text).toContain('排产计划 2026年7月1日 至 7月15日')
    expect(text).toContain('5')
    // 列表刷新
    expect(actions.getScheduleExcelArchives).toHaveBeenCalledTimes(2)
  })

  async function chooseExcel() {
    actions.uploadScheduleExcel.mockResolvedValue({
      ...UPLOAD_RESULT,
      data: { ...UPLOAD_RESULT.data, auto_sync_disabled: true },
    })
    await render()
    await act(async () => { await fakeUpload.trigger?.(new File(['fake'], '计划.xlsx')) })
  }

  async function clickUploadDialog(label: string) {
    const button = Array.from(document.querySelectorAll<HTMLButtonElement>('.ant-modal-footer button'))
      .find(item => item.textContent?.replace(/\s/g, '') === label)
    expect(button).toBeDefined()
    await act(async () => { button?.click() })
  }

  const automatic = { code: 'MC', state: 'configured', automatic: true }

  it.each(['pause', 'keep', 'cancel', 'failed'])('confirms active schedule sync before upload (%s)', async (mode) => {
    readSources.mockResolvedValueOnce([automatic])
    await chooseExcel()
    expect(readSources).toHaveBeenCalledWith('production:plan:scheduling', expect.any(AbortSignal))
    expect(actions.uploadScheduleExcel).not.toHaveBeenCalled()
    const dialog = document.querySelector('.ant-modal')
    expect(dialog?.textContent).toContain('霉酚酸')
    expect(dialog?.textContent).toContain('飞书排产内容未变时保留本次上传')
    expect(dialog?.textContent).toContain('首次同步、换表或飞书排产有变化时')
    const checkbox = dialog?.querySelector<HTMLInputElement>('input[type="checkbox"]')
    expect(checkbox?.checked).toBe(true)
    if (mode === 'keep') await act(async () => { checkbox?.click() })
    if (mode === 'failed') actions.uploadScheduleExcel.mockResolvedValueOnce({ code: 409, message: '正在同步' })
    await clickUploadDialog(mode === 'cancel' ? '取消' : '确认上传')
    if (mode === 'cancel') {
      expect(actions.uploadScheduleExcel).not.toHaveBeenCalled()
    } else {
      expect(actions.uploadScheduleExcel).toHaveBeenCalledTimes(1)
      const [data, product] = actions.uploadScheduleExcel.mock.calls[0]
      expect(product).toBe('MC')
      expect(data.get('disable_auto_sync')).toBe(mode === 'keep' ? null : 'true')
    }
    if (mode === 'pause') {
      expect(announceSyncChange).toHaveBeenCalledWith('production:plan:scheduling')
      expect(document.body.textContent).toContain('已关闭霉酚酸的飞书自动同步')
    } else {
      expect(announceSyncChange).not.toHaveBeenCalled()
      expect(document.body.textContent).not.toContain('已关闭霉酚酸的飞书自动同步')
    }
    if (mode === 'failed') {
      expect(document.querySelector('.ant-modal')?.textContent).toContain('计划.xlsx')
      expect(document.body.textContent).toContain('正在同步')
      await clickUploadDialog('确认上传')
      expect(actions.uploadScheduleExcel).toHaveBeenCalledTimes(2)
      expect(announceSyncChange).toHaveBeenCalledOnce()
    }
  })

  it('reports an archived file without claiming an older server disabled automatic sync', async () => {
    readSources.mockResolvedValueOnce([automatic])
    await chooseExcel()
    actions.uploadScheduleExcel.mockResolvedValueOnce(UPLOAD_RESULT)
    await clickUploadDialog('确认上传')
    expect(actions.uploadScheduleExcel).toHaveBeenCalledTimes(1)
    expect(document.body.textContent).toContain('已存档')
    expect(document.body.textContent).toContain('未能确认自动同步已关闭')
    expect(document.body.textContent).not.toContain('已关闭霉酚酸的飞书自动同步')
    expect(announceSyncChange).not.toHaveBeenCalled()
    expect(actions.getScheduleExcelArchives).toHaveBeenCalledTimes(2)
  })

  it('stops checking the selected file when switching products', async () => {
    let finish!: (sources: unknown[]) => void
    readSources.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await render()
    await act(async () => { fakeUpload.trigger?.(new File(['fake'], '计划.xlsx')) })
    await act(async () => { container.querySelector<HTMLElement>('[data-testid="nav-block:TY"]')?.click() })
    await act(async () => { finish([]) })
    expect(readSources.mock.calls[0][1].aborted).toBe(true)
    expect(actions.uploadScheduleExcel).not.toHaveBeenCalled()
  })

  it('skips confirmation when only another product is automatic', async () => {
    readSources.mockResolvedValueOnce([{ ...automatic, code: 'DR' }, { ...automatic, automatic: false }])
    await chooseExcel()
    expect(actions.uploadScheduleExcel.mock.calls[0][0].has('disable_auto_sync')).toBe(false)
    expect(document.querySelector('.ant-modal')).toBeNull()
  })

  it('warns an uploader without sync_config but never requests a policy change', async () => {
    useAuthStore.getState().setUser({ id: 'uploader', name: '排产员', role: 'user', permissions: [],
      page_permissions: [{ page_key: 'production:plan:scheduling', module_code: 'production',
        source: 'user', permissions: ['access', 'query', 'operate'], sensitive_actions: ['bulk_import'],
        data_scope: { scope_type: 'all' } }] })
    readSources.mockResolvedValueOnce([automatic])
    await chooseExcel()
    expect(document.querySelector('.ant-modal')?.textContent).toContain('没有修改同步方式的权限')
    expect(document.querySelector('.ant-modal input[type="checkbox"]')).toBeNull()
    await clickUploadDialog('确认上传')
    expect(actions.uploadScheduleExcel.mock.calls[0][0].has('disable_auto_sync')).toBe(false)
  })

  it('asks before uploading if sync status cannot be checked', async () => {
    readSources.mockRejectedValueOnce(new Error('unavailable'))
    await chooseExcel()
    expect(actions.uploadScheduleExcel).not.toHaveBeenCalled()
    expect(document.querySelector('.ant-modal')?.textContent).toContain('暂时无法确认')
    await clickUploadDialog('确认上传')
    expect(actions.uploadScheduleExcel.mock.calls[0][0].has('disable_auto_sync')).toBe(false)
  })

  it('renders empty merge anchors so covered columns stay aligned', async () => {
    // 他汀排产表场景：空锚点纵向合并（如倒罐罐序行上方）。锚点不占位时
    // 被覆盖格移除后整行左移，29 日的罐序会错位显示到 27 日列。
    actions.getScheduleExcelArchive.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        id: 'a-1',
        file_name: '2026-09排产.xlsx',
        sheet_name: '排产快照',
        rows: [
          ['H', '', 'a', 'b', 'c', 'd'],
          ['L', 'v1', 'x', 'y', 'VALUE', 'z'],
        ],
        merges: [{ s: { r: 0, c: 1 }, e: { r: 1, c: 1 } }],
        col_widths: [80, 80, 80, 80, 80, 80],
        row_count: 2,
        col_count: 6,
        created_at: '2026-09-08T02:00:00+08:00',
      },
    })
    await render()

    const viewButton = Array.from(container.querySelectorAll('button')).find(
      (b) => (b.textContent || '').includes('查看'),
    )
    expect(viewButton).toBeTruthy()
    await act(async () => {
      viewButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 60))
    })

    const tables = Array.from(container.querySelectorAll('table'))
    const grid = tables[tables.length - 1]
    const bodyRows: HTMLTableRowElement[] = Array.from(
      grid.querySelectorAll('tbody tr'),
    )
    const valueRow = bodyRows.find((tr) =>
      Array.from(tr.cells).some((c) => (c.textContent || '') === 'VALUE'),
    )
    expect(valueRow).toBeTruthy()
    // 被覆盖格（rowSpan 0）不渲染：值行 6 列只剩 5 个 td，且覆盖值不显示
    expect(valueRow?.cells.length).toBe(5)
    expect(valueRow?.textContent || '').not.toContain('v1')

    // 空锚点格必须带 rowSpan 占位：上一行的覆盖列在锚点行空出、整行左移
    const headRow = bodyRows.find((tr) =>
      Array.from(tr.cells).some((c) => (c.textContent || '') === 'H'),
    )
    expect(headRow?.cells[1]?.getAttribute('rowspan')).toBe('2')
  })

  it('rejects files over 1MB locally without calling the backend', async () => {
    actions.uploadScheduleExcel.mockResolvedValue(UPLOAD_RESULT)
    await render()

    const big = new File([new ArrayBuffer(1024 * 1024 + 1)], '超大排产.xlsx')
    await act(async () => {
      fakeUpload.trigger?.(big)
      await new Promise((r) => setTimeout(r, 60))
    })

    expect(actions.uploadScheduleExcel).not.toHaveBeenCalled()
    // message 提示渲染在 body portal
    expect(document.body.textContent || '').toContain(
      '文件大小不能超过 1MB',
    )
  })

  it('shows an error message when the upload action fails', async () => {
    actions.uploadScheduleExcel.mockResolvedValue({
      code: 400,
      message: 'Excel 解析失败：bad',
      data: null,
    })
    await render()

    const file = new File(['fake'], 'broken.xlsx')
    await act(async () => {
      fakeUpload.trigger?.(file)
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('Excel 解析失败：bad')
  })

  const uploadWithPlanChanges = (planChanges: number) => ({
    ...UPLOAD_RESULT,
    data: {
      ...UPLOAD_RESULT.data,
      merge: { recognized: true, plan_changes: planChanges },
    },
  })

  it('mentions plan changes after archiving a new sheet (a prompt, not a modal)', async () => {
    actions.uploadScheduleExcel.mockResolvedValue(uploadWithPlanChanges(3))
    await render()

    await act(async () => {
      fakeUpload.trigger?.(new File(['fake'], 'plan.xlsx'))
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('已存档：9月排产.xlsx')
    expect(text).toContain('与上一版相比有 3 处排产变动')
    expect(text).toContain('历史记录 → 按日期汇总')
    // 只提一句去哪处理：不弹窗打断上传
    expect(document.querySelector('.ant-modal-wrap:not([style*="display: none"])')).toBeNull()
  })

  it('stays quiet when the new sheet changes nothing', async () => {
    actions.uploadScheduleExcel.mockResolvedValue(uploadWithPlanChanges(0))
    await render()

    await act(async () => {
      fakeUpload.trigger?.(new File(['fake'], 'same.xlsx'))
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('已存档：9月排产.xlsx')
    expect(text).not.toContain('处排产变动')
  })

  const UPLOAD_WITH_HISTORY_CHANGES = {
    ...UPLOAD_RESULT,
    data: {
      ...UPLOAD_RESULT.data,
      merge: {
        recognized: true,
        matched_blocks: 1,
        frozen_columns: 4,
        discarded_changes: [
          {
            block: '2026-04',
            row: '发酵罐号',
            date: '2026-04-05',
            column: 1,
            old: 'B403',
            new: 'B404',
          },
        ],
        truncated: false,
        corrected: false,
        warning: '检测到 1 处「今天之前」的历史改动，已按冻结规则保留原存档',
      },
    },
  }

  it('renders duplicate history changes with distinct keys across pages and no rowKey deprecation', async () => {
    const errors = vi.spyOn(console, 'error')
    const change = UPLOAD_WITH_HISTORY_CHANGES.data.merge.discarded_changes[0]
    actions.uploadScheduleExcel.mockResolvedValue({
      ...UPLOAD_WITH_HISTORY_CHANGES,
      data: { ...UPLOAD_WITH_HISTORY_CHANGES.data, merge: {
        ...UPLOAD_WITH_HISTORY_CHANGES.data.merge,
        discarded_changes: Array.from({ length: 12 }, () => ({ ...change })),
      } },
    })
    await render()
    await act(async () => {
      fakeUpload.trigger?.(new File(['fake'], '9月排产.xlsx'))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog).not.toBeNull()
    await expectDistinctReportRowsAcrossPages(dialog!)
    expect(errors.mock.calls.flat().filter((value) => typeof value === 'string' && value.includes('`index` parameter of `rowKey`'))).toEqual([])
  })

  it('freezes history changes without fix entry when lacking permission', async () => {
    useAuthStore.getState().setUser({ id: 'uploader', name: '排产员', role: 'user',
      permissions: ['production:schedule-archive'],
      page_permissions: [{ page_key: 'production:plan:scheduling', module_code: 'production',
        source: 'user', permissions: ['access', 'query', 'operate'], sensitive_actions: ['bulk_import'],
        data_scope: { scope_type: 'all' } }] })
    actions.uploadScheduleExcel.mockResolvedValue(UPLOAD_WITH_HISTORY_CHANGES)
    await render()

    const file = new File(['fake'], '9月排产.xlsx')
    await act(async () => {
      fakeUpload.trigger?.(file)
      await new Promise((r) => setTimeout(r, 60))
    })

    // 只上传一次；冻结告警对无权限用户仅提示联系管理员
    expect(actions.uploadScheduleExcel).toHaveBeenCalledTimes(1)
    const text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('已按冻结规则保留原存档')
    expect(text).toContain('请联系管理员')
    expect(text).not.toContain('确认修正历史')
  })

  it('offers history fix with reason when permitted and re-uploads on confirm', async () => {
    useAuthStore.getState().setUser({ id: 'uploader', name: '排产员', role: 'user', permissions: [],
      page_permissions: [{ page_key: 'production:plan:scheduling', module_code: 'production',
        source: 'user', permissions: ['access', 'query', 'operate'], sensitive_actions: ['bulk_import', 'schedule-archive'],
        data_scope: { scope_type: 'all' } }] })
    actions.uploadScheduleExcel
      .mockResolvedValueOnce(UPLOAD_WITH_HISTORY_CHANGES)
      .mockResolvedValueOnce({
        ...UPLOAD_RESULT,
        message: '排产 Excel 已存档，已按新文件修正历史 1 处',
      })
    await render()

    const file = new File(['fake'], '9月排产.xlsx')
    await act(async () => {
      fakeUpload.trigger?.(file)
      await new Promise((r) => setTimeout(r, 60))
    })

    // 差异确认弹窗出现：展示改动明细
    let text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('检测到「今天之前」的历史改动')
    expect(text).toContain('B403')
    expect(text).toContain('B404')

    // 原因为空时确认按钮禁用
    const okButton = [...document.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('确认修正历史'),
    )
    expect(okButton).toBeDefined()
    expect((okButton as HTMLButtonElement).disabled).toBe(true)

    // 填写原因后确认 → 以 allow_history_fix 重传同一文件
    const textarea = document.body.querySelector('textarea')
    expect(textarea).not.toBeNull()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        'value',
      )?.set
      setter?.call(textarea, '排产表笔误，实际进 B404')
      textarea?.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise((r) => setTimeout(r, 30))
    })
    await act(async () => {
      ;(
        [...document.querySelectorAll('button')].find((b) =>
          b.textContent?.includes('确认修正历史'),
        ) as HTMLButtonElement
      ).click()
      await new Promise((r) => setTimeout(r, 60))
    })

    expect(actions.uploadScheduleExcel).toHaveBeenCalledTimes(2)
    const fixCall = actions.uploadScheduleExcel.mock.calls[1]
    // allow_history_fix / history_fix_reason 由 action 实现追加到 FormData,
    // 页面测试 mock 了 action 模块,这里断言页面传递的选项与同一文件
    expect((fixCall[0] as FormData).get('file')).toBe(file)
    expect(fixCall[2]).toEqual({
      allowHistoryFix: true,
      historyFixReason: '排产表笔误，实际进 B404',
    })
    text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('已存档并按新文件修正历史')
  })

  it('shows history fix records entry from the archive list', async () => {
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          ...ARCHIVE_SUMMARY[0],
          history_fixes: [
            {
              fixed_at: '2026-09-17T08:00:00+08:00',
              fixed_by_name: '张工',
              reason: '排产表笔误，实际进 B404',
              product_code: 'DR',
              file_name: '2026-09排产.xlsx',
              changes: [
                {
                  block: '2026-04',
                  row: '发酵罐号',
                  date: '2026-04-05',
                  column: 1,
                  old: 'B403',
                  new: 'B404',
                },
              ],
              changes_total: 1,
            },
          ],
        },
      ],
      meta: { page: 1, page_size: 50, total: 1, history_fix_total: 4 },
    })
    await render()

    // 列表行出现修正标记（不带数字：每份存档至多一条修正记录）
    let text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('历史修正')
    // 累计口径随 meta 返回，展示在历史存档卡片标题旁
    expect(text).toContain('本产品累计历史修正 4 次')

    // 点击行内"历史修正"标记 → 弹出修正记录（时间/操作人/原因 + 逐格改动）
    // （限定表格内并精确匹配,避免选中卡片标题的"累计历史修正"标签）
    const tag = [...container.querySelectorAll('table .ant-tag')].find(
      (el) => el.textContent?.trim() === '历史修正',
    )
    expect(tag).not.toBeUndefined()
    await act(async () => {
      ;(tag as HTMLElement).click()
      await new Promise((r) => setTimeout(r, 60))
    })
    text = (container.textContent || '') + (document.body.textContent || '')
    expect(text).toContain('历史修正记录：2026-09排产.xlsx')
    expect(text).toContain('排产表笔误，实际进 B404')
    expect(text).toContain('发酵罐号')
    expect(text).toContain('B403')
    expect(text).toContain('B404')
  })
})

// ═══════════════ 排产校验与排产约束（仅 FA） ═══════════════

const FA_CONSTRAINTS = {
  code: 200,
  message: 'success',
  data: {
    product_code: 'FA',
    standard_cycle_hours: 61,
    cycle_tolerance_hours: 4,
    max_cycle_hours: 72,
    turnaround_hours: 8,
    monthly_dump_target: 26,
  },
}

const VALIDATION_DATA = {
  scope: { from: '2026-09-30', blocks: ['9月27日～10月26日'] },
  coverage: { start: '2026-08-27', end: '2026-09-26' },
  issues: [
    {
      level: 'warn',
      rule: 'tank_overlap',
      text: '302A 批次 FA26301 的移种时刻早于上一批放罐作业结束，两批重叠',
      block: '9月27日～10月26日',
      date: '2026-10-02',
      tank_no: '302A',
      batch_no: 'FA26301',
    },
    {
      level: 'info',
      rule: 'seed_discarded',
      text: '种子 FA26315 次日无移种位，将废弃；若为有意留痕请确认',
      block: '9月27日～10月26日',
      date: '2026-10-01',
      tank_no: null,
      batch_no: 'FA26315',
    },
  ],
  summary: { warn: 1, info: 1 },
  constraints: null,
}

describe('SchedulingPage schedule validation (FA only)', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    setProductionAdminForTest()
    useProductContextStore.getState().setProductCode('FA')
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      message: 'success',
      data: ARCHIVE_SUMMARY,
    })
    actions.getScheduleConstraints.mockResolvedValue(FA_CONSTRAINTS)
    actions.getScheduleValidation.mockResolvedValue({
      code: 200,
      message: '发现 1 个疑似问题、1 个提示',
      data: VALIDATION_DATA,
    })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    vi.clearAllMocks()
  })

  async function render() {
    act(() => {
      root.render(<App><SchedulingPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
  }

  it('shows the constraints card with configured values on FA', async () => {
    await render()
    expect(actions.getScheduleConstraints).toHaveBeenCalledWith('FA')
    const text = container.textContent || ''
    expect(text).toContain('排产约束')
    expect(text).toContain('标准培养周期：')
    expect(text).toContain('61h')
    expect(text).toContain('72h')
    expect(text).toContain('26 批')
    // 存档行提供校验入口
    expect(
      [...container.querySelectorAll('button')].some((b) =>
        b.textContent?.includes('校验'),
      ),
    ).toBe(true)
  })

  it('opens the validation report modal from the archive row', async () => {
    await render()
    const validateBtn = [...container.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('校验'),
    ) as HTMLElement | undefined
    expect(validateBtn).toBeTruthy()
    await act(async () => {
      validateBtn!.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    expect(actions.getScheduleValidation).toHaveBeenCalledWith('a-1')
    const text = document.body.textContent || ''
    expect(text).toContain('排产校验：2026-09排产.xlsx')
    expect(text).toContain('需确认 1 项')
    expect(text).toContain('提示 1 项')
    expect(text).toContain('FA26301')
    expect(text).toContain('两批重叠')
    expect(text).toContain('FA26315')
  })

  it('renders duplicate validation issues with distinct keys across pages and no rowKey deprecation', async () => {
    const errors = vi.spyOn(console, 'error')
    actions.getScheduleValidation.mockResolvedValue({
      code: 200,
      data: { ...VALIDATION_DATA, issues: Array.from({ length: 12 }, () => ({ ...VALIDATION_DATA.issues[0] })) },
    })
    await render()
    await act(async () => {
      Array.from(container.querySelectorAll('button')).find((button) => button.textContent?.includes('校验'))?.click()
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog).not.toBeNull()
    await expectDistinctReportRowsAcrossPages(dialog!)
    expect(errors.mock.calls.flat().filter((value) => typeof value === 'string' && value.includes('`index` parameter of `rowKey`'))).toEqual([])
  })

  it('auto opens the validation report after upload when issues exist', async () => {
    actions.uploadScheduleExcel.mockResolvedValue({
      code: 200,
      message: 'success',
      data: {
        id: 'a-3',
        file_name: '10月排产.xlsx',
        sheet_name: '10月排产',
        row_count: 2,
        col_count: 2,
        created_at: '2026-09-30T02:00:00+08:00',
        validation: VALIDATION_DATA,
      },
    })
    await render()
    const file = new File(['fake'], '10月排产.xlsx')
    await act(async () => {
      fakeUpload.trigger?.(file)
      await new Promise((r) => setTimeout(r, 60))
    })
    const text = document.body.textContent || ''
    expect(text).toContain('排产校验：10月排产.xlsx')
    expect(text).toContain('两批重叠')
  })

  it('hides the constraint edit entry without sync_config sensitive action', async () => {
    useAuthStore.getState().setUser({
      id: 'fa-user', name: '排产用户', role: 'user',
      page_permissions: [{ page_key: 'production:plan:scheduling', module_code: 'production',
        source: 'user', permissions: ['access', 'query'], visible_sections: ['FA'], data_scope: { scope_type: 'all' } }],
    })
    await render()
    // 无 operate+sync_config：卡片仍展示配置值，但没有编辑入口
    expect(container.textContent).not.toContain('产量填报群')
    expect(container.textContent || '').toContain('排产约束')
    expect(container.textContent || '').toContain('61h')
    expect(
      [...container.querySelectorAll('button')].some((b) =>
        b.textContent === '编辑',
      ),
    ).toBe(false)
  })

  it('does not show validation entry on non-FA products', async () => {
    useProductContextStore.getState().setProductCode('MC')
    await render()
    const text = container.textContent || ''
    expect(text).not.toContain('排产约束')
    expect(
      [...container.querySelectorAll('button')].some((b) =>
        b.textContent?.includes('校验'),
      ),
    ).toBe(false)
  })

  it('saves constraints through the edit modal', async () => {
    actions.saveScheduleConstraints.mockResolvedValue({
      code: 200,
      message: 'success',
      data: FA_CONSTRAINTS.data,
    })
    await render()
    const editBtn = [...container.querySelectorAll('button')].find((b) =>
      b.textContent === '编辑',
    ) as HTMLElement | undefined
    expect(editBtn).toBeTruthy()
    await act(async () => {
      editBtn!.click()
      await new Promise((r) => setTimeout(r, 60))
    })
    const bodyText = document.body.textContent || ''
    expect(bodyText).toContain('编辑排产约束')
    expect(bodyText).toContain('标准培养周期(h)')
    const okBtn = [...document.body.querySelectorAll('.ant-modal-footer button')].find(
      (b) => b.classList.contains('ant-btn-primary'),
    ) as HTMLElement | undefined
    await act(async () => {
      okBtn!.click()
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(actions.saveScheduleConstraints).toHaveBeenCalledTimes(1)
    expect(actions.saveScheduleConstraints.mock.calls[0][1]).toBe('FA')
    expect(document.body.textContent || '').toContain('排产约束已保存')
  })
})

const syncEntry = vi.hoisted(() => ({
  props: null as Record<string, unknown> | null,
}))

vi.mock('@/components/production/SyncSettingsButton', () => ({
  default: (props: Record<string, unknown>) => {
    syncEntry.props = props
    return <button data-testid="feishu-sync-entry">飞书同步</button>
  },
}))

describe('排产飞书同步入口', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    setProductionAdminForTest()
    useProductContextStore.getState().setProductCode('DR')
    actions.getScheduleExcelArchives.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [],
    })
    syncEntry.props = null
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    vi.clearAllMocks()
  })

  it.each([
    ['DR', '多拉菌素'],
    ['MC', '霉酚酸'],
    ['FA', 'L-苯丙氨酸'],
    ['LN', '盐酸林可霉素'],
    ['LV', '洛伐他汀'],
    ['MV', '美伐他汀'],
    ['TY', 'L-色氨酸'],
  ])('%s 排产页把同步入口绑定到当前产品', async (code, productName) => {
    useProductContextStore.getState().setProductCode(code)
    act(() => {
      root.render(<App><SchedulingPage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    const entry = container.querySelector('[data-testid="feishu-sync-entry"]')
    expect(entry).toBeTruthy()
    expect(container.textContent?.includes('产量填报群')).toBe(code !== 'LN')
    expect(syncEntry.props).toMatchObject({
      productName,
      syncTarget: 'schedule_excel',
      pageKey: 'production:plan:scheduling',
    })
    expect(actions.getScheduleExcelArchives).toHaveBeenCalledWith(1, 50, code)
  })
})
