/* @vitest-environment happy-dom */

import { App, ConfigProvider, theme } from 'antd'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { updateOffboardingRecord } from '@/actions/hr'
import type { OffboardingRecord } from '@/types/hr'
import OffboardingForm from './OffboardingForm'

vi.mock('@/actions/hr', () => ({
  createOffboardingRecord: vi.fn(),
  updateOffboardingRecord: vi.fn(),
}))
vi.mock('@/lib/api/hr', () => ({ fetchEmployees: vi.fn().mockResolvedValue({ data: [] }) }))

let root: Root | undefined
let container: HTMLElement | undefined

afterEach(async () => {
  await act(async () => root?.unmount())
  container?.remove()
  vi.clearAllMocks()
})

it.each(['light', 'dark'])('submits edited values and preserves failed edits in %s mode', async (appearance) => {
  const record: OffboardingRecord = {
    id: 'departure-example',
    employee_id: 'employee-example',
    employee_number: '1001',
    name: '测试员工',
    offboarding_date: '2026-11-01',
    offboarding_type: '辞职',
    reason: '已有原因',
    notes: '已有备注',
    age: 30,
  }
  const update = vi.mocked(updateOffboardingRecord)
  update.mockRejectedValueOnce(new Error('保存失败')).mockResolvedValueOnce(undefined)
  const onSuccess = vi.fn()
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  await act(async () => root?.render(
    <ConfigProvider theme={{ algorithm: appearance === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm }}>
      <App><OffboardingForm open record={record} onClose={vi.fn()} onSuccess={onSuccess} /></App>
    </ConfigProvider>,
  ))

  const reason = document.querySelector<HTMLTextAreaElement>('textarea[placeholder="请输入离职原因"]')
  const notes = document.querySelector<HTMLTextAreaElement>('textarea[placeholder="请输入备注"]')
  const save = Array.from(document.querySelectorAll('button')).find((button) => (
    button.textContent?.replace(/\s/g, '') === '保存'
  ))
  if (!reason || !notes || !save) throw new Error('Offboarding editor did not render')
  async function typeInto(field: HTMLTextAreaElement, value: string) {
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set?.call(field, value)
      field.dispatchEvent(new Event('input', { bubbles: true }))
    })
  }

  await typeInto(reason, '临时更改')
  await typeInto(reason, record.reason ?? '')
  await typeInto(notes, '本次备注')
  await act(async () => save.click())
  expect(update).toHaveBeenNthCalledWith(1, record.id, { notes: '本次备注' })
  expect(notes.value).toBe('本次备注')
  expect(onSuccess).not.toHaveBeenCalled()

  await act(async () => save.click())
  expect(update).toHaveBeenNthCalledWith(2, record.id, { notes: '本次备注' })
  expect(onSuccess).toHaveBeenCalledOnce()
})
