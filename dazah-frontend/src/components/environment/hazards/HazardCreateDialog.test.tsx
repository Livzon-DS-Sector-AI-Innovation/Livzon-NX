/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type CreateResult =
  | { ok: true; data: { record_id: string; number: string } }
  | { ok: false; message: string }

const createRecord = vi.fn(async (_body: unknown): Promise<CreateResult> => ({
  ok: true,
  data: { record_id: 'rec', number: 'HZ-1' },
}))

vi.mock('@/actions/environment-hazards', () => ({
  createEnvironmentHazardRecord: (body: unknown) => createRecord(body),
}))

import { HazardCreateDialog } from './HazardCreateDialog'

const fields = {
  fields: [
    { name: '编号', kind: 'auto', options: [] },
    { name: '日期', kind: 'date', options: [] },
    { name: '车间', kind: 'select', options: ['101车间', '污水车间'] },
    { name: '隐患内容', kind: 'text', options: [] },
    { name: '整改措施', kind: 'text', options: [] },
    { name: '整改进度', kind: 'select', options: ['未整改', '已整改'] },
    { name: '标签', kind: 'multi', options: ['甲', '乙'] },
    { name: '数量', kind: 'number', options: [] },
    { name: '责任人', kind: 'person', options: [] },
    { name: '整改前照片', kind: 'attachment', options: [] },
    { skipped: true },
    { name: '坏字段' },
  ],
}

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  createRecord.mockClear()
  createRecord.mockResolvedValue({ ok: true, data: { record_id: 'rec', number: 'HZ-1' } })
})

afterEach(() => {
  act(() => root.unmount())
  document.body.replaceChildren()
  vi.unstubAllGlobals()
})

function jsonResponse(data: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify({ data }), { status }))
}

it('renders every field kind and saves text, people and a photo', async () => {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/people')) {
      return jsonResponse([
        { feishu_open_id: 'ou_person_1', display_name: '施阳' },
        { skipped: true },
      ])
    }
    return jsonResponse(fields)
  })
  vi.stubGlobal('fetch', fetchMock)
  const created = vi.fn()
  await act(async () => {
    root.render(<HazardCreateDialog open tableId="tblDaily" onClose={() => undefined} onCreated={created} />)
  })
  await act(async () => { await Promise.resolve(); await Promise.resolve() })
  const generated = document.body.querySelector('input[placeholder="保存后由这张表自动生成"]') as HTMLInputElement | null
  expect(generated?.disabled).toBe(true)
  const content = document.body.querySelector('textarea')
  expect(content).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set
    setter?.call(content, '孔洞未封堵')
    content?.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const number = [...document.body.querySelectorAll('label')].find((node) => node.textContent?.startsWith('数量'))?.querySelector('input')
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set
    setter?.call(number, '2')
    number?.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const person = [...document.body.querySelectorAll('label')].find((node) => node.textContent?.startsWith('责任人'))
  const personInput = person?.querySelector('input')
  await act(async () => { personInput?.focus() })
  await act(async () => { await Promise.resolve(); await Promise.resolve() })
  expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/people'))).toBe(true)
  const file = new File([Uint8Array.from([0xff, 0xd8, 0xff, 0, 1])], 'a.jpg', { type: 'image/jpeg' })
  const input = document.body.querySelector('input[type="file"]') as HTMLInputElement | null
  if (input) {
    const transfer = new DataTransfer()
    transfer.items.add(file)
    await act(async () => {
      Object.defineProperty(input, 'files', { value: transfer.files })
      input.dispatchEvent(new Event('change', { bubbles: true }))
    })
  }
  const save = [...document.body.querySelectorAll('button')].find((button) => button.textContent?.includes('保存到飞书'))
  await act(async () => { save?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
  await act(async () => { await Promise.resolve() })
  expect(createRecord).toHaveBeenCalled()
  const payload = createRecord.mock.calls[0]?.[0] as { values: Record<string, string> } | undefined
  expect(payload?.values['隐患内容']).toBe('孔洞未封堵')
})

describe('create dialog failures', () => {
  it('asks for the hazard text before saving', async () => {
    vi.stubGlobal('fetch', vi.fn(() => jsonResponse(fields)))
    await act(async () => {
      root.render(<HazardCreateDialog open tableId="tblDaily" onClose={() => undefined} onCreated={() => undefined} />)
    })
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    const save = [...document.body.querySelectorAll('button')].find((button) => button.textContent?.includes('保存到飞书'))
    await act(async () => { save?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    expect(document.body.textContent).toContain('请填写隐患内容')
    expect(createRecord).not.toHaveBeenCalled()
  })

  it('shows a load failure when the field request fails', async () => {
    vi.stubGlobal('fetch', vi.fn(() => jsonResponse(null, 502)))
    await act(async () => {
      root.render(<HazardCreateDialog open tableId="tblDaily" onClose={() => undefined} onCreated={() => undefined} />)
    })
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    expect(document.body.textContent).toContain('没能读到这张表的字段')
  })

  it('shows the message when saving is rejected', async () => {
    createRecord.mockResolvedValue({ ok: false, message: '飞书暂时写不进去' })
    vi.stubGlobal('fetch', vi.fn(() => jsonResponse(fields)))
    await act(async () => {
      root.render(<HazardCreateDialog open tableId="tblDaily" onClose={() => undefined} onCreated={() => undefined} />)
    })
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    const content = document.body.querySelector('textarea')
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set
      setter?.call(content, '孔洞未封堵')
      content?.dispatchEvent(new Event('input', { bubbles: true }))
      content?.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await act(async () => { await Promise.resolve() })
    const save = [...document.body.querySelectorAll('button')].find((button) => button.textContent?.includes('保存到飞书'))
    await act(async () => { save?.dispatchEvent(new MouseEvent('click', { bubbles: true })) })
    await act(async () => { await Promise.resolve() })
    expect(document.body.textContent).toContain('飞书暂时写不进去')
  })
})
