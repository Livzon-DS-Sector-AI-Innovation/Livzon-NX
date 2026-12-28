/* @vitest-environment happy-dom */
import { expect, it, vi } from 'vitest'
import s from './AuthLayout.module.css'
import { startDaylight } from './daylight'

it('synchronizes the scene and glass, pauses on blur, and restores static appearance', () => {
  const host = document.createElement('main')
  const scene = host.appendChild(document.createElement('section'))
  const card = scene.appendChild(document.createElement('div'))
  const animations = new Map<string, ReturnType<typeof createAnimation>>()
  function createAnimation(keys: Keyframe[], options: KeyframeAnimationOptions) {
    return { keys, options, currentTime: 0, pause: vi.fn(), play: vi.fn(), cancel: vi.fn() }
  }
  for (const name of [s.night, s.horizon, s.moon, s.warm, s.dusk, s.sun, s.reflections]) {
    card.appendChild(document.createElement('div')).className = name
  }
  const media = window.matchMedia('(prefers-reduced-motion: reduce)')
  const matches = vi.spyOn(media, 'matches', 'get').mockReturnValue(false)
  vi.spyOn(window, 'matchMedia').mockReturnValue(media)
  const animate = function (this: HTMLElement, keys: Keyframe[], options: KeyframeAnimationOptions) {
    const animation = createAnimation(keys, options)
    animations.set(this.className, animation)
    return animation
  }
  Object.defineProperty(host, 'animate', { value: animate })
  card.querySelectorAll('div').forEach(el => Object.defineProperty(el, 'animate', { value: animate }))
  const cleanup = startDaylight(host, scene, card)
  try {
    const night = animations.get(s.night)
    if (!night) throw new Error('Missing night animation')
    expect(night.options).toMatchObject({ duration: 24000, iterations: Infinity })
    expect(night.keys).toEqual(animations.get(s.moon)?.keys)
    expect(night.keys.map(k => k.opacity)).toEqual([0, 0, 1, 1, 0, 0])
    expect(animations.get(s.sun)?.keys.map(k => k.opacity)).toEqual([1, 1, 0, 0, 1, 1])
    expect(animations.get(s.reflections)?.keys.map(k => k.opacity)).toEqual([
      1, 1, .065, .065, .65, .65, .065, .065, 1, 1, 1,
    ])
    expect(animations.get(s.horizon)?.keys).toEqual(animations.get(s.warm)?.keys)
    expect(host.dataset.tone).toBe('light')
    night.currentTime = 12000
    window.dispatchEvent(new Event('blur'))
    expect(night.pause).toHaveBeenCalled()
    expect(host.dataset.tone).toBe('dark')
    night.currentTime = 22250
    window.dispatchEvent(new Event('focus'))
    expect(night.play).toHaveBeenCalledTimes(2)
    expect(host.dataset.tone).toBe('light')
    matches.mockReturnValue(true)
    media.dispatchEvent(new Event('change'))
    expect(night.cancel).toHaveBeenCalledOnce()
    expect(host.dataset.tone).toBeUndefined()
  } finally {
    cleanup?.()
    vi.restoreAllMocks()
  }
})
