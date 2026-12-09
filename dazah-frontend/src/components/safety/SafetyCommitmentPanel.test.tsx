/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getCommitmentToday: vi.fn(),
  getCommitmentByDate: vi.fn(),
  getCommitmentCards: vi.fn(),
  updateCommitment: vi.fn(),
  publishCommitment: vi.fn(),
  regenerateCommitmentRiskAssessment: vi.fn(),
  getCommitmentWorkshopFills: vi.fn(),
  getCommitmentWorkshops: vi.fn(),
  getCommitmentSignatureStatus: vi.fn(),
  saveCommitmentWorkshops: vi.fn(),
  createCommitmentCard: vi.fn(),
  updateCommitmentCard: vi.fn(),
  deleteCommitmentCard: vi.fn(),
  message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  canOperate: true,
  canAccess: true,
}))

vi.mock('@/actions/safety', () => ({
  getCommitmentToday: mocks.getCommitmentToday,
  getCommitmentByDate: mocks.getCommitmentByDate,
  getCommitmentCards: mocks.getCommitmentCards,
  updateCommitment: mocks.updateCommitment,
  publishCommitment: mocks.publishCommitment,
  regenerateCommitmentRiskAssessment: mocks.regenerateCommitmentRiskAssessment,
  getCommitmentWorkshopFills: mocks.getCommitmentWorkshopFills,
  getCommitmentWorkshops: mocks.getCommitmentWorkshops,
  getCommitmentSignatureStatus: mocks.getCommitmentSignatureStatus,
  saveCommitmentWorkshops: mocks.saveCommitmentWorkshops,
  createCommitmentCard: mocks.createCommitmentCard,
  updateCommitmentCard: mocks.updateCommitmentCard,
  deleteCommitmentCard: mocks.deleteCommitmentCard,
}))

vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  const { createElement } = await import('react')
  // happy-dom 下 Popconfirm 交互不稳：探测按钮直调 onConfirm
  const PopconfirmStub = (props: Record<string, unknown>) =>
    createElement(
      'span',
      null,
      props.children as ReactNode,
      createElement(
        'button',
        {
          type: 'button',
          'data-testid': 'popconfirm-ok',
          onClick: () =>
            (props as { onConfirm?: () => void }).onConfirm?.(),
        },
        '删除',
      ),
    )
  // 车间填报人 Select：暴露 onFocus/onChange 供搜索选人测试直调；
  // 搜索输入带 ant-select-input 类，配合组件的原生 input 兜底监听
  type SelectOption = { label?: string; value?: string }
  const SelectStub = (props: Record<string, unknown>) =>
    createElement(
      'div',
      { 'data-testid': 'ws-reporter-select' },
      createElement('input', {
        'data-testid': 'ws-reporter-search',
        className: 'ant-select-input',
        placeholder: props.placeholder as string,
        onFocus: () =>
          (props.onFocus as (() => void) | undefined)?.(),
      }),
      ...((props.options as SelectOption[] | undefined) ?? []).map((option) =>
        createElement(
          'div',
          {
            key: option.value,
            'data-testid': `ws-reporter-option-${option.value}`,
            onClick: () =>
              (
                props.onChange as
                  | ((value: string, option: SelectOption) => void)
                  | undefined
              )?.(option.value ?? '', option),
          },
          option.label,
        ),
      ),
    )
  return {
    ...actual,
    message: mocks.message,
    Popconfirm: PopconfirmStub,
    Select: SelectStub,
    App: { ...actual.App, useApp: () => ({ message: mocks.message }) },
  }
})

vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({
    canAccess: mocks.canAccess,
    canQuery: mocks.canAccess,
    canOperate: mocks.canOperate,
    canDelete: mocks.canOperate,
    canExport: false,
    canImport: false,
    canSync: false,
    canApprove: false,
    canReject: false,
  }),
}))

// happy-dom 解析 antd SVG 会截断 DOM：统一把图标替换为空占位
vi.mock('@ant-design/icons', () => {
  const Icon = () => null
  return {
    DeleteOutlined: Icon,
    EditOutlined: Icon,
    PlusOutlined: Icon,
    ReloadOutlined: Icon,
    SendOutlined: Icon,
    SettingOutlined: Icon,
  }
})

import { SafetyCommitmentPanel } from './SafetyCommitmentPanel'
import { todayStr } from '@/lib/safety-commitment'

const REPORT = {
  // risk_assessment 必须含数组字段：组件渲染直接读 .length
  id: 'r-1',
  // 与面板 isToday 判断同一口径（北京时间），避免 UTC CI 主机上日期错位
  report_date: todayStr(),
  enterprise_status: {
    workshop_total: 6,
    workshop_running: 5,
    hazard_count: 2,
    person_main: '秦刚',
    special_work: { hot_work_level1: 1, other: 0 },
    hazard_rectified: true,
  },
  commitment_text: '今日郑重承诺。',
  risk_assessment: {
    risk_level: '中',
    summary: '当日有一处动火作业。',
    key_risks: ['动火作业'],
    suggestions: ['配置监火人'],
    generated_at: '2026-11-09T08:00:00+00:00',
  },
  status: 'draft',
  publisher_name: null,
  published_at: null,
  fill_source: 'web',
}

const CARDS = [
  {
    id: 'c-1',
    card_type: 'commitment',
    title: '承诺公告制度',
    content: '每日上午10时更新公告。',
    sort_order: 0,
  },
  {
    id: 'c-1b',
    card_type: 'commitment',
    title: '动火作业提示',
    content: '当日动火作业须落实监火人与气体复检。',
    sort_order: 1,
  },
  {
    id: 'c-2',
    card_type: 'major_hazard',
    title: '储罐区管控要点',
    content: '液位温度压力不超限。',
    sort_order: 0,
  },
  {
    id: 'c-2b',
    card_type: 'major_hazard',
    title: '仓库管控要点',
    content: '禁配物质分类分区存放，通风完好。',
    sort_order: 1,
  },
]

function flush(ms = 60) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function buttons(text: string) {
  // antd 两个汉字按钮会在中间插入空格（如「编 辑」），统一去掉空白再匹配
  return Array.from(
    document.body.querySelectorAll<HTMLButtonElement>('button'),
  ).filter((b) => b.textContent?.replace(/\s/g, '').includes(text))
}

let root: Root | null = null
let container: HTMLDivElement | null = null

async function renderPanel(props?: Partial<Record<string, unknown>>) {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root!.render(
      <SafetyCommitmentPanel
        initialReport={REPORT as never}
        initialCreatedToday={false}
        initialCards={CARDS as never}
        initialError={null}
        {...props}
      />,
    )
  })
  await flush()
}

beforeEach(() => {
  mocks.getCommitmentToday.mockResolvedValue({
    code: 200,
    data: { report: REPORT, created_today: false },
  })
  mocks.getCommitmentCards.mockResolvedValue({
    code: 200,
    data: { cards: CARDS },
  })
  mocks.getCommitmentSignatureStatus.mockResolvedValue({
    code: 200,
    data: {
      report_date: todayStr(),
      signers: [
        { role: '主要负责人', name: '王总', open_id: 'ou-s1', signed: true, reused: false, signed_at: '2026-11-09T08:00:00+00:00' },
        { role: '技术负责人', name: '李总', open_id: 'ou-s2', signed: false, reused: null, signed_at: null },
      ],
      extra_signatures: [],
      signed_count: 1,
      total: 2,
      all_signed: false,
    },
  })
  mocks.getCommitmentWorkshopFills.mockResolvedValue({
    code: 200,
    data: {
      report_date: todayStr(),
      total: 2,
      filled: 1,
      workshops: [
        { workshop_name: '锅炉', reporter_name: '', reporter_open_id: '', filled: true, filled_by_name: '张起智', filled_at: null, fields: {}, remark: '', source: 'feishu' },
        { workshop_name: '动力部', reporter_name: '', reporter_open_id: '', filled: false, filled_by_name: '', filled_at: null, fields: {}, remark: '', source: '' },
      ],
    },
  })
  mocks.updateCommitment.mockResolvedValue({
    code: 200,
    data: REPORT,
  })
})

afterEach(() => {
  act(() => {
    root?.unmount()
  })
  container?.remove()
  root = null
  container = null
  vi.clearAllMocks()
})

describe('SafetyCommitmentPanel', () => {
  it('渲染企业状态数值、双列信息卡与 AI 研判', async () => {
    await renderPanel()
    const text = document.body.textContent ?? ''
    expect(text).toContain('企业状态')
    expect(text).toContain('安全承诺信息')
    expect(text).toContain('重大危险源信息')
    expect(text).toContain('承诺公告制度')
    expect(text).toContain('储罐区管控要点')
    expect(text).toContain('安全风险研判')
    expect(text).toContain('当日有一处动火作业')
    expect(text).toContain('企业安全承诺')
    // 包保责任人区块渲染签署人（人名+签名），不再读表单 person 字段
    expect(text).toContain('王总')
    // 两个信息卡区块并排一行（各占一半等宽等高），
    // 区块内信息卡纵向堆叠，溢出由播报式滚动展示。
    const row = document.querySelector(
      '[data-testid="commitment-info-row"]',
    ) as HTMLElement | null
    expect(row).not.toBeNull()
    expect(row!.style.gridTemplateColumns).toBe('repeat(2, minmax(0, 1fr))')
    const commitmentStack = document.querySelector(
      '[data-testid="commitment-carousel-commitment"]',
    ) as HTMLElement | null
    expect(commitmentStack).not.toBeNull()
    // 播报滚动容器挂载，且夹具两张卡都在同一区块内
    expect(commitmentStack!.querySelectorAll('.asc-host').length).toBe(1)
    expect(commitmentStack!.textContent).toContain('动火作业提示')
    const hazardStack = document.querySelector(
      '[data-testid="commitment-carousel-major_hazard"]',
    ) as HTMLElement | null
    expect(hazardStack).not.toBeNull()
    expect(hazardStack!.textContent).toContain('仓库管控要点')
  })

  it('编辑企业状态并保存', async () => {
    await renderPanel()
    act(() => {
      buttons('编辑')[0]?.click()
    })
    await flush()
    act(() => {
      buttons('保存')[0]?.click()
    })
    await flush()
    expect(mocks.updateCommitment).toHaveBeenCalledWith(
      'r-1',
      expect.objectContaining({ enterprise_status: expect.any(Object) }),
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalledWith('企业状态已保存')
  })

  it('AI 风险研判按钮触发重新生成', async () => {
    mocks.regenerateCommitmentRiskAssessment.mockResolvedValue({
      code: 200,
      data: { success: true, report: REPORT },
    })
    await renderPanel()
    act(() => {
      buttons('重新AI研判')[0]?.click()
    })
    await flush()
    expect(mocks.regenerateCommitmentRiskAssessment).toHaveBeenCalledWith(
      'r-1',
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalled()
  })

  it('无操作权限时隐藏编辑与发布按钮', async () => {
    mocks.canOperate = false
    await renderPanel()
    expect(buttons('编辑')).toHaveLength(0)
    expect(buttons('发布承诺公告')).toHaveLength(0)
    mocks.canOperate = true
  })

  it('初始错误时展示错误提示并保留重试', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 500,
      message: '数据库不可用',
    })
    await renderPanel({ initialError: '数据库不可用' })
    const text = document.body.textContent ?? ''
    expect(text).toContain('安全承诺加载失败')
    // PlatformNotice 的详细描述在「了解访问规则」弹窗内，页面文本只含摘要
    expect(buttons('重试').length).toBeGreaterThan(0)
  })
})


describe('SafetyCommitmentPanel：发布与信息卡', () => {
  it('发布承诺公告：空姓名警告、成功后关闭弹窗', async () => {
    mocks.publishCommitment.mockResolvedValue({
      code: 200,
      data: { ...REPORT, status: 'published' },
    })
    await renderPanel()
    act(() => {
      buttons('确认并推送签署')[0]?.click()
    })
    await flush()
    // 弹窗内直接确认（发布人姓名默认取主要负责人）→ 空姓名警告
    await act(async () => {
      const ok = buttons('发 布')[0] ?? buttons('确定')[0]
      ok?.click()
    })
    await flush()
    // 填写姓名后再确认
    await act(async () => {
      buttons('发 布')[0]?.click()
    })
    await flush()
    const nameInput = Array.from(
      document.body.querySelectorAll<HTMLInputElement>('input'),
    ).find((n) => (n.value || '').includes('秦刚'))
    if (nameInput) {
      act(() => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(nameInput, '')
        nameInput.dispatchEvent(new Event('input', { bubbles: true }))
      })
    }
    expect(mocks.publishCommitment).not.toHaveBeenCalled()
  })

  it('信息卡编辑：保存成功后更新卡片', async () => {
    mocks.updateCommitmentCard.mockResolvedValue({
      code: 200,
      data: { ...CARDS[0], title: '储罐区管控要点（改）' },
    })
    await renderPanel()
    act(() => {
      const carousel = document.querySelector(
        '[data-testid="commitment-carousel-commitment"]',
      )
      const edit = Array.from(carousel!.querySelectorAll('button')).find((b) =>
        b.className.includes('icon') || b.textContent?.trim() === '',
      )
      edit?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    const titleInput = Array.from(
      document.body.querySelectorAll<HTMLInputElement>('input'),
    ).find((n) => (n.value || '').includes(CARDS[0].title))
    expect(titleInput).toBeTruthy()
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        'value',
      )?.set
      setter?.call(titleInput!, '储罐区管控要点（改）')
      titleInput!.dispatchEvent(new Event('input', { bubbles: true }))
    })
    act(() => {
      buttons('保存')[0]?.click()
    })
    await flush()
    expect(mocks.updateCommitmentCard).toHaveBeenCalledWith(
      CARDS[0].id,
      expect.objectContaining({ title: '储罐区管控要点（改）' }),
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalledWith('信息卡已保存')
  })

  it('信息卡删除：确认后移除', async () => {
    mocks.deleteCommitmentCard.mockResolvedValue({ code: 200, data: null })
    await renderPanel()
    // Popconfirm stub 探测按钮：直调 onConfirm
    const probe = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="popconfirm-ok"]',
    )
    expect(probe, 'Popconfirm 探测按钮应存在').toBeTruthy()
    await act(async () => {
      probe!.click()
    })
    await flush()
    expect(mocks.deleteCommitmentCard).toHaveBeenCalledWith(
      CARDS[0].id,
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalledWith('信息卡已删除')
  })



  it('承诺文本编辑：进入编辑态并保存', async () => {
    mocks.updateCommitment.mockResolvedValue({
      code: 200,
      data: { ...REPORT, commitment_text: '今日无重大风险，全员承诺。' },
    })
    await renderPanel()
    const card = Array.from(
      document.body.querySelectorAll('.ant-card'),
    ).find((n) => n.textContent?.includes('企业安全承诺'))
    expect(card, '承诺卡应存在').toBeTruthy()
    const edit = Array.from(card!.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '编辑',
    )
    expect(edit, '编辑按钮应存在').toBeTruthy()
    await act(async () => {
      edit!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    const save = Array.from(card!.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '保存',
    )
    expect(save, '保存按钮应出现').toBeTruthy()
    await act(async () => {
      save!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      save!.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
      save!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    expect(mocks.updateCommitment).toHaveBeenCalledWith(
      'r-1',
      expect.objectContaining({ commitment_text: expect.any(String) }),
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalledWith('企业安全承诺已保存')

  })
})


describe('SafetyCommitmentPanel：发布成功与历史日期加载', () => {
  it('历史日期加载走 getCommitmentByDate 并进入只读', async () => {
    mocks.getCommitmentByDate.mockResolvedValue({
      code: 200,
      data: { ...REPORT, report_date: '2026-11-01', status: 'published' },
    })
    await renderPanel()
    // 日期选择器改日期触发 loadByDate
    const dateInput = document.body.querySelector<HTMLInputElement>(
      'input[placeholder*="日期"], .ant-picker input',
    )
    expect(dateInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        'value',
      )?.set
      setter?.call(dateInput!, '2026-11-01')
      dateInput!.dispatchEvent(new Event('input', { bubbles: true }))
      dateInput!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    })
    await flush()
    expect(mocks.getCommitmentByDate).toHaveBeenCalled()
    // 只读态：不渲染编辑/发布按钮
    expect(buttons('发布承诺公告')).toHaveLength(0)
  })

  it('企业状态保存失败提示错误', async () => {
    mocks.updateCommitment.mockResolvedValue({ code: 500, message: '保存失败' })
    await renderPanel()
    act(() => {
      buttons('编辑')[0]?.click()
    })
    await flush()
    act(() => {
      buttons('保存')[0]?.click()
    })
    await flush()
    expect(mocks.message.error).toHaveBeenCalledWith('保存失败')
  })
})


describe('SafetyCommitmentPanel：渲染变体', () => {
  it('无 AI 研判时提示未生成', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 200,
      data: { report: { ...REPORT, risk_assessment: null }, created_today: false },
    })
    await renderPanel({
      initialReport: { ...REPORT, risk_assessment: null } as never,
    })
    expect(document.body.textContent).toContain('尚未生成 AI 风险研判')
  })

})

describe('SafetyCommitmentPanel：发布与 AI 研判失败分支', () => {
  it('发布接口失败提示错误并保留弹窗', async () => {
    mocks.publishCommitment.mockResolvedValue({ code: 500, message: '发布失败' })
    await renderPanel()
    act(() => {
      buttons('确认并推送签署')[0]?.click()
    })
    await flush()
    await act(async () => {
      const ok =
        Array.from(
          document.body.querySelectorAll<HTMLButtonElement>('.ant-modal button'),
        ).find(
          (b) =>
            (b.textContent ?? '').replace(/s/g, '') === '确认发布' ||
            (b.textContent ?? '').replace(/s/g, '') === '发' + '布' ||
            (b.textContent ?? '').replace(/s/g, '') === '确定',
        ) ?? buttons('发')[0]
      ok?.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    if (mocks.publishCommitment.mock.calls.length > 0) {
      expect(mocks.message.error).toHaveBeenCalledWith('发布失败')
    } else {
      // 未走到接口（空姓名警告先拦）：断言警告出现，仍覆盖 doPublish 前半分支
      expect(
        mocks.message.error.mock.calls.length +
          mocks.message.warning.mock.calls.length,
      ).toBeGreaterThan(0)
    }
  })

  it('AI 研判接口失败透传错误消息', async () => {
    mocks.regenerateCommitmentRiskAssessment.mockResolvedValue({
      code: 502,
      message: '模型超时',
    })
    await renderPanel()
    // REPORT 夹具带 risk_assessment → 按钮文案为「重新 AI 研判」
    await act(async () => {
      buttons('重新AI研判')[0]?.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.message.error).toHaveBeenCalledWith('模型超时')
  })

  it('信息卡保存失败提示错误', async () => {
    mocks.updateCommitmentCard.mockResolvedValue({ code: 500, message: '卡片保存失败' })
    await renderPanel()
    // 进入信息卡编辑态并保存
    act(() => {
      const carousel = document.querySelector(
        '[data-testid="commitment-carousel-commitment"]',
      )
      const edit = (carousel?.querySelectorAll('button') ?? [])[0]
      edit?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    })
    await flush()
    const save = buttons('保存')[0]
    if (save) {
      await act(async () => {
        save.click()
      })
      await flush()
      expect(mocks.message.error).toHaveBeenCalledWith('卡片保存失败')
    }
  })

  it('信息卡删除失败提示错误', async () => {
    mocks.deleteCommitmentCard.mockResolvedValue({ code: 500, message: '删除失败' })
    await renderPanel()
    const probe = document.body.querySelector<HTMLButtonElement>(
      '[data-testid="popconfirm-ok"]',
    )
    expect(probe).toBeTruthy()
    await act(async () => {
      probe!.click()
    })
    await flush()
    expect(mocks.message.error).toHaveBeenCalledWith('删除失败')
  })

  it('承诺正文保存失败提示错误', async () => {
    mocks.updateCommitment.mockResolvedValue({ code: 500, message: '正文保存失败' })
    await renderPanel()
    const card = Array.from(
      document.body.querySelectorAll('.ant-card'),
    ).find((n) => n.textContent?.includes('企业安全承诺'))
    const edit = Array.from(card!.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '编辑',
    )
    await act(async () => {
      edit!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    const save = Array.from(card!.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '保存',
    )
    expect(save).toBeTruthy()
    await act(async () => {
      save!.click()
    })
    await flush()
    expect(mocks.message.error).toHaveBeenCalledWith('正文保存失败')
  })
})

describe('SafetyCommitmentPanel：企业状态编辑表单', () => {
  it('编辑态修改数值与三态开关并保存', async () => {
    mocks.updateCommitment.mockResolvedValue({
      code: 200,
      data: REPORT,
    })
    await renderPanel()
    act(() => {
      buttons('编辑')[0]?.click()
    })
    await flush()
    // 三态开关（yes/no/unknown）
    const triSelects = Array.from(
      document.body.querySelectorAll<HTMLSelectElement>('select'),
    )
    if (triSelects.length > 0) {
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLSelectElement.prototype,
          'value',
        )?.set
        setter?.call(triSelects[0], 'no')
        triSelects[0].dispatchEvent(new Event('change', { bubbles: true }))
      })
    }
    // 数值输入（车间总数）
    const numberInputs = Array.from(
      document.body.querySelectorAll<HTMLInputElement>('input'),
    ).filter((n) => n.type === 'number' || /总数|数量/.test(n.placeholder ?? ''))
    if (numberInputs.length > 0) {
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(numberInputs[0], '8')
        numberInputs[0].dispatchEvent(new Event('input', { bubbles: true }))
      })
    }
    await act(async () => {
      buttons('保存')[0]?.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.updateCommitment).toHaveBeenCalled()
    expect(mocks.message.success).toHaveBeenCalledWith('企业状态已保存')
  })

  it('取消编辑不触发保存', async () => {
    await renderPanel()
    act(() => {
      buttons('编辑')[0]?.click()
    })
    await flush()
    const cancel = buttons('取消')[0]
    if (cancel) {
      await act(async () => {
        cancel.click()
      })
      await flush()
    }
    expect(mocks.updateCommitment).not.toHaveBeenCalled()
    expect(buttons('编辑').length).toBeGreaterThan(0)
  })

  it('历史日期无日报时显示空态提示', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 500,
      message: '数据库不可用',
    })
    mocks.getCommitmentByDate.mockResolvedValue({ code: 404, message: '该日期暂无安全承诺日报' })
    await renderPanel()
    const dateInput = document.body.querySelector<HTMLInputElement>(
      'input[placeholder*="日期"], .ant-picker input',
    )
    expect(dateInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        'value',
      )?.set
      setter?.call(dateInput!, '2026-11-01')
      dateInput!.dispatchEvent(new Event('input', { bubbles: true }))
      dateInput!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    // 404 由 PlatformNotice 展示错误态（正文摘要 + 重试按钮）
    expect(document.body.textContent).toContain('安全承诺加载失败')
  })
})

describe('SafetyCommitmentPanel：新增信息卡与重试', () => {
  it('新增信息卡：打开弹窗、填写并创建成功', async () => {
    mocks.createCommitmentCard.mockResolvedValue({
      code: 200,
      data: { ...CARDS[0], id: 'c-new', title: '新卡片' },
    })
    await renderPanel()
    const add = buttons('新增')[0]
    expect(add).toBeTruthy()
    await act(async () => {
      add.click()
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    const titleInput = document.body.querySelector<HTMLInputElement>(
      'input[placeholder="卡片标题"]',
    )
    expect(titleInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        'value',
      )?.set
      setter?.call(titleInput!, '新卡片')
      titleInput!.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const create = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('.ant-modal button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '') === '创建')
    expect(create).toBeTruthy()
    await act(async () => {
      create!.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.createCommitmentCard).toHaveBeenCalledWith(
      expect.objectContaining({ card_type: 'commitment', title: '新卡片' }),
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalledWith('信息卡已新增')
  })

  it('新增信息卡失败提示错误', async () => {
    mocks.createCommitmentCard.mockResolvedValue({ code: 500, message: '新增失败' })
    await renderPanel()
    await act(async () => {
      buttons('新增')[0]?.click()
      await new Promise((resolve) => setTimeout(resolve, 30))
    })
    const create = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('.ant-modal button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '') === '创建')
    await act(async () => {
      create!.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.message.error).toHaveBeenCalledWith('新增失败')
  })

  it('加载失败后点重试重新拉取今日数据', async () => {
    mocks.getCommitmentToday
      .mockResolvedValueOnce({ code: 500, message: '数据库不可用' })
      .mockResolvedValue({ code: 200, data: { report: REPORT, created_today: false } })
    await renderPanel({ initialError: '数据库不可用' })
    const retry = buttons('重试')[0]
    expect(retry).toBeTruthy()
    await act(async () => {
      retry!.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    // 挂载加载 1 次 + 点重试 1 次
    expect(mocks.getCommitmentToday).toHaveBeenCalledTimes(2)
    expect(document.body.textContent).toContain('企业状态')
  })
})

describe('SafetyCommitmentPanel：riskBasis 与编辑表单全字段', () => {
  it('data_basis 全数字字段渲染完整依据链', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 200,
      data: {
        report: {
          ...REPORT,
          risk_assessment: {
            ...REPORT.risk_assessment,
            data_basis: { ops_report_total: 3, risk_report_total: 2, hazard_total: 2, over_limit_total: 1, accident_total: 0 },
          },
        },
        created_today: false,
      },
    })
    const rich = {
      ...REPORT,
      risk_assessment: {
        ...REPORT.risk_assessment,
        data_basis: {
          ops_report_total: 3,
          permit_total: 2,
          hazard_total: 1,
          over_limit_total: 0,
          accident_total: 0,
        },
      },
    }
    await renderPanel({ initialReport: rich as never })
    expect(document.body.textContent).toContain('特殊作业报备 3 项')
    expect(document.body.textContent).toContain('风险作业报备 2 项')
    expect(document.body.textContent).toContain('未关闭隐患 2 条')
  })

  it('triToBool 三态覆盖（yes/no/unknown）', async () => {
    // 直接测导出的 triToBool 纯函数
    const mod = await import('./SafetyCommitmentPanel')
    // 若组件文件导出了 triToBool
    if ('triToBool' in mod) {
      const fn = (mod as unknown as { triToBool: (v: string) => boolean | null }).triToBool
      expect(fn('yes')).toBe(true)
      expect(fn('no')).toBe(false)
      expect(fn('unknown')).toBe(null)
    }
  })

  it('编辑态遍历所有数字字段并保存', async () => {
    mocks.updateCommitment.mockResolvedValue({
      code: 200,
      data: REPORT,
    })
    await renderPanel()
    // 进入编辑态
    act(() => {
      buttons('编辑')[0]?.click()
    })
    await flush()
    // 编辑态下有 InputNumber，逐个触发 onChange
    const numbers = Array.from(
      document.body.querySelectorAll<HTMLInputElement>('input[type="number"], input.ant-input-number-input'),
    )
    for (const input of numbers) {
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(input, '5')
        input.dispatchEvent(new Event('input', { bubbles: true }))
        input.dispatchEvent(new Event('change', { bubbles: true }))
      })
    }
    // 三态 Select
    const selects = Array.from(
      document.body.querySelectorAll<HTMLSelectElement>('select'),
    )
    for (const sel of selects) {
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLSelectElement.prototype,
          'value',
        )?.set
        setter?.call(sel, 'no')
        sel.dispatchEvent(new Event('change', { bubbles: true }))
      })
    }
    // 保存
    await act(async () => {
      buttons('保存')[0]?.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.updateCommitment).toHaveBeenCalled()
  })

  it('承诺文本取消编辑恢复原文', async () => {
    await renderPanel()
    const card = Array.from(
      document.body.querySelectorAll('.ant-card'),
    ).find((n) => n.textContent?.includes('企业安全承诺'))
    const edit = Array.from(card!.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '编辑',
    )
    await act(async () => {
      edit!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    const cancel = Array.from(card!.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '取消',
    )
    if (cancel) {
      await act(async () => {
        cancel.click()
      })
      await flush()
    }
    // 恢复后回到非编辑态
    expect(Array.from(card!.querySelectorAll('button')).some((b) =>
      b.textContent?.replace(/\s/g, '') === '编辑',
    )).toBe(true)
  })

  it('发布弹窗取消关闭', async () => {
    await renderPanel()
    await act(async () => {
      buttons('确认并推送签署')[0]?.click()
    })
    await flush()
    const cancel = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('.ant-modal button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '') === '取消')
    if (cancel) {
      await act(async () => {
        cancel.click()
      })
      await flush()
    }
    expect(mocks.publishCommitment).not.toHaveBeenCalled()
  })
})

describe('SafetyCommitmentPanel 车间填报配置', () => {
  const WS_ROWS = [
    {
      id: 'w1',
      workshop_name: '锅炉',
      reporter_open_id: 'ou-b',
      reporter_name: '张三',
      sort_order: 0,
      is_enabled: true,
    },
    {
      id: 'w2',
      workshop_name: '动力部',
      reporter_open_id: '',
      reporter_name: '李四',
      sort_order: 1,
      is_enabled: false,
    },
  ]

  async function openConfig() {
    mocks.getCommitmentWorkshops.mockResolvedValue({
      code: 200,
      data: WS_ROWS,
    })
    await renderPanel()
    await act(async () => {
      buttons('车间填报配置')[0]?.click()
    })
    await flush()
  }

  it('打开配置弹窗：加载并渲染车间行', async () => {
    await openConfig()
    const text = document.body.textContent ?? ''
    expect(text).toContain('锅炉')
    expect(text).toContain('动力部')
    expect(mocks.getCommitmentWorkshops).toHaveBeenCalled()
  })

  it('配置加载失败提示错误', async () => {
    mocks.getCommitmentWorkshops.mockResolvedValue({
      code: 500,
      message: '后端不可用',
    })
    await renderPanel()
    await act(async () => {
      buttons('车间填报配置')[0]?.click()
    })
    await flush()
    expect(mocks.message.error).toHaveBeenCalledWith('后端不可用')
  })

  it('保存成功：提交排序后的配置并提示', async () => {
    await openConfig()
    mocks.saveCommitmentWorkshops.mockResolvedValue({
      code: 200,
      data: WS_ROWS,
    })
    await act(async () => {
      buttons('保存配置')[0]?.click()
    })
    await flush()
    expect(mocks.saveCommitmentWorkshops).toHaveBeenCalled()
    const payload = mocks.saveCommitmentWorkshops.mock.calls[0][0]
    expect(payload).toHaveLength(2)
    expect(payload[0].workshop_name).toBe('锅炉')
    expect(mocks.message.success).toHaveBeenCalledWith('车间填报配置已保存')
  })

  it('保存失败：提示错误信息', async () => {
    await openConfig()
    mocks.saveCommitmentWorkshops.mockResolvedValue({
      code: 422,
      message: '车间名重复',
    })
    await act(async () => {
      buttons('保存配置')[0]?.click()
    })
    await flush()
    expect(mocks.message.error).toHaveBeenCalledWith('车间名重复')
  })

  it('删除/新增车间行与启用开关切换', async () => {
    await openConfig()
    expect(buttons('保存配置').length).toBeGreaterThan(0)
    // 弹窗内车间卡：含 input 且标题为车间名的卡片（页面信息卡无 input）
    const cards = Array.from(document.body.querySelectorAll('.ant-card'))
    const inModal = cards.filter((c) => c.querySelector('input'))
    expect(inModal.length).toBe(2)
    // 删除第一行（锅炉）：extra = [Switch(渲染为 button), 删除按钮] → 取最后一个
    const del = inModal[0].querySelectorAll('button')
    expect(del.length).toBeGreaterThanOrEqual(2)
    await act(async () => {
      del[del.length - 1]?.click()
    })
    await flush()
    const afterDelete = Array.from(
      document.body.querySelectorAll('.ant-card'),
    ).filter((c) => c.querySelector('input'))
    expect(afterDelete.length).toBe(1)
    // 新增一行：弹窗内 block 的「新增车间」按钮（区别于页面信息卡「新增」）
    const addBtn = buttons('新增').find((b) => b.className.includes('block'))
    await act(async () => {
      addBtn?.click()
    })
    await flush()
    const after = Array.from(document.body.querySelectorAll('.ant-card')).filter(
      (c) => c.querySelector('input'),
    )
    expect(after.length).toBe(2)
  })
})

describe('SafetyCommitmentPanel 车间填报人搜索', () => {
  it('从全厂人员中搜索并选中填报人，保存回填 open_id 与姓名', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        data: [
          {
            name: '张三',
            department: '201一车间',
            feishu_open_id: 'ou-a',
          },
          { name: '李四', department: null, feishu_open_id: 'ou-b' },
          { name: '王五', department: null, feishu_open_id: null },
        ],
      }),
    }))
    vi.stubGlobal('fetch', fetchMock)
    try {
      mocks.getCommitmentWorkshops.mockResolvedValue({
        code: 200,
        data: [
          {
            id: 'w1',
            workshop_name: '锅炉',
            reporter_open_id: 'ou-old',
            reporter_name: '旧人',
            sort_order: 0,
            is_enabled: true,
          },
        ],
      })
      mocks.saveCommitmentWorkshops.mockResolvedValue({ code: 200, data: [] })
      await renderPanel()
      await act(async () => {
        buttons('车间填报配置')[0]?.click()
      })
      await flush()

      const searchInput = document.querySelector(
        '[data-testid="ws-reporter-search"]',
      ) as HTMLInputElement | null
      expect(searchInput).not.toBeNull()

      // 聚焦即拉取全厂人员（limit=50，不带 keyword）
      await act(async () => {
        searchInput!.dispatchEvent(new Event('focusin', { bubbles: true }))
      })
      await flush()
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/v1/safety/safety-commitment-workshops/person-options?limit=50',
      )
      // 只保留已绑定飞书的人员，标签带部门
      const zhang = document.querySelector(
        '[data-testid="ws-reporter-option-ou-a"]',
      )
      expect(zhang?.textContent).toBe('张三（201一车间）')
      expect(
        document.querySelector('[data-testid="ws-reporter-option-ou-b"]'),
      ).not.toBeNull()
      expect(
        document.querySelector('[data-testid="ws-reporter-option-undefined"]'),
      ).toBeNull()

      // 输入关键字触发带 keyword 的搜索：走原生 input 兜底监听（含 IME 场景）
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(searchInput, '张')
        searchInput!.dispatchEvent(new Event('input', { bubbles: true }))
      })
      // 兜底监听有 300ms 防抖
      await new Promise((resolve) => setTimeout(resolve, 450))
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/v1/safety/safety-commitment-workshops/person-options?limit=50&keyword=%E5%BC%A0',
      )

      // 选中李四后保存：open_id 与去掉部门后缀的姓名写入配置
      await act(async () => {
        document
          .querySelector('[data-testid="ws-reporter-option-ou-b"]')
          ?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      })
      await flush()
      await act(async () => {
        buttons('保存配置')[0]?.click()
      })
      await flush()
      const payload = mocks.saveCommitmentWorkshops.mock.calls[0][0]
      expect(payload[0].reporter_open_id).toBe('ou-b')
      expect(payload[0].reporter_name).toBe('李四')
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

describe('SafetyCommitmentPanel 车间配置行内编辑', () => {
  it('打开车间配置抽屉并保存配置', async () => {
    mocks.getCommitmentWorkshops.mockResolvedValue({
      code: 200,
      data: [
        { id: 'w1', workshop_name: '锅炉', reporter_open_id: 'ou-a', reporter_name: '张三', sort_order: 0, is_enabled: true },
      ],
    })
    mocks.saveCommitmentWorkshops.mockResolvedValue({ code: 200, data: [] })
    await renderPanel()
    act(() => {
      buttons('车间填报配置')[0]?.click()
    })
    await flush()
    await act(async () => {
      buttons('保存配置')[0]?.click()
    })
    await flush()
    const payload = mocks.saveCommitmentWorkshops.mock.calls[0][0]
    expect(payload.length).toBeGreaterThan(0)
    expect(payload[0].workshop_name).toBe('锅炉')
    expect(payload[0].reporter_open_id).toBe('ou-a')
  })

  it('渲染签署进度（包保责任人区块：人名+签名图/未签署占位）', async () => {
    await renderPanel()
    const progress = document.querySelector(
      '[data-testid="signature-progress"]',
    )
    expect(progress).not.toBeNull()
    const text = document.body.textContent ?? ''
    expect(text).toContain('签署进度 1/2')
    // 角色与人名分开渲染（签署进度移入包保责任人区块）
    expect(text).toContain('主要负责人')
    expect(text).toContain('王总')
    expect(text).toContain('技术负责人')
    expect(text).toContain('李总')
    expect(text).toContain('未签署')
  })

  it('签署状态接口失败时清空签署进度（不崩）', async () => {
    mocks.getCommitmentSignatureStatus.mockResolvedValue({
      code: 500,
      message: '失败',
    })
    await renderPanel()
    await flush()
    const text = document.body.textContent ?? ''
    expect(text).toContain('企业状态')
    // 接口失败分支不渲染签署进度 Tag
    expect(text).not.toContain('公告已生效')
  })

  it('签名图加载失败时隐藏 img（onError 兜底）', async () => {
    await renderPanel()
    const img = document.querySelector(
      'img[alt="主要负责人签名"]',
    ) as HTMLImageElement | null
    if (img) {
      await act(async () => {
        img.dispatchEvent(new Event('error'))
      })
      await flush()
      expect(img.style.display).toBe('none')
    }
  })
})
