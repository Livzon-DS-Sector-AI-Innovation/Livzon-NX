/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider } from 'antd'
import { expect, it, vi } from 'vitest'
import { getAntdTheme } from '@/lib/antd-theme'
import { EquipmentWorkshopScope } from './EquipmentWorkshopScope'

it.each(['light', 'dark'] as const)('edits the workshop scope in %s mode', async (mode) => {
  const host = document.body.appendChild(document.createElement('div'))
  const root = createRoot(host)
  const onChange = vi.fn()
  const options = { '201-1': '201一车间' }
  const render = (value: string[] | null, disabled = false) => act(async () =>
    root.render(<ConfigProvider theme={getAntdTheme(mode)}>
      <EquipmentWorkshopScope options={options} value={value} disabled={disabled} onChange={onChange} />
    </ConfigProvider>))
  const checkbox = () => host.querySelector<HTMLInputElement>('input[type="checkbox"]')!
  try {
    await render(null)
    expect(checkbox().checked).toBe(true)
    await act(async () => checkbox().click())
    expect(onChange).toHaveBeenLastCalledWith([])
    await render(['201-1'])
    expect(host.textContent).toContain('201一车间')
    await act(async () => checkbox().click())
    expect(onChange).toHaveBeenLastCalledWith(null)
    await render(['201-1'], true)
    expect(checkbox().disabled).toBe(true)
    expect(host.querySelector<HTMLInputElement>('[aria-label="指定车间"]')?.disabled).toBe(true)
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
})
