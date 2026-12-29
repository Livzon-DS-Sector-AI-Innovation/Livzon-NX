/* @vitest-environment happy-dom */
import { act, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Form } from 'antd'
import { expect, it, vi } from 'vitest'
import { ListFilters, ListSearch, ListToolbar } from './ListToolbar'
import { RemarkField } from './RemarkField'
import { EditDeleteActions } from './EditDeleteActions'

it('separates draft input from explicit search and preserves form binding', async () => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const change = vi.fn()
  const search = vi.fn()
  const save = vi.fn()
  function Search() {
    const [draft, setDraft] = useState('原值')
    return <ListSearch value={draft} placeholder="名称" onChange={value => {
      change(value)
      setDraft(value)
    }} onSearch={search} />
  }
  try {
    await act(async () => root.render(<>
      <ListToolbar>
        <Search />
      </ListToolbar>
      <ListFilters>状态</ListFilters>
      <Form initialValues={{ remark: '说明' }} onFinish={save}>
        <RemarkField rows={3} placeholder="备注内容" />
        <button type="submit">保存</button>
      </Form>
    </>))
    const input = host.querySelector('input')
    if (!input) throw new Error('缺少搜索输入')
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '新值')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(change).toHaveBeenCalledWith('新值')
    expect(search).not.toHaveBeenCalled()
    await act(async () => host.querySelector<HTMLButtonElement>('.ant-input-search-btn')?.click())
    expect(search).toHaveBeenCalledWith('新值')
    await act(async () => host.querySelector<HTMLElement>('.ant-input-clear-icon')?.click())
    expect(search).toHaveBeenLastCalledWith('')
    expect(input.value).toBe('')
    expect(host.querySelector('textarea')?.getAttribute('rows')).toBe('3')
    expect(host.querySelector('textarea')?.placeholder).toBe('备注内容')
    await act(async () => host.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    expect(save).toHaveBeenCalledWith({ remark: '说明' })
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})

it('preserves additional actions and only deletes on confirmation', async () => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const remove = vi.fn()
  try {
    await act(async () => root.render(
      <EditDeleteActions editDisabled onEdit={vi.fn()} deleteTitle="确认删除该条记录？" onDelete={remove}>
        <button>查看</button>
      </EditDeleteActions>
    ))
    const buttons = host.querySelectorAll('button')
    expect(buttons[0].textContent).toBe('查看')
    expect(buttons[1].disabled).toBe(true)
    await act(async () => buttons[2].click())
    expect(remove).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('确认删除该条记录？')
    await act(async () => document.querySelector<HTMLButtonElement>('.ant-popconfirm .ant-btn-primary')?.click())
    expect(remove).toHaveBeenCalledOnce()
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})
