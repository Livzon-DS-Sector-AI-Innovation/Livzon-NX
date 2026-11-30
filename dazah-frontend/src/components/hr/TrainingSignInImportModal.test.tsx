/* @vitest-environment happy-dom */
/**
 * 培训资料「导入参训名单」弹窗回归：解析结果展示、已在名单默认不勾、
 * 姓名可修正、确认只回传勾选人员，解析失败给出错误提示。
 */

import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({
  importTrainingRoster: vi.fn(),
}))
const ui = vi.hoisted(() => ({
  message: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

vi.mock('@/actions/hr', () => actions)

vi.mock('@ant-design/icons', () => {
  const stub = () => null
  return Object.fromEntries(
    ['InboxOutlined', 'UploadOutlined'].map((name) => [name, stub]),
  )
})

type Row = Record<string, unknown>

vi.mock('antd', async () => {
  const { createElement } = await import('react')
  const Button = ({
    children,
    disabled,
    onClick,
  }: {
    children?: ReactNode
    disabled?: boolean
    onClick?: () => void
  }) =>
    createElement(
      'button',
      { disabled: !!disabled, onClick, 'data-testid': 'btn' },
      children,
    )
  const Checkbox = ({
    checked,
    onChange,
    'aria-label': label,
  }: {
    checked?: boolean
    onChange?: (e: { target: { checked: boolean } }) => void
    'aria-label'?: string
  }) =>
    createElement('input', {
      type: 'checkbox',
      checked: !!checked,
      'aria-label': label || 'row-checkbox',
      onClick: () => onChange?.({ target: { checked: !checked } }),
    })
  const Input = ({
    value,
    onChange,
  }: {
    value?: string
    onChange?: (e: { target: { value: string } }) => void
  }) =>
    createElement('input', {
      value: value ?? '',
      onChange: (e: { target: { value: string } }) => onChange?.({ target: { value: e.target.value } }),
    })
  const Tag = ({ children, color }: { children?: ReactNode; color?: string }) =>
    createElement('span', { 'data-tag': color || 'default' }, children)
  const Upload = () => null
  Upload.Dragger = ({
    children,
    beforeUpload,
  }: {
    children?: ReactNode
    beforeUpload?: (file: File) => boolean
  }) =>
    createElement(
      'button',
      {
        'data-testid': 'upload-trigger',
        onClick: () => {
          if (beforeUpload) beforeUpload(new File([], '参训名单.xlsx'))
        },
      },
      children,
    )
  const Table = ({
    dataSource = [],
    columns,
    rowKey,
  }: {
    dataSource?: Row[]
    columns: Array<{
      title?: ReactNode
      dataIndex?: string
      render?: (value: unknown, record: Row) => ReactNode
    }>
    rowKey?: string | ((row: Row) => string)
  }) =>
    createElement(
      'div',
      null,
      createElement(
        'div',
        { 'data-testid': 'table-header' },
        columns.map((col, colIndex) =>
          createElement('span', { key: `h-${colIndex}` }, col.title),
        ),
      ),
      dataSource.map((row) =>
        createElement(
          'div',
          {
            key: typeof rowKey === 'function' ? rowKey(row) : String(row[rowKey ?? 'key']),
            'data-testid': 'roster-row',
          },
          columns.map((col, colIndex) =>
            createElement(
              'span',
              { key: colIndex, 'data-col': String(col.title ?? colIndex) },
              col.render
                ? col.render(row[col.dataIndex ?? ''], row)
                : String(row[col.dataIndex ?? ''] ?? ''),
            ),
          ),
        ),
      ),
    )
  return {
    App: { useApp: () => ({ message: ui.message }) },
    Button,
    Checkbox,
    Input,
    Modal: ({
      open,
      title,
      children,
      footer,
    }: {
      open?: boolean
      title?: ReactNode
      children?: ReactNode
      footer?: ReactNode[]
    }) =>
      open
        ? createElement(
            'div',
            { 'data-testid': 'roster-modal' },
            title,
            children,
            footer,
          )
        : null,
    Table,
    Tag,
    Upload,
  }
})

import TrainingSignInImportModal from './TrainingSignInImportModal'

const PARSE_RESPONSE = {
  code: 0,
  message: '识别出 3 名参训人员',
  data: {
    items: [
      {
        name: '张三丰',
        row: 2,
        source: 'rule',
        suggested_department: '201二车间',
        match_status: 'unique',
      },
      {
        name: '李四',
        row: 3,
        source: 'ai',
        suggested_department: '',
        match_status: 'none',
      },
      {
        name: '王五',
        row: 4,
        source: 'rule',
        suggested_department: '仓储部',
        match_status: 'file',
      },
    ],
    warnings: ['工作表「说明」未能识别姓名列'],
    ai_used: true,
  },
}

describe('TrainingSignInImportModal', () => {
  let root: Root
  let container: HTMLElement
  const onConfirm = vi.fn()
  const onClose = vi.fn()

  const renderModal = async (existingNames: string[] = []) => {
    await act(async () => {
      root.render(
        createElement(TrainingSignInImportModal, {
          open: true,
          existingNames,
          onClose,
          onConfirm,
        }),
      )
    })
  }

  const $ = (selector: string): HTMLElement[] =>
    Array.from(container.querySelectorAll(selector))

  // 受控 Input：需用原生 setter 赋值再派发 input 事件，React onChange 才会收到
  const setInputValue = (el: HTMLInputElement, value: string) => {
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      'value',
    )?.set
    setter?.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  }

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
    vi.clearAllMocks()
  })

  afterEach(async () => {
    await act(async () => {
      root.unmount()
    })
    container.remove()
  })

  it('解析后展示名单：档案部门预填、已在名单默认不勾、显示警告', async () => {
    actions.importTrainingRoster.mockResolvedValue({ ok: true, data: PARSE_RESPONSE })
    await renderModal(['王五'])
    await act(async () => {
      $('[data-testid="upload-trigger"]')[0].click()
    })

    const rows = $('[data-testid="roster-row"]')
    expect(rows).toHaveLength(3)

    const checkboxes = $('input[aria-label="row-checkbox"]') as HTMLInputElement[]
    expect(checkboxes.map((c) => c.checked)).toEqual([true, true, false]) // 王五已在名单

    const nameInputs = $('[data-col="姓名"] input') as HTMLInputElement[]
    expect(nameInputs.map((i) => i.value)).toEqual(['张三丰', '李四', '王五'])
    const deptInputs = $('[data-col="部门"] input') as HTMLInputElement[]
    expect(deptInputs.map((i) => i.value)).toEqual(['201二车间', '', '仓储部'])

    expect(container.textContent).toContain('档案匹配')
    expect(container.textContent).toContain('已在名单')
    expect(container.textContent).toContain('未能识别姓名列')
    expect(ui.message.success).toHaveBeenCalled()
  })

  it('确认只回传勾选人员，姓名与部门按输入修正，表头全选可整体切换', async () => {
    actions.importTrainingRoster.mockResolvedValue({ ok: true, data: PARSE_RESPONSE })
    await renderModal([])
    await act(async () => {
      $('[data-testid="upload-trigger"]')[0].click()
    })

    // 取消勾选李四，并把王五的部门改掉、张三丰姓名修正
    const checkboxes = $('input[aria-label="row-checkbox"]') as HTMLInputElement[]
    await act(async () => {
      checkboxes[1].click()
    })
    const deptInputs = $('[data-col="部门"] input') as HTMLInputElement[]
    await act(async () => {
      setInputValue(deptInputs[2], '202车间')
    })
    const nameInputs = $('[data-col="姓名"] input') as HTMLInputElement[]
    await act(async () => {
      setInputValue(nameInputs[0], '张三丰改')
    })

    const confirmButtons = $('[data-testid="btn"]').filter(
      (b) => b.textContent?.includes('确认导入'),
    )
    expect(confirmButtons[0].textContent).toContain('（2 人）')
    await act(async () => {
      confirmButtons[0].click()
    })

    expect(onConfirm).toHaveBeenCalledWith([
      { name: '张三丰改', department: '201二车间' },
      { name: '王五', department: '202车间' },
    ])
    expect(onClose).toHaveBeenCalled()
  })

  it('表头全选可整体取消与恢复，全取消时确认按钮禁用', async () => {
    actions.importTrainingRoster.mockResolvedValue({ ok: true, data: PARSE_RESPONSE })
    await renderModal([])
    await act(async () => {
      $('[data-testid="upload-trigger"]')[0].click()
    })

    const header = $('input[aria-label="全选参训人员"]') as HTMLInputElement[]
    expect(header).toHaveLength(1)

    // 整体取消：确认按钮禁用
    await act(async () => {
      header[0].click()
    })
    const checkboxesAfterOff = $('input[aria-label="row-checkbox"]') as HTMLInputElement[]
    expect(checkboxesAfterOff.every((c) => !c.checked)).toBe(true)
    const confirmBtn = $('[data-testid="btn"]').find((b) => b.textContent?.includes('确认导入'))
    expect((confirmBtn as HTMLButtonElement).disabled).toBe(true)

    // 整体恢复：全部勾选
    await act(async () => {
      header[0].click()
    })
    const checkboxesAfterOn = $('input[aria-label="row-checkbox"]') as HTMLInputElement[]
    expect(checkboxesAfterOn.every((c) => c.checked)).toBe(true)
  })

  it('解析结果为空时提示警告且不出名单', async () => {
    actions.importTrainingRoster.mockResolvedValue({
      ok: true,
      data: {
        code: 0,
        message: '未能识别出参训人员，请检查表格或改用手工录入',
        data: { items: [], warnings: ['工作表「说明」未能识别姓名列'], ai_used: false },
      },
    })
    await renderModal([])
    await act(async () => {
      $('[data-testid="upload-trigger"]')[0].click()
    })
    expect(ui.message.warning).toHaveBeenCalledWith('未能识别出参训人员，请检查表格或改用手工录入')
    expect($('[data-testid="roster-row"]')).toHaveLength(0)
    expect(container.textContent).toContain('未能识别姓名列')
  })

  it('解析失败提示错误且不渲染名单', async () => {
    actions.importTrainingRoster.mockResolvedValue({
      ok: false,
      message: '表格文件无法解析',
    })
    await renderModal([])
    await act(async () => {
      $('[data-testid="upload-trigger"]')[0].click()
    })
    expect(ui.message.error).toHaveBeenCalled()
    expect($('[data-testid="roster-row"]')).toHaveLength(0)
  })
})
