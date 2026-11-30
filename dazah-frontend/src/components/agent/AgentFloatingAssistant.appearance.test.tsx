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
    await act(async () => root.render(<AntdProvider><AgentFloatingAssistant /></AntdProvider>))
    await act(async () => setAppearance(mode))
    const conversation = host.querySelector<HTMLElement>('.agent-conversation-empty')
    const title = host.querySelector<HTMLElement>('.agent-welcome h3')
    const subtitle = host.querySelector<HTMLElement>('.agent-welcome p')
    const composer = host.querySelector<HTMLElement>('.agent-composer')
    const footer = host.querySelector<HTMLElement>('.agent-composer-footer')
    expect(conversation).toBeTruthy()
    expect(composer).toBeTruthy()
    const canvas = mode === 'dark' ? '#222225' : '#ffffff'
    const ink = mode === 'dark' ? '#eeedf1' : '#1a1a1a'
    expect(getComputedStyle(conversation!).backgroundColor).toBe(mode === 'dark' ? '#171719' : '#f6f5f4')
    expect(getComputedStyle(footer!).backgroundColor).toBe(canvas)
    expect(getComputedStyle(title!).color).toBe(ink)
    expect(getComputedStyle(subtitle!).color).toBe(mode === 'dark' ? '#bcb9c3' : '#5d5b54')
    expect(getComputedStyle(composer!).backgroundColor).toBe(mode === 'dark' ? '#2b2b30' : '#fafaf9')
  } finally {
    await act(async () => root.unmount())
    useAgentStore.getState().setOpen(false)
    stylesheet.remove()
    host.remove()
    window.localStorage.clear()
  }
})
