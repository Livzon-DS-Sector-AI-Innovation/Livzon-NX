/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'

import FATraceButton from './FATraceButton'

describe('FATraceButton', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(setProductionAdminForTest)

  afterEach(() => {
    act(() => root.unmount())
    clearProductionAuthForTest()
    container?.remove()
    vi.clearAllMocks()
  })

  it('renders FA trace button control', () => {
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
    act(() => {
      root.render(<App><FATraceButton initialModule="fermentation" /></App>)
    })
    expect(Array.from(container.querySelectorAll('button')).map((b) => b.title || '').join(' ')).toContain('批次追溯')
  })
})
