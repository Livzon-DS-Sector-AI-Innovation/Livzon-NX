/* @vitest-environment happy-dom */
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { useQueryClient } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import type { User } from '@/types/user'

vi.mock('@/components/agent/AgentEntryButton', () => ({ AgentEntryButton: () => createElement('button', null, '智能助手') }))
vi.mock('./FeedbackEntry', () => ({ FeedbackEntry: () => {
  const client = useQueryClient()
  return createElement('button', null, client ? '反馈已连接' : '缺少查询客户端')
} }))
import { ToolbarActions } from './ToolbarActions'

it('renders the assistant alongside feedback with its query provider', async () => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const user: User = { id: 'test-user', name: '测试用户', role: 'user', status: 'active', auth_source: 'local', grant_version: 1, page_permission_rollouts: {}, page_permissions: [] }
  try {
    await act(async () => root.render(createElement(ToolbarActions, { user })))
    expect([...host.querySelectorAll('button')].map(button => button.textContent)).toEqual(['反馈已连接', '智能助手'])
  } finally { await act(async () => root.unmount()); host.remove() }
})
