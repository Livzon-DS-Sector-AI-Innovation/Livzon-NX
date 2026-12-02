/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'

import { useAuthStore } from '@/stores/auth'
import HazardInspectionForm from './HazardInspectionForm'

afterEach(() => {
  useAuthStore.getState().clearUser()
  vi.unstubAllGlobals()
})

it('fills a new inspection from the workspace identity without requesting it again', async () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  try {
    await act(async () => root.render(<HazardInspectionForm loading={false} onSubmit={vi.fn()} onSaveDraft={vi.fn()} />))
    await act(async () => useAuthStore.getState().setUser({ id: 'inspector-1', name: '工作区检查员', department: 'EHS部' }))
    expect(container.textContent).toContain('工作区检查员 - EHS部')
    expect(fetchMock).not.toHaveBeenCalled()
  } finally {
    act(() => root.unmount())
    container.remove()
  }
})

it('keeps the saved inspector and department when the workspace identity is available', async () => {
  useAuthStore.getState().setUser({ id: 'inspector-1', name: '工作区检查员', department: 'EHS部' })
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  try {
    await act(async () => root.render(<HazardInspectionForm
      initialValues={{ discovered_by: 'draft-user', discovered_by_name: '草稿检查员', inspector_department: '环保工程中心' }}
      loading={false}
      onSubmit={vi.fn()}
      onSaveDraft={vi.fn()}
    />))
    expect(container.textContent).toContain('草稿检查员 - 环保工程中心')
    expect(container.textContent).not.toContain('工作区检查员')
  } finally {
    act(() => root.unmount())
    container.remove()
  }
})
