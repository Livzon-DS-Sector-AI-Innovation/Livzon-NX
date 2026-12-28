/* @vitest-environment happy-dom */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it } from 'vitest'
import { AntdProvider } from '../AntdProvider'
import { AgentFloatingAssistant } from './AgentFloatingAssistant'
import { useAgentStore } from '@/stores/agent'
import { setAppearance } from '@/lib/useAppearance'

it.each(['light', 'dark'] as const)('counts Unicode input in %s mode', async (mode) => {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  useAgentStore.getState().startNewConversation()
  useAgentStore.getState().setOpen(true)
  try {
    await act(async () => root.render(<AntdProvider><AgentFloatingAssistant /></AntdProvider>))
    await act(async () => setAppearance(mode))
    await act(async () => useAgentStore.getState().setDraft("😀".repeat(8000)))
    expect(host.textContent).not.toContain("已超出")
    await act(async () => useAgentStore.getState().setDraft("😀".repeat(8001)))
    expect(host.textContent).toContain("已超出 1 个字符")
  } finally {
    await act(async () => root.unmount())
    useAgentStore.getState().setOpen(false)
    host.remove()
    window.localStorage.clear()
  }
})

it.each(['light', 'dark'] as const)('keeps %s welcome and composer on matching theme surfaces', async (mode) => {
  const stylesheet = document.createElement('style')
  stylesheet.textContent = readFileSync(resolve('src/app/globals.css'), 'utf8')
    .replace(/^@import.*$/gm, '')
  document.head.append(stylesheet)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  useAgentStore.getState().startNewConversation()
  useAgentStore.getState().setOpen(true)
  try {
    await act(async () => setAppearance(mode))
    await act(async () => root.render(<AntdProvider><AgentFloatingAssistant /></AntdProvider>))
    const conversation = host.querySelector<HTMLElement>('.agent-conversation-empty')
    const title = host.querySelector<HTMLElement>('.agent-welcome h3')
    const composer = host.querySelector<HTMLElement>('.agent-composer')
    const footer = host.querySelector<HTMLElement>('.agent-composer-footer')
    const suggestion = host.querySelector<HTMLElement>('.agent-suggestions button')
    const actions = host.querySelectorAll('.agent-conversation-actions button')
    expect(Array.from(actions, (button) => button.textContent)).toEqual(['新对话', '历史会话'])
    expect(host.querySelector('[aria-label="梳理我的待办"]')).toBeNull()
    expect(host.querySelector('.agent-window-actions')?.querySelectorAll('button')).toHaveLength(1)
    expect(host.querySelector('.agent-window-actions button')?.getAttribute('aria-label')).toBe('收起助手')
    expect(conversation).toBeTruthy()
    expect(composer).toBeTruthy()
    const panel = host.querySelector<HTMLElement>('.agent-floating-assistant')!
    const ink = mode === 'dark' ? '#f4f2f7' : '#292632'
    expect(getComputedStyle(conversation!).backgroundColor).toBe('transparent')
    expect(getComputedStyle(footer!).backgroundColor).toBe(getComputedStyle(conversation!).backgroundColor)
    expect(getComputedStyle(title!).color).toBe(ink)
    expect(getComputedStyle(suggestion!).color).toBe(ink)
    expect(host.querySelectorAll('.agent-suggestions button')).toHaveLength(4)
    expect(getComputedStyle(panel).borderRadius).toBe('26px')
    expect(panel.querySelector(':scope > span[aria-hidden="true"]')).toBeNull()
    expect(getComputedStyle(panel).getPropertyValue('backdrop-filter')).toContain('blur(')
    expect(getComputedStyle(composer!).borderRadius).toBe('20px')
    expect(getComputedStyle(panel).boxShadow).toContain(mode === 'dark' ? '19%' : '85%')
  } finally {
    await act(async () => root.unmount())
    useAgentStore.getState().setOpen(false)
    stylesheet.remove()
    host.remove()
    window.localStorage.clear()
  }
})
