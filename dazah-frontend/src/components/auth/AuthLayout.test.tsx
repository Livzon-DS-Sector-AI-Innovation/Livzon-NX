/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { theme } from 'antd'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { APPEARANCE_STORAGE_KEY } from '@/lib/appearance'
import { setAppearance } from '@/lib/useAppearance'
import { AntdProvider } from '@/components/AntdProvider'

import { AuthLayout } from './AuthLayout'

describe('AuthLayout', () => {
  it('shows the product identity without the obsolete internal-system badge', () => {
    const markup = renderToStaticMarkup(
      <AuthLayout>
        <div>登录表单</div>
      </AuthLayout>,
    )

    expect(markup).toContain('原料药工厂管理平台')
    expect(markup).toContain('登录表单')
    expect(markup).toContain('丽珠集团（宁夏）制药有限公司')
    expect(markup).toContain('让好药更可及，让健康更美好')
    expect(markup).toContain('外观模式')
  })

  it.each(['dark', 'system'])(
    'matches the workspace with a saved %s preference and a dark system',
    async (mode) => {
      window.localStorage.setItem(APPEARANCE_STORAGE_KEY, mode)
      vi.spyOn(window, 'matchMedia').mockReturnValue({
        matches: true,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      } as unknown as MediaQueryList)
      const host = document.createElement('div')
      document.body.append(host)
      const root = createRoot(host)
      function Palette({ id }: { id: string }) {
        const { token } = theme.useToken()
        return (
          <span data-testid={id} data-background={token.colorBgContainer} data-text={token.colorText} />
        )
      }
      try {
        await act(async () =>
          root.render(
            <>
              <AuthLayout>
                <Palette id="auth" />
              </AuthLayout>
              <AntdProvider>
                <Palette id="dashboard" />
              </AntdProvider>
            </>,
          ),
        )
        expect(host.querySelector('[data-testid="auth"]')?.getAttribute('data-background')).toBe(
          '#26252a',
        )
        expect(document.documentElement.dataset.theme).toBe('dark')
        expect(host.querySelector('[data-testid="dashboard"]')?.getAttribute('data-background')).toBe(
          '#26252a',
        )
        expect(window.localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe(mode)
        await act(async () => host.querySelector<HTMLButtonElement>('[title="浅色模式"]')?.click())
        expect(document.documentElement.dataset.theme).toBe('light')
        expect(host.querySelector('[title="浅色模式"]')?.getAttribute('aria-pressed')).toBe('true')
        await act(async () => setAppearance('dark'))
        expect(host.querySelector('[data-testid="auth"]')?.getAttribute('data-background')).toBe(
          '#26252a',
        )
        expect(host.querySelector('[data-testid="dashboard"]')?.getAttribute('data-background')).toBe(
          '#26252a',
        )
        expect(window.localStorage.getItem(APPEARANCE_STORAGE_KEY)).toBe('dark')
      } finally {
        await act(async () => root.unmount())
        host.remove()
        window.localStorage.clear()
        delete document.documentElement.dataset.theme
        delete document.documentElement.dataset.appearance
        vi.restoreAllMocks()
      }
    },
  )
})
