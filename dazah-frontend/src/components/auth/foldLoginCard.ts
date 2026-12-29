import s from './AuthLayout.module.css'

export const LOGIN_TRANSITION_MS = 1200

function smooth(time: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (time - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

// Sample the prototype's curved path once, before the compositor starts moving the card.
export function foldLoginCard(root: HTMLElement, reverse = false) {
  const find = (name: string) => root.querySelector<HTMLElement>('.' + name)
  const sheet = find(s.sheet)
  const anchor = find(s.anchor)
  const surface = find(s.login)
  if (!sheet || !anchor || !surface || !sheet.animate) return
  const source = sheet.getBoundingClientRect()
  if (!source.width || !source.height) return
  const avatar = reverse
    ? null
    : document.querySelector('[data-navigation-profile] .ant-avatar')?.getBoundingClientRect()
  const face = avatar?.width
    ? avatar
    : reverse && innerWidth > 748
      ? { x: 24, y: innerHeight - 52, width: 28 }
      : null
  const width = face?.width ?? 32
  const dx = (face ? face.x + width / 2 : 32) - source.x - source.width / 2
  const targetY = face ? face.y + width / 2 : reverse ? 32 : innerHeight - 32
  const dy = targetY - source.y - source.height / 2
  const arc = Math.min(63, Math.hypot(dx, dy) * 0.081, Math.abs(dy) * 0.192)
  const dot = Math.max(94, Math.min(127, Math.min(source.width, source.height) * 0.303))
  const radius = parseFloat(getComputedStyle(sheet).borderRadius)
  const emblem = find(reverse ? s.image : s.emblem)
  const rect = emblem?.getBoundingClientRect()
  const originalWidth = emblem?.offsetWidth
  const carry = emblem?.cloneNode(true)
  const frames = Array.from({ length: 61 }, (_, i) => {
    const t = i / 60
    const travel = smooth(t, 0.035, 0.94)
    const bend = Math.sin(Math.PI * travel)
    const shrink = smooth(t, 0, 0.435)
    const settle = smooth(t, 0.23, 0.918)
    const size = (n: number) => width + (n - dot) * (1 - shrink) + (dot - width) * (1 - settle)
    const round = (n: number) => ((radius / n) * (1 - shrink) + 0.5 * shrink) * 100 + '%'
    const elastic = 0.039 * bend * (Math.abs(dx) > Math.abs(dy) ? 1 : -1)
    return {
      path: {
        transform:
          'translate3d(' +
          (dx * travel + (face ? 0 : arc * 0.82 * bend)) +
          'px,' +
          (dy * travel - (face ? arc * bend : 0)) +
          'px,0)',
      },
      glass: {
        transform:
          'scale(' +
          (size(source.width) / source.width) * (1 + elastic) +
          ',' +
          (size(source.height) / source.height) * (1 - elastic * 0.55) +
          ')',
        borderRadius: round(source.width) + ' / ' + round(source.height),
        opacity: 1 - smooth(t, 0.814, 0.959),
      },
    }
  })
  const animations: Animation[] = []
  function play(element: HTMLElement | null, keys: Keyframe[]) {
    if (element)
      animations.push(
        element.animate(keys, {
          duration: LOGIN_TRANSITION_MS,
          fill: reverse ? 'backwards' : 'both',
          direction: reverse ? 'reverse' : 'normal',
        }),
      )
  }
  function fade(name: string, start: number, end: number) {
    play(find(name), [
      // Explicit endpoints prevent WAAPI from blending back to the underlying
      // opacity during the rest of the flight (including full-screen layers).
      { opacity: 1, offset: 0 },
      { opacity: 1, offset: start, easing: 'ease-in-out' },
      { opacity: 0, offset: end },
      { opacity: 0, offset: 1 },
    ])
  }
  surface.classList.add(s.flying)
  if (!reverse) surface.style.background = 'transparent'
  play(
    anchor,
    frames.map((frame) => frame.path),
  )
  play(
    sheet,
    frames.map((frame) => frame.glass),
  )
  play(find(s.sheen), [
    { opacity: 0 },
    { offset: 0.27, opacity: 0.66, transform: 'translateX(-14%)' },
    { offset: 0.66, opacity: 0.29, transform: 'translateX(40%)' },
    { opacity: 0, transform: 'translateX(64%)' },
  ])
  for (const name of [s.mast, s.name, s.foot]) fade(name, 0.003, 0.218)
  if (emblem && rect && originalWidth && carry instanceof HTMLElement) {
    const offset = rect.y + rect.height / 2 - source.y - source.height / 2
    Object.assign(carry.style, {
      position: 'absolute',
      left: '50%',
      top: '50%',
      margin: '0',
      pointerEvents: 'none',
    })
    anchor.appendChild(carry)
    emblem.style.visibility = 'hidden'
    play(
      carry,
      frames.map((_, i) => {
        const t = i / 60
        const scale =
          Math.min(
            rect.width,
            Math.min(source.width, source.height) * (1 - smooth(t, 0, 0.435)) * 0.68 +
              dot * 0.68 * (1 - smooth(t, 0.23, 0.918)) +
              width * 0.68,
          ) / originalWidth
        return {
          transform:
            'translate(-50%,-50%) translateY(' +
            offset * (1 - smooth(t, 0.004, 0.3)) +
            'px) scale(' +
            scale +
            ')',
          opacity: 1 - smooth(t, 0.642, 0.862),
        }
      }),
    )
  }
  fade(s.content, 0.002, 0.19)
  fade(s.land, 0.035, 0.32)
  // On the return trip the opaque login surface already has the same
  // background as the scenery, so only the landscape needs compositing.
  if (!reverse) fade(s.scenery, 0.32, 0.64)
  const cleanup = () => {
    if (carry instanceof HTMLElement) carry.remove()
    if (emblem) emblem.style.visibility = ''
    animations.forEach((animation) => animation.cancel())
    surface.classList.remove(s.flying)
    surface.style.background = ''
  }
  if (reverse) animations[0].onfinish = cleanup
  return cleanup
}
