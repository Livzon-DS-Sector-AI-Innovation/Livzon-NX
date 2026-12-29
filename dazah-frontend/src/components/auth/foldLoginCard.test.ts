/* @vitest-environment happy-dom */
import { expect, it, vi } from 'vitest'
import { foldLoginCard } from './foldLoginCard'
import s from './AuthLayout.module.css'

it.each([true, false])('lands on the account avatar or the lower left when hidden (visible=%s)', (visible) => {
  const host = document.createElement('div')
  host.innerHTML = `<section class="${s.login}"><div class="${s.anchor}"><div class="${s.sheet}"></div></div></section>`
  const anchor = host.querySelector('div')!
  const sheet = anchor.querySelector('div')!
  sheet.getBoundingClientRect = () => new DOMRect(400, 200, 400, 300)
  const animate = vi.fn<(frames: Keyframe[]) => { cancel: () => void }>(() => ({ cancel: vi.fn() }))
  Object.defineProperty(anchor, 'animate', { value: animate })
  Object.defineProperty(sheet, 'animate', { value: vi.fn(() => ({ cancel: vi.fn() })) })
  const avatar = document.createElement('span')
  const profile = document.createElement('div')
  profile.dataset.navigationProfile = ''
  avatar.className = 'ant-avatar'
  profile.append(avatar)
  avatar.getBoundingClientRect = () => visible ? new DOMRect(28, 690, 28, 28) : new DOMRect()
  document.body.append(profile)
  try {
    const cleanup = foldLoginCard(host)
    const x = visible ? 42 : 32
    const y = visible ? 704 : innerHeight - 32
    expect(animate.mock.calls[0][0].at(-1)?.transform).toBe(`translate3d(${x - 600}px,${y - 350}px,0)`)
    cleanup?.()
  } finally {
    profile.remove()
  }
})

it.each([false, true])('holds the faded layers until the flight ends (reverse=%s)', (reverse) => {
  const host = document.createElement('div')
  host.innerHTML = `<section class="${s.login}">
    <div class="${s.scenery}"><div class="${s.land}"></div></div>
    <div class="${s.anchor}"><div class="${s.sheet}">
      <div class="${s.content}"><span class="${reverse ? s.image : s.emblem}"></span></div>
    </div></div>
  </section>`
  const surface = host.querySelector('section')!
  const sheet = host.querySelector<HTMLElement>('.' + s.sheet)!
  const emblem = host.querySelector('span')!
  Object.defineProperty(emblem, 'offsetWidth', { value: 72 })
  sheet.getBoundingClientRect = () => new DOMRect(900, 320, 420, 400)
  const cancel = vi.fn()
  const frames = new Map<Element, Keyframe[]>()
  for (const node of host.querySelectorAll('*')) {
    Object.defineProperty(node, 'animate', {
      value: (keys: Keyframe[], options: KeyframeAnimationOptions) => {
        expect(options.duration).toBe(1200)
        expect(options.direction).toBe(reverse ? 'reverse' : 'normal')
        frames.set(node, keys)
        return { cancel }
      },
    })
  }
  // The detached copy used for the floating emblem also needs the animation API.
  const copy = document.createElement('span')
  Object.defineProperty(copy, 'animate', { value: () => ({ cancel }) })
  vi.spyOn(emblem, 'cloneNode').mockReturnValue(copy)
  const profile = document.createElement('div')
  profile.dataset.navigationProfile = ''
  const avatar = document.createElement('span')
  avatar.className = 'ant-avatar'
  avatar.getBoundingClientRect = () => new DOMRect(26, 740, 28, 28)
  profile.append(avatar)
  document.body.append(profile)
  const cleanup = foldLoginCard(host, reverse)
  profile.remove()
  if (!reverse) {
    const anchor = host.querySelector('.' + s.anchor)!
    expect(frames.get(anchor)?.at(-1)?.transform).toBe('translate3d(-1070px,234px,0)')
  }
  expect(surface.classList.contains(s.flying)).toBe(true)
  expect(emblem.style.visibility).toBe('hidden')
  for (const name of [s.land, s.content]) {
    const keys = frames.get(host.querySelector('.' + name)!)
    expect(keys?.at(-1)).toEqual({ offset: 1, opacity: 0 })
    expect(keys?.at(-2)?.opacity).toBe(0)
  }
  expect(frames.has(host.querySelector('.' + s.scenery)!)).toBe(!reverse)
  cleanup?.()
  expect(host.contains(copy)).toBe(false)
  expect(surface.classList.contains(s.flying)).toBe(false)
  expect(emblem.style.visibility).toBe('')
  expect(cancel).toHaveBeenCalledTimes(frames.size + 1)
})
