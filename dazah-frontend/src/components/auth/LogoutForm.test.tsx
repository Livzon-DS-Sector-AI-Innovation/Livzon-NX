/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it } from 'vitest'

import { LogoutForm } from './LogoutForm'

it('allows one native submit and restores the controls when the browser returns', () => {
  const host = document.createElement('div')
  const root = createRoot(host)
  try {
    act(() => root.render(<LogoutForm buttonClassName="logout" label="退出登录" />))
    const form = host.querySelector('form')!
    const button = host.querySelector('button')!
    const first = new Event('submit', { bubbles: true, cancelable: true })
    const second = new Event('submit', { bubbles: true, cancelable: true })
    act(() => { form.dispatchEvent(first); form.dispatchEvent(second) })

    expect(first.defaultPrevented).toBe(false)
    expect(second.defaultPrevented).toBe(true)
    expect(button.disabled).toBe(true)
    expect(button.textContent).toBe('退出中…')

    act(() => window.dispatchEvent(new Event('pageshow')))
    expect(button.disabled).toBe(false)
    expect(button.textContent).toBe('退出登录')
  } finally {
    act(() => root.unmount())
  }
})
