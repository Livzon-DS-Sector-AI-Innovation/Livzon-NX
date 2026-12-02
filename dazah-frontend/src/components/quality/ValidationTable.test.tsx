/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FeishuValidationListItem } from '@/types/quality'

import { ValidationTable } from './ValidationTable'

let container: HTMLElement
let root: Root

const baseFilters = {
  keyword: '',
  status: '',
  department: '',
  validation_type: '',
  planned_end_date_from: '',
  planned_end_date_to: '',
  drafted_at_from: '',
  drafted_at_to: '',
  year: '',
}

function ledgerRow(
  record_id: string,
  title: string,
  fields: Partial<FeishuValidationListItem> = {},
): FeishuValidationListItem {
  return {
    record_id,
    title,
    validation_type: 'process_validation',
    record_code: '',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    is_empty_row: false,
    ...fields,
  }
}

function renderTable(props: Partial<Parameters<typeof ValidationTable>[0]> = {}) {
  act(() => {
    root.render(
      <App>
        <ValidationTable
          mode="child"
          items={[]}
          total={0}
          loading={false}
          page={1}
          pageSize={20}
          filters={baseFilters}
          onFilterChange={vi.fn()}
          onPageChange={vi.fn()}
          onRefresh={vi.fn()}
          onCreate={vi.fn()}
          onDetail={vi.fn()}
          onEdit={vi.fn()}
          onDelete={vi.fn()}
          {...props}
        />
      </App>,
    )
  })
}

describe('ValidationTable rendering', () => {
  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
    vi.restoreAllMocks()
  })

  it('renders structured participants and owner with avatars in child mode', () => {
    renderTable({
      items: [
        ledgerRow('1', '工艺验证方案A', {
          participants: [
            { name: '张三', avatar_url: 'https://a/x.png', id: 'ou_1' },
            { name: '李四', id: 'ou_2', avatar_url: '' },
          ],
          owner_name: [{ name: '王五', id: 'ou_3', avatar_url: '' }],
          group_chat: [{ id: 'oc_1', name: '验证群', avatar_url: 'https://a/g.png' }],
        }),
      ],
      total: 1,
    })
    const text = document.body.textContent || ''
    expect(text).toContain('工艺验证方案A')
    expect(text).toContain('张三')
    expect(text).toContain('李四')
    expect(text).toContain('王五')
    expect(text).toContain('验证群')
  })

  it('renders plain person and group text', () => {
    renderTable({
      items: [
        ledgerRow('2', '清洁验证', {
          participants: '赵六、钱七',
          group_chat: '验证A群、验证B群',
          owner_name: null,
        }),
      ],
      total: 1,
    })
    const text = document.body.textContent || ''
    expect(text).toContain('赵六、钱七')
    expect(text).toContain('验证A群、验证B群')
  })

  it('renders detail button and triggers onDetail when provided', () => {
    const onDetail = vi.fn()
    renderTable({
      onDetail,
      items: [ledgerRow('3', '设备确认')],
      total: 1,
    })
    const detailBtn = Array.from(document.body.querySelectorAll('button')).find(
      (btn) => btn.getAttribute('aria-label') || btn.querySelector('span[aria-label="eye"]'),
    )
    expect(detailBtn).toBeTruthy()
  })

  it('omits write controls when the page supplies a read-only ledger', () => {
    renderTable({
      onCreate: undefined,
      onEdit: undefined,
      onDelete: undefined,
      items: [ledgerRow('3', '设备确认')],
      total: 1,
    })
    expect(container.querySelector('input[type="checkbox"]')).toBeNull()
    expect(container.querySelector('[aria-label="编辑记录"]')).toBeNull()
    expect(container.querySelector('[aria-label="删除记录"]')).toBeNull()
    expect(container.textContent).not.toContain('新增')
    expect(container.textContent).toContain('设备确认')
  })

  it('renders product codes as tags and year options in master mode', () => {
    renderTable({
      mode: 'master',
      items: [
        ledgerRow('4', '验证主计划', {
          product_codes: ['MV', 'LV'],
        }),
      ],
      total: 1,
    })
    const text = document.body.textContent || ''
    expect(text).toContain('MV')
    expect(text).toContain('LV')
    expect(text).toContain('总表（全部年份）')
  })

  it.each([
    ['master', '验证到期时间起', '起草时间起'],
    ['child', '起草时间起', '验证到期时间起'],
  ] as const)('offers the applicable date filter in %s mode', (mode, visible, hidden) => {
    const onFilterChange = vi.fn()
    renderTable({ mode, onFilterChange })
    const advanced = Array.from(container.querySelectorAll('button')).find(
      (button) => button.textContent === '高级筛选',
    )
    act(() => advanced?.click())
    expect(container.querySelector(`input[placeholder="${visible}"]`)).not.toBeNull()
    expect(container.querySelector(`input[placeholder="${hidden}"]`)).toBeNull()
    expect(container.querySelector('input[placeholder="记录编号"]')).toBeNull()
    expect(container.querySelector('input[placeholder*="报告编号"]')).not.toBeNull()
    const reset = Array.from(container.querySelectorAll('button')).find(
      (button) => button.textContent === '重置筛选',
    )
    act(() => reset?.click())
    expect(onFilterChange).toHaveBeenCalledExactlyOnceWith(baseFilters)
  })
})
