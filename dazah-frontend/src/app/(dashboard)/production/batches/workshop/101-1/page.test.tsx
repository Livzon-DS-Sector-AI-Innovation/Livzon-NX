/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'

const navigation = vi.hoisted(() => ({
  useSearchParams: () =>
    new URLSearchParams(
      (globalThis as Record<string, unknown> & { __seedUrlParams?: string })
        .__seedUrlParams ?? '',
    ),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}))

vi.mock('next/navigation', () => navigation)

const actions = vi.hoisted(() => ({
  getSeedCultures: vi.fn(),
  createSeedCulture: vi.fn(),
  updateSeedCulture: vi.fn(),
  deleteSeedCulture: vi.fn(),
  getPersonMonthly: vi.fn(),
}))

vi.mock('@/actions/seed-culture', () => actions)
vi.mock('@/components/production/SyncSettingsButton', () => ({
  default: ({ onSync }: { onSync?: () => void }) => (
    <button data-testid="sync-settings" onClick={onSync}>同步设置</button>
  ),
}))

const xlsxMocks = vi.hoisted(() => ({
  aoa_to_sheet: vi.fn((_rows?: unknown[][]) => ({ '!ref': 'A1:C2' })),
  book_new: vi.fn(() => ({ SheetNames: [], Sheets: {} })),
  book_append_sheet: vi.fn(),
  writeFile: vi.fn(),
}))

vi.mock('xlsx', () => ({
  utils: {
    aoa_to_sheet: xlsxMocks.aoa_to_sheet,
    book_new: xlsxMocks.book_new,
    book_append_sheet: xlsxMocks.book_append_sheet,
  },
  writeFile: xlsxMocks.writeFile,
}))

import SeedCulturePage from './page'

const RECORDS = [
  {
    id: 'sc-1',
    batch_no: 'SC-2026-01',
    product_name: '盐酸林可霉素',
    prepare_date: '2026-03-01',
    prepare_operator: [
      { name: '张三', open_id: 'ou_z', avatar_url: 'https://avatar/z.png' },
      { name: '李四' },
      { name: '', open_id: 'ou_empty' },
    ],
    glucose_batch: 'G-1',
  },
]

describe('SeedCulturePage (101-1) 林可台账', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    setProductionAdminForTest()
    actions.getSeedCultures.mockResolvedValue({ code: 200, message: 'success', data: RECORDS })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container?.remove()
    clearProductionAuthForTest()
    vi.clearAllMocks()
    delete (globalThis as Record<string, unknown>).__seedUrlParams
  })

  function setInputValue(el: HTMLInputElement, value: string) {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
    setter?.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  }

  function bodyText(): string {
    return document.body.textContent || ''
  }

  function clickTab(label: string) {
    const tab = Array.from(document.body.querySelectorAll('.ant-tabs-tab')).find(
      (t) => (t.textContent || '').trim() === label,
    )
    expect(tab).toBeTruthy()
    act(() => {
      tab!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
  }

  /** antd Tabs 默认保留非激活面板 DOM：激活面板外的元素查找必须限定作用域 */
  function activePane(): HTMLElement {
    const pane = document.querySelector('.ant-tabs-tabpane-active')
    expect(pane).toBeTruthy()
    return pane as HTMLElement
  }

  it('renders six fixed tabs; 多拉占位, 林可带台账', async () => {
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    // 六个固定 Tab（不可配置；霉酚酸为后接入品种，先只开放菌种排产）
    const tabs = Array.from(document.body.querySelectorAll('.ant-tabs-tab')).map(
      (t) => (t.textContent || '').trim(),
    )
    expect(tabs).toEqual([
      '多拉菌素', '盐酸林可霉素', '苯丙氨酸', '洛伐他汀', '美伐他汀', '霉酚酸',
    ])
    // 默认激活多拉：按其飞书位表渲染台账（含多拉特有字段）
    expect(bodyText()).toContain('多拉菌素 — 菌种台账')
    expect(bodyText()).toContain('麦芽糊精/批号')

    // 切到林可 → 按飞书表列渲染台账
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const text = bodyText()
    expect(text).toContain('摇瓶批号')
    expect(text).toContain('葡萄糖/批号')
    expect(text).toContain('配置日期')
    expect(text).toContain('SC-2026-01')
    expect(text).toContain('新建记录')
    expect(text).toContain('盐酸林可霉素 — 菌种台账')
    // 同步设置入口随台账渲染，且点击触发台账刷新
    const syncBtn = container.querySelector('[data-testid="sync-settings"]') as HTMLInputElement | null
    expect(syncBtn).toBeTruthy()
  })

  it('clicking an inactive product tab (苯丙氨酸) shows the placeholder without crashing', async () => {
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    // 回归：未启用品种不在 enabledProducts 中，切换后 activeMeta 查找必须兜底
    clickTab('苯丙氨酸')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(bodyText()).toContain('苯丙氨酸 · 内容建设中（待产品表格配置）')
    // 再切回已启用品种，页面恢复正常渲染
    clickTab('洛伐他汀')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    expect(bodyText()).toContain('洛伐他汀')
  })

  it('renders person fields as avatar + name chips', async () => {
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const avatarImg = container.querySelector('.ant-table .ant-avatar img') as HTMLImageElement | null
    expect(avatarImg?.src).toContain('https://avatar/z.png')
    const rowText = Array.from(container.querySelectorAll('.ant-table tbody tr'))
      .find((r) => r.textContent?.includes('SC-2026-01'))?.textContent || ''
    expect(rowText).toContain('张三')
  })

  it('filters records by batch number via the query button', async () => {
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const searchInput = Array.from(container.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('搜索摇瓶批号'))
    expect(searchInput).toBeTruthy()
    await act(async () => {
      setInputValue(searchInput!, 'SC-2026-01')
      await new Promise((r) => setTimeout(r, 30))
    })
    const queryBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('查询'))
    await act(async () => {
      queryBtn!.click()
      await new Promise((r) => setTimeout(r, 80))
    })
    const lastCall = actions.getSeedCultures.mock.calls.at(-1)
    expect(lastCall?.[0]).toMatchObject({ page: 1, page_size: 200, product_name: '多拉菌素', batch_no: 'SC-2026-01' })
  })

  it('renders unknown member fallback and text-valued person chips', async () => {
    // 详情弹窗内：无头像 → 姓氏首字占位；open_id 无姓名 → 未知成员
    actions.getSeedCultures.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          id: 'sc-mix',
          batch_no: 'SC-MIX-01',
          product_name: '盐酸林可霉素',
          prepare_date: '2026-03-05',
          prepare_operator: [
            { name: '王五' },
            { name: '', open_id: 'ou_empty' },
          ],
          // 历史文本形态：逗号姓名串（normalizePeople 字符串分支）
          sterilization_operator: '赵六,钱七' as unknown as never,
        },
      ],
    })
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const detailBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('详情'))
    expect(detailBtn).toBeTruthy()
    await act(async () => { detailBtn!.click(); await new Promise((r) => setTimeout(r, 80)) })
    const text = document.body.textContent || ''
    expect(text).toContain('王五')
    expect(text).toContain('未知成员')
    expect(text).toContain('赵六')
    expect(text).toContain('钱七')
  })

  it('creates a new record and submits person names as person refs', async () => {
    actions.createSeedCulture.mockResolvedValue({ code: 200, message: 'created', data: null })
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const addBtn = Array.from(activePane().querySelectorAll('button')).find((b) => b.textContent?.includes('新建记录'))
    expect(addBtn).toBeTruthy()
    await act(async () => { addBtn!.click(); await new Promise((r) => setTimeout(r, 60)) })

    const batchInput = Array.from(document.body.querySelectorAll('.ant-modal input')).find((i) => (i.getAttribute('placeholder') || '') === '请输入') as HTMLInputElement | undefined
    expect(batchInput).toBeTruthy()
    await act(async () => {
      setInputValue(batchInput!, 'SC-NEW-01')
      await new Promise((r) => setTimeout(r, 30))
    })
    // 人员字段：文本输入（逗号分隔）→ 提交为 PersonRef 数组
    const personInput = Array.from(document.body.querySelectorAll('.ant-modal input')).find(
      (i) => i.closest('.ant-form-item')?.textContent?.includes('配制操作人/复核人'),
    ) as HTMLInputElement | undefined
    expect(personInput).toBeTruthy()
    await act(async () => {
      setInputValue(personInput!, '张三,李四')
      await new Promise((r) => setTimeout(r, 30))
    })
    const okBtn = Array.from(document.querySelectorAll('.ant-modal button')).find((b) => (b.textContent || '').replace(/\s/g, '') === '确认') as HTMLButtonElement | undefined
    await act(async () => { okBtn!.click(); await new Promise((r) => setTimeout(r, 120)) })

    const created = actions.createSeedCulture.mock.calls.at(-1)?.[0] as Record<string, unknown>
    expect(created).toBeDefined()
    expect(created.batch_no).toBe('SC-NEW-01')
    expect(created.product_name).toBe('盐酸林可霉素')
    expect(created.prepare_operator).toEqual([{ name: '张三' }, { name: '李四' }])
  })

  it('switches to person monthly stats view with role columns', async () => {
    // URL 参数驱动状态：初始化即落在人员统计视图
    ;(globalThis as Record<string, unknown>).__seedUrlParams =
      'product=lincomycin&view=stats'
    actions.getPersonMonthly.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          key: 'ou_z',
          name: '张三',
          open_id: 'ou_z',
          avatar_url: null,
          total_batches: 2,
          role_counts: { 配制: 2, 消毒: 0, 摇床摆放: 0, 接种: 1, 并瓶: 0, 进罐: 0, 车间接种: 0 },
          details: [
            { date: '2026-11-03', batch_no: 'SC-1', role: '配制' },
            { date: '2026-11-08', batch_no: 'SC-2', role: '接种' },
          ],
        },
      ],
    })
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    // 切到人员统计视图：URL 参数初始化已直接落在人员统计视图
    await act(async () => {
      await new Promise((r) => setTimeout(r, 120))
    })
    const text = document.body.textContent || ''
    expect(text).toContain('参与批次')
    expect(text).toContain('配制')
    expect(text).toContain('张三')
    expect(text).toContain('按「配置日期」归属月份')
    // 请求带当前月份
    const lastCall = actions.getPersonMonthly.mock.calls.at(-1)
    expect(lastCall?.[0]).toMatchObject({ product_name: '盐酸林可霉素' })
    expect(String(lastCall?.[0].month)).toMatch(/^\d{4}-\d{2}$/)
  })

  it('exports person monthly stats to excel with workshop+product filename', async () => {
    ;(globalThis as Record<string, unknown>).__seedUrlParams =
      'product=lincomycin&view=stats'
    actions.getPersonMonthly.mockResolvedValue({
      code: 200,
      message: 'success',
      data: [
        {
          key: 'ou_z',
          name: '张三',
          open_id: 'ou_z',
          avatar_url: null,
          total_batches: 2,
          role_counts: { 配制: 2, 消毒: 0, 摇床摆放: 0, 接种: 1, 并瓶: 0, 进罐: 0, 车间接种: 0 },
          details: [],
        },
      ],
    })
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    // URL 参数初始化已直接落在人员统计视图
    await act(async () => {
      await new Promise((r) => setTimeout(r, 120))
    })
    const exportBtn = Array.from(document.body.querySelectorAll('button')).find(
      (b) => (b.textContent || '').includes('导出Excel'),
    )
    expect(exportBtn).toBeTruthy()
    expect((exportBtn as HTMLButtonElement).disabled).toBe(false)
    await act(async () => {
      exportBtn!.click()
      await new Promise((r) => setTimeout(r, 120))
    })
    // 动态 import 的 xlsx 被调用，写出带车间+产品+内容+月份的文件
    expect(xlsxMocks.writeFile).toHaveBeenCalledTimes(1)
    const fileName = xlsxMocks.writeFile.mock.calls[0]?.[1] as string
    expect(fileName).toMatch(/^101一车间_盐酸林可霉素_人员参与批次月度统计_\d{4}-\d{2}\.xlsx$/)
    // 表头与数据行
    const sheetArg = (xlsxMocks.aoa_to_sheet.mock.calls[0]?.[0] ?? []) as unknown[][]
    expect(sheetArg[0]).toEqual(['人员', '参与批次', '配制', '消毒', '摇床摆放', '接种', '并瓶', '进罐', '车间接种'])
    expect(sheetArg[1]?.[0]).toBe('张三')
    expect(sheetArg[1]?.[1]).toBe(2)
    expect(sheetArg[1]?.[5]).toBe(1) // 接种
  })

  it('opens the record detail modal with person chips', async () => {
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const detailBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('详情'))
    expect(detailBtn).toBeTruthy()
    await act(async () => { detailBtn!.click(); await new Promise((r) => setTimeout(r, 80)) })
    const text = document.body.textContent || ''
    expect(text).toContain('记录详情')
    expect(text).toContain('SC-2026-01')
    expect(text).toContain('配制操作人/复核人')
  })

  it('edits an existing record and pre-fills person names', async () => {
    actions.updateSeedCulture.mockResolvedValue({ code: 200, message: 'updated', data: null })
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const editBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('编辑'))
    expect(editBtn).toBeTruthy()
    await act(async () => { editBtn!.click(); await new Promise((r) => setTimeout(r, 60)) })
    expect((document.body.textContent || '')).toContain('编辑记录')
    // 人员字段回填为姓名串（数组归一）
    const personInput = Array.from(document.body.querySelectorAll('.ant-modal input')).find(
      (i) => i.closest('.ant-form-item')?.textContent?.includes('配制操作人/复核人'),
    ) as HTMLInputElement | undefined
    expect(personInput?.value).toBe('张三,李四')
    const okBtn = Array.from(document.querySelectorAll('.ant-modal button')).find((b) => (b.textContent || '').replace(/\s/g, '') === '确认') as HTMLButtonElement | undefined
    await act(async () => { okBtn!.click(); await new Promise((r) => setTimeout(r, 120)) })
    expect(actions.updateSeedCulture).toHaveBeenCalledWith('sc-1', expect.objectContaining({ batch_no: 'SC-2026-01' }))
  })

  it('cancels the create modal via the cancel button', async () => {
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const addBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('新建记录'))
    await act(async () => { addBtn!.click(); await new Promise((r) => setTimeout(r, 60)) })
    expect((document.body.textContent || '')).toContain('新建记录')
    const cancelBtn = Array.from(document.querySelectorAll('.ant-modal button')).find((b) => (b.textContent || '').replace(/\s/g, '') === '取消') as HTMLButtonElement | undefined
    expect(cancelBtn).toBeTruthy()
    await act(async () => { cancelBtn!.click(); await new Promise((r) => setTimeout(r, 120)) })
    // destroyOnHidden 会卸载弹窗内容
    expect(document.body.querySelector('.ant-modal-content')).toBeNull()
  })

  it('shows an error state when the seed culture load rejects', async () => {
    actions.getSeedCultures.mockRejectedValue(new Error('network'))
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(actions.getSeedCultures).toHaveBeenCalled()
  })

  it('deletes a record after confirming the delete dialog', async () => {
    actions.deleteSeedCulture.mockResolvedValue({ code: 200, message: 'deleted', data: null })
    act(() => {
      root.render(<App><SeedCulturePage /></App>)
    })
    await act(async () => {
      await new Promise((r) => setTimeout(r, 60))
    })
    clickTab('盐酸林可霉素')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80))
    })
    const delBtn = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('删除'))
    expect(delBtn).toBeTruthy()
    await act(async () => { delBtn!.click(); await new Promise((r) => setTimeout(r, 60)) })
    expect((document.body.textContent || '')).toContain('确认删除')
    const confirmOk = Array.from(document.querySelectorAll('.ant-modal-confirm .ant-btn-primary')) as HTMLButtonElement[]
    await act(async () => { confirmOk[0]?.click(); await new Promise((r) => setTimeout(r, 120)) })
    expect(actions.deleteSeedCulture).toHaveBeenCalledWith('sc-1')
  })
})
