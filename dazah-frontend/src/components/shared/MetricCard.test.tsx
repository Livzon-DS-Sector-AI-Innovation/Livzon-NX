/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { MetricCard } from './MetricCard'

it('only exposes a detail button for actionable metrics and preserves formatted values', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div')
  const root = createRoot(host)
  const open = vi.fn()
  try {
    await act(async () => root.render(<>
      <MetricCard label="已完成" icon={null} color="#52c41a" value={0} variant="compact" />
      <MetricCard label="平均周期" icon={null} color="#5645d4" value="—" hint="中位数 —" />
      <MetricCard label="库存金额" icon={null} color="#5645d4" variant="featured"
        value={<>¥1,234.50<span>元</span></>} hint="库存" onClick={open} />
    </>))
    expect(host.textContent).toContain('已完成0')
    expect(host.textContent).toContain('平均周期—中位数 —')
    expect(host.querySelectorAll('button')).toHaveLength(1)
    const card = host.querySelector('button')
    expect(card?.type).toBe('button')
    expect(card?.textContent).toBe('库存金额¥1,234.50元点击查看明细')
    card?.click()
    expect(open).toHaveBeenCalledOnce()
  } finally {
    await act(async () => root.unmount())
    vi.unstubAllGlobals()
  }
})
