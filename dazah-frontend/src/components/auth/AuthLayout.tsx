'use client'

import { useRef, type ReactNode } from 'react'
import { useAppearance } from '@/lib/useAppearance'
import { AntdProvider } from '@/components/AntdProvider'
import { AuthIcon } from './AuthIcon'
import { useAuthMotion } from './useAuthMotion'
import s from './AuthLayout.module.css'

const modes = [
  ['light', '浅色模式', 'sun'],
  ['dark', '深色模式', 'moon'],
  ['system', '跟随系统', 'monitor'],
] as const

function AppearanceSwitch() {
  const { mode, setAppearance } = useAppearance()
  const lens = useRef<HTMLSpanElement>(null)
  const index = modes.findIndex(([value]) => value === mode)
  return (
    <div className={s.tones} role="group" aria-label="外观模式">
      <span
        className={s.glider}
        ref={lens}
        aria-hidden="true"
        style={{ transform: 'translateX(calc(' + index + ' * (100% + 2px)))' }}
      >
        <i />
      </span>
      {modes.map(([value, label, icon], i) => (
        <button
          key={value}
          type="button"
          aria-label={label}
          title={label}
          aria-pressed={mode === value}
          onClick={() => {
            if (index === i) return
            const far = Math.abs(index - i) > 1
            const duration = far ? 253 : 205
            if (lens.current && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
              lens.current.style.setProperty('--glide-ms', duration + 'ms')
              lens.current.firstElementChild?.animate?.(
                [
                  { transform: 'scale(1)' },
                  { transform: far ? 'scale(1.04,.985)' : 'scale(1.024,.985)', offset: 0.42 },
                  { transform: 'scale(.991,1.005)', offset: 0.79 },
                  { transform: 'scale(1)' },
                ],
                { duration, easing: 'ease-out' },
              )
            }
            setAppearance(value)
          }}
        >
          <AuthIcon name={icon} />
        </button>
      ))}
    </div>
  )
}

export function AuthLayout({
  cycle = false,
  showAppearance = true,
  children,
  footer,
  step,
}: {
  cycle?: boolean
  showAppearance?: boolean
  children: ReactNode
  footer?: ReactNode
  step?: string
}) {
  const ref = useAuthMotion(step, cycle)
  return (
    <AntdProvider>
      <main ref={ref} className={s.portal} data-cycle={cycle || undefined}>
        <section className={s.login} data-step={step} aria-label="原料药工厂管理平台登录">
          <div className={s.scenery} aria-hidden="true">
            <div className={s.land}>
              <div className={s.day} />
              <div className={s.night} />
              {cycle && <div className={s.horizon} />}
            </div>
          </div>
          <header className={s.mast}>
            <div className={s.brand}>
              <span className={s.mark} aria-hidden="true" />
              <strong>LIVZON</strong>
              <span className={s.company}>丽珠集团（宁夏）制药有限公司</span>
            </div>
            {showAppearance && <AppearanceSwitch />}
          </header>
          <div className={s.name}>
            <h1>原料药工厂管理平台</h1>
            <div lang="en">FACTORY MANAGEMENT PLATFORM</div>
          </div>
          <section className={s.anchor} aria-label="身份认证">
            <div className={s.sheet}>
              {cycle && (
                <div className={s.glaze} aria-hidden="true">
                  <div className={s.sun} />
                  <div className={s.moon} />
                  <div className={s.dusk} />
                  <div className={s.warm} />
                </div>
              )}
              <div className={s.reflections} aria-hidden="true">
                <div className={s.sheen} />
              </div>
              <div
                key={step}
                className={
                  s.content +
                  ' ' +
                  (step && !['entering', 'resume', 'signedOut', 'idle'].includes(step) ? s.swap : '')
                }
                aria-live="polite"
              >
                {children}
              </div>
            </div>
          </section>
          <footer className={s.foot}>
            <span className={s.credit}>
              © 2026 LIVZON<span>让好药更可及，让健康更美好</span>
            </span>
            {footer}
          </footer>
        </section>
      </main>
    </AntdProvider>
  )
}
