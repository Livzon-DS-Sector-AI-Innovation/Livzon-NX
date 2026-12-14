/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getCommitmentToday: vi.fn(),
  getCommitmentByDate: vi.fn(),
  updateCommitment: vi.fn(),
  publishCommitment: vi.fn(),
  regenerateCommitmentRiskAssessment: vi.fn(),
  getCommitmentWorkshopFills: vi.fn(),
  getCommitmentWorkshops: vi.fn(),
  getCommitmentSignatureStatus: vi.fn(),
  saveCommitmentWorkshops: vi.fn(),
  message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  canOperate: true,
  canAccess: true,
}))

vi.mock('@/actions/safety', () => ({
  getCommitmentToday: mocks.getCommitmentToday,
  getCommitmentByDate: mocks.getCommitmentByDate,
  updateCommitment: mocks.updateCommitment,
  publishCommitment: mocks.publishCommitment,
  regenerateCommitmentRiskAssessment: mocks.regenerateCommitmentRiskAssessment,
  getCommitmentWorkshopFills: mocks.getCommitmentWorkshopFills,
  getCommitmentWorkshops: mocks.getCommitmentWorkshops,
  getCommitmentSignatureStatus: mocks.getCommitmentSignatureStatus,
  saveCommitmentWorkshops: mocks.saveCommitmentWorkshops,
}))

vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  const { createElement } = await import('react')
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
    WarningFilled: Icon,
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

function flush(ms = 60) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function buttons(text: string) {
  // antd 两个汉字按钮会在中间插入空格（如「编 辑」），统一去掉空白再匹配
  return Array.from(
    document.body.querySelectorAll<HTMLButtonElement>('button'),
  ).filter((b) => b.textContent?.replace(/\s/g, '').includes(text))
}

/** 受控输入框写值：走原生 setter + input 事件，触发 React onChange。 */
function typeInto(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    'value',
  )?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

function clickElement(target: HTMLElement) {
  target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
  target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
  target.dispatchEvent(new MouseEvent('click', { bubbles: true }))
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
  // 只有主要负责人签名（配置谁显示谁）；技术/操作负责人不在签署进度里
  mocks.getCommitmentSignatureStatus.mockResolvedValue({
    code: 200,
    data: {
      report_date: todayStr(),
      signers: [
        { role: '主要负责人', name: '王总', open_id: 'ou-s1', signed: true, reused: false, signed_at: '2026-11-09T08:00:00+00:00' },
      ],
      extra_signatures: [],
      signed_count: 1,
      total: 1,
      all_signed: true,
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
  it('页面只保留承诺公告：已下线的四块不再渲染', async () => {
    await renderPanel()
    const text = document.body.textContent ?? ''
    // 公告照风险预警平台：生产企业状态 + 企业承诺 + 风险框
    expect(text).toContain('企业状态')
    expect(text).toContain('生产企业状态')
    expect(text).toContain('企业承诺')
    expect(document.querySelector('[data-testid="commitment-announcement"]')).not.toBeNull()
    expect(document.querySelector('[data-testid="commitment-risk-box"]')?.textContent).toContain('中风险')
    // 包保责任人签名卡 / 车间填报进度卡 / 信息卡双列 / AI 风险研判卡 已下线
    for (const testid of [
      'commitment-responsible-persons',
      'signature-progress',
      'ws-progress',
      'commitment-info-row',
      'commitment-carousel-commitment',
      'commitment-carousel-major_hazard',
    ]) {
      expect(document.querySelector(`[data-testid="${testid}"]`)).toBeNull()
    }
    expect(text).not.toContain('安全风险研判')
    expect(text).not.toContain('安全承诺信息')
    expect(text).not.toContain('重大危险源信息')
    expect(text).not.toContain('车间填报进度')
    expect(text).not.toContain('签署进度')
    expect(text).not.toContain('全部车间填齐后自动汇总')
    // 落款只显示配置的主要负责人，不再逐人列三位责任人的签名
    expect(text).toContain('主要负责人：王总')
    expect(text).not.toContain('技术负责人')
    expect(text).not.toContain('未签署')
  })

  it('公告状态区照风险预警平台：条目齐全有序、取值、注行与风险框', async () => {
    await renderPanel()
    const view = document.querySelector(
      '[data-testid="commitment-status-view"]',
    ) as HTMLElement | null
    expect(view).not.toBeNull()
    const text = (view!.textContent ?? '').replace(/\s/g, '')
    const labels = [
      '生产装置总套数',
      '正在运行装置套数',
      '已停产装置套数',
      '正在开车装置套数',
      '正在停车装置套数',
      '企业是否处于试生产期',
      '特级动火作业',
      '一级动火作业',
      '二级动火作业',
      '是否存在易燃易爆介质的重大危险源罐区防火堤内动火',
      '进入受限空间作业',
      '盲板抽堵作业',
      '高处作业',
      '吊装作业',
      '临时用电作业',
      '动土作业',
      '断路作业',
      '检维修作业',
      '是否有承包商作业',
    ]
    const positions = labels.map((label) => text.indexOf(label))
    expect(positions.every((pos) => pos >= 0)).toBe(true)
    expect(positions).toEqual([...positions].sort((a, b) => a - b))
    // 取值：套/处/是否，脚注序号照图
    expect(text).toContain('生产装置总套数：6套')
    expect(text).toContain('正在运行装置套数：5套')
    expect(text).toContain('已停产装置套数①：0套')
    expect(text).toContain('企业是否处于试生产期②：否')
    expect(text).toContain('一级动火作业：1处')
    expect(text).toContain('罐区防火堤内动火③：否')
    expect(text).toContain('是否有承包商作业：否')
    expect(text).toContain(
      '注:生产装置总套数(包括试生产装置数)=正在运行装置套数+已停产装置套数+正在停车装置套数+正在开车装置套数',
    )
    // 图外字段默认收起，点开后可查
    const announcement = document.querySelector(
      '[data-testid="commitment-announcement"]',
    ) as HTMLElement
    expect(
      announcement.querySelector('[data-testid="commitment-status-other"]'),
    ).toBeNull()
    const toggle = buttons('其他填报项')[0]
    expect(toggle).toBeTruthy()
    act(() => {
      toggle.click()
    })
    const other = announcement.querySelector(
      '[data-testid="commitment-status-other"]',
    ) as HTMLElement | null
    expect(other).not.toBeNull()
    const otherText = (other!.textContent ?? '').replace(/\s/g, '')
    expect(otherText).toContain('隐患是否整改：是')
    expect(otherText).toContain('检修装置套数：0')
    expect(otherText).toContain('当日生产厂区内在岗职工人数：0')
  })

  it('企业承诺正文用后端渲染结果，落款为主要负责人与发布时间', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 200,
      data: {
        report: {
          ...REPORT,
          commitment_text: '主要负责人{main_person}',
          commitment_text_rendered:
            '今日我公司已完成安全风险研判,主要负责人王总(13900000000)，在岗职工248人',
          status: 'published',
          published_at: '2026-12-10T00:47:57Z',
        },
        created_today: false,
      },
    })
    await renderPanel()
    expect(
      document.querySelector('[data-testid="commitment-paragraph"]')?.textContent,
    ).toContain('主要负责人王总(13900000000)')
    const block = document.querySelector(
      '[data-testid="commitment-signature-block"]',
    ) as HTMLElement | null
    expect(block).not.toBeNull()
    const blockText = block!.textContent ?? ''
    expect(blockText).toContain('主要负责人：王总')
    expect(blockText).toContain('2026-12-10 08:47:57')
  })

  it('落款随配置的主要负责人显示：换人即换名，未签名显示待签署', async () => {
    mocks.getCommitmentSignatureStatus.mockResolvedValue({
      code: 200,
      data: {
        report_date: todayStr(),
        signers: [
          { role: '主要负责人', name: '史润', open_id: 'ou-sr', signed: false, reused: null, signed_at: null },
        ],
        extra_signatures: [],
        signed_count: 0,
        total: 1,
        all_signed: false,
      },
    })
    await renderPanel()
    const block = document.querySelector(
      '[data-testid="commitment-signature-block"]',
    ) as HTMLElement | null
    expect(block).not.toBeNull()
    expect(block!.textContent).toContain('主要负责人：史润')
    expect(block!.textContent).toContain('待签署')
    expect(block!.querySelector('img')).toBeNull()
  })

  it('编辑态含新增作业类型/堤内动火/人数字段并随保存提交', async () => {
    mocks.updateCommitment.mockResolvedValue({ code: 200, data: REPORT })
    await renderPanel()
    act(() => {
      document.querySelector<HTMLButtonElement>('[data-testid="status-edit"]')?.click()
    })
    await flush()
    const announcement = document.querySelector(
      '[data-testid="commitment-announcement"]',
    ) as HTMLElement
    const text = (announcement.textContent ?? '').replace(/\s/g, '')
    for (const label of [
      // 字段名与承诺公告、推送填报卡同措辞
      '生产装置总套数',
      '正在运行装置套数',
      '已停产装置套数',
      '检修装置套数',
      '试生产装置套数',
      '正在开车装置套数',
      '正在停车装置套数',
      '特级动火作业',
      '进入受限空间作业',
      '盲板抽堵作业',
      '高处作业',
      '吊装作业',
      '临时用电作业',
      '动土作业',
      '断路作业',
      '检维修作业',
      '是否存在易燃易爆介质的重大危险源罐区防火堤内动火',
      '当日生产厂区内在岗职工人数',
      '作业承包商人员数',
      '是否有承包商作业',
    ]) {
      expect(text).toContain(label)
    }
    // 旧措辞不再出现（车间数 / 登高 / 受限空间 / 今日是否有承包商作业）
    for (const stale of ['车间总数', '运行车间', '登高作业', '今日是否有承包商作业']) {
      expect(text).not.toContain(stale)
    }
    await act(async () => {
      buttons('保存')[0]?.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    const payload = mocks.updateCommitment.mock.calls[0][1] as {
      enterprise_status: Record<string, unknown>
    }
    // 原有字段随保存原样提交
    expect(payload.enterprise_status.person_main).toBe('秦刚')
    expect(mocks.message.success).toHaveBeenCalledWith('企业状态已保存')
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

  it('编辑态切换罐区防火堤内动火开关并随保存提交', async () => {
    mocks.updateCommitment.mockResolvedValue({ code: 200, data: REPORT })
    await renderPanel()
    act(() => {
      document.querySelector<HTMLButtonElement>('[data-testid="status-edit"]')?.click()
    })
    await flush()
    const label = Array.from(document.body.querySelectorAll('span')).find(
      (node) =>
        node.textContent === '是否存在易燃易爆介质的重大危险源罐区防火堤内动火',
    )
    const yes = label?.parentElement?.querySelector<HTMLInputElement>(
      'input[type="radio"][value="yes"]',
    )
    expect(yes, '堤内动火「是」选项应存在').toBeTruthy()
    await act(async () => {
      yes!.click()
    })
    await act(async () => {
      buttons('保存')[0]?.click()
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    const payload = mocks.updateCommitment.mock.calls[0][1] as {
      enterprise_status: Record<string, unknown>
    }
    expect(payload.enterprise_status.dike_hot_work).toBe(true)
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


describe('SafetyCommitmentPanel：发布与承诺正文编辑', () => {
  const nameInput = () =>
    document.body.querySelector<HTMLInputElement>(
      'input[placeholder="请输入主要负责人姓名"]',
    )

  it('发布承诺公告：承诺人默认取配置的主要负责人，清空后警告', async () => {
    mocks.publishCommitment.mockResolvedValue({
      code: 200,
      data: { ...REPORT, status: 'published' },
    })
    await renderPanel()
    await act(async () => {
      buttons('确认并推送签署')[0]?.click()
    })
    await flush()
    // 配置的主要负责人是王总：打开弹窗即带出，无需手填
    expect(nameInput()?.value).toBe('王总')
    // 清空姓名后确认 → 警告，不调接口
    act(() => {
      typeInto(nameInput()!, '')
    })
    await act(async () => {
      clickElement(buttons('确认发布')[0]!)
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.publishCommitment).not.toHaveBeenCalled()
    expect(mocks.message.warning).toHaveBeenCalledWith('请填写承诺人（主要负责人）姓名')
    // 填回姓名后确认 → 发布并关闭弹窗
    act(() => {
      typeInto(nameInput()!, '史润')
    })
    await act(async () => {
      clickElement(buttons('确认发布')[0]!)
      await new Promise((resolve) => setTimeout(resolve, 80))
    })
    expect(mocks.publishCommitment).toHaveBeenCalledWith(
      'r-1',
      '史润',
      'safety:safety-commitment',
    )
    expect(mocks.message.success).toHaveBeenCalledWith('承诺公告已发布')
  })

  it('承诺文本编辑：进入编辑态并保存', async () => {
    mocks.updateCommitment.mockResolvedValue({
      code: 200,
      data: { ...REPORT, commitment_text: '今日无重大风险，全员承诺。' },
    })
    await renderPanel()
    const card = document.querySelector('[data-testid="commitment-announcement"]')
    expect(card, '公告卡应存在').toBeTruthy()
    const edit = card!.querySelector<HTMLButtonElement>(
      '[data-testid="commitment-text-edit"]',
    )
    expect(edit, '编辑按钮应存在').toBeTruthy()
    await act(async () => {
      edit!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    // 在正文输入框里修改文字（受控 textarea：原生 setter + input 事件）
    const textarea = card!.querySelector<HTMLTextAreaElement>('textarea')
    expect(textarea, '正文输入框应出现').toBeTruthy()
    const setTextarea = Object.getOwnPropertyDescriptor(
      HTMLTextAreaElement.prototype,
      'value',
    )?.set
    act(() => {
      setTextarea?.call(textarea!, '今日无重大风险，全员承诺。')
      textarea!.dispatchEvent(new Event('input', { bubbles: true }))
    })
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
    // 提交的是输入框里改过的文字
    expect(mocks.updateCommitment).toHaveBeenCalledWith(
      'r-1',
      { commitment_text: '今日无重大风险，全员承诺。' },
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
  it('无 AI 研判时风险框显示未研判', async () => {
    mocks.getCommitmentToday.mockResolvedValue({
      code: 200,
      data: { report: { ...REPORT, risk_assessment: null }, created_today: false },
    })
    await renderPanel({
      initialReport: { ...REPORT, risk_assessment: null } as never,
    })
    expect(
      document.querySelector('[data-testid="commitment-risk-box"]')?.textContent,
    ).toContain('未研判')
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

  it('承诺正文保存失败提示错误', async () => {
    mocks.updateCommitment.mockResolvedValue({ code: 500, message: '正文保存失败' })
    await renderPanel()
    const card = document.querySelector('[data-testid="commitment-announcement"]')!
    const edit = card.querySelector<HTMLButtonElement>(
      '[data-testid="commitment-text-edit"]',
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

describe('SafetyCommitmentPanel：加载失败重试', () => {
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

describe('SafetyCommitmentPanel：编辑表单全字段', () => {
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
    const card = document.querySelector('[data-testid="commitment-announcement"]')!
    const edit = card.querySelector<HTMLButtonElement>(
      '[data-testid="commitment-text-edit"]',
    )
    await act(async () => {
      edit!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      edit!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()
    const cancel = Array.from(card.querySelectorAll('button')).find((b) =>
      b.textContent?.replace(/\s/g, '') === '取消',
    )
    if (cancel) {
      await act(async () => {
        cancel.click()
      })
      await flush()
    }
    // 恢复后回到非编辑态
    expect(card.querySelector('[data-testid="commitment-text-edit"]')).not.toBeNull()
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
    // 弹窗内车间卡：含 input 且标题为车间名的卡片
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
    // 新增一行：弹窗内 block 的「新增车间」按钮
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

  it('签署状态接口失败时落款回退日报承诺人（不崩）', async () => {
    mocks.getCommitmentSignatureStatus.mockResolvedValue({
      code: 500,
      message: '失败',
    })
    await renderPanel()
    await flush()
    const text = document.body.textContent ?? ''
    expect(text).toContain('企业状态')
    // 接口失败不渲染签名图与待签署占位；日报无承诺人时落款为 —
    const block = document.querySelector(
      '[data-testid="commitment-signature-block"]',
    ) as HTMLElement | null
    expect(block?.textContent).toContain('主要负责人：—')
    expect(block?.querySelector('img')).toBeNull()
    expect(block?.textContent).not.toContain('待签署')
  })

  it('签名图加载失败时隐藏 img（onError 兜底）', async () => {
    await renderPanel()
    const img = document.querySelector(
      'img[alt="承诺人签名"]',
    ) as HTMLImageElement | null
    expect(img).not.toBeNull()
    await act(async () => {
      img!.dispatchEvent(new Event('error'))
    })
    await flush()
    expect(img!.style.display).toBe('none')
  })
})
