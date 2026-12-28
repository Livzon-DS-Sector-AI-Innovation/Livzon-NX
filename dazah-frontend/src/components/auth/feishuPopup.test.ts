/* @vitest-environment happy-dom */
import { afterEach, expect, it, vi } from 'vitest'
import { openFeishuPopup, reportFeishuPopup } from './feishuPopup'

class TestChannel {
  static latest: TestChannel
  onmessage?: (event: { data: unknown; origin: string }) => void
  close = vi.fn()
  postMessage = vi.fn()
  constructor(readonly name: string) {
    TestChannel.latest = this
  }
}

function setup() {
  vi.useFakeTimers()
  vi.stubGlobal('BroadcastChannel', TestChannel)
  const popup = {
    opener: window,
    sessionStorage: window.sessionStorage,
    location: { replace: vi.fn() },
    close: vi.fn(),
  }
  vi.stubGlobal(
    'open',
    vi.fn(() => popup),
  )
  const finish = vi.fn()
  const dispose = openFeishuPopup('/auth/login', finish)
  expect(dispose).toBeTypeOf('function')
  expect(popup.opener).toBeNull()
  expect(popup.location.replace).toHaveBeenCalledWith('/auth/login')
  return { popup, finish, dispose, channel: TestChannel.latest }
}

afterEach(() => {
  sessionStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('only accepts a known same-origin result once, without passing the destination or account', () => {
  const { finish, channel } = setup()
  const origin = location.origin
  channel.onmessage?.({ data: 'complete', origin: 'https://other.test' })
  channel.onmessage?.({ data: { next: '/settings' }, origin })
  expect(finish).not.toHaveBeenCalled()
  channel.onmessage?.({ data: 'complete', origin })
  channel.onmessage?.({ data: 'access_denied', origin })
  expect(finish).toHaveBeenCalledExactlyOnceWith('complete')
  expect(channel.close).toHaveBeenCalledOnce()
  expect(vi.getTimerCount()).toBe(0)
})

it('expires with the OAuth state and discards late callbacks', () => {
  const { finish, popup, channel } = setup()
  vi.advanceTimersByTime(299999)
  expect(finish).not.toHaveBeenCalled()
  vi.advanceTimersByTime(1)
  channel.onmessage?.({ data: 'complete', origin: location.origin })
  expect(finish).toHaveBeenCalledExactlyOnceWith('timeout')
  expect(popup.close).toHaveBeenCalledOnce()
})

it('cancels the pending authorization without accepting further signals', () => {
  const { dispose, finish, channel } = setup()
  dispose?.()
  channel.onmessage?.({ data: 'complete', origin: location.origin })
  vi.advanceTimersByTime(300000)
  expect(finish).not.toHaveBeenCalled()
})

it('consumes the popup marker once and never accepts an error query as success', () => {
  const { dispose, channel } = setup()
  vi.spyOn(window, 'close').mockImplementation(() => {})
  expect(reportFeishuPopup('complete')).toBe(true)
  expect(TestChannel.latest.name).toBe(channel.name)
  expect(TestChannel.latest.postMessage).toHaveBeenCalledExactlyOnceWith('callback_failed')
  expect(reportFeishuPopup()).toBe(false)
  dispose?.()
})
