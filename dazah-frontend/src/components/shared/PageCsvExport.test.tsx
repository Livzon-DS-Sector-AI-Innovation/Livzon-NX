/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { expect, it, vi } from 'vitest'
import { PageCsvExport } from './PageCsvExport'

const check = vi.hoisted(() => vi.fn())
vi.mock('@/actions/page-export', () => ({ authorizePageExport: check }))
vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({ canExport: true, pageKey: 'purchasing:supplier' }),
}))

it('rechecks on every click and only exports safe, explicitly selected fields', async () => {
  const container = document.createElement('div')
  const root = createRoot(container)
  const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:test')
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  try {
    await act(async () => root.render(<App>
      <PageCsvExport name="清单" fields={{ name: '名称' }} rows={[{ name: '=1+"2"', secret: 'private' }]} />
    </App>))
    check.mockResolvedValueOnce(true).mockResolvedValueOnce(false)
    const button = container.querySelector('button')!
    await act(async () => button.click())
    expect(check).toHaveBeenCalledWith('purchasing:supplier')
    const text = await (create.mock.calls[0][0] as Blob).text()
    expect(text).toContain(`"'=1+""2"""`)
    expect(text).not.toContain('private')
    await act(async () => button.click())
    expect(check).toHaveBeenCalledTimes(2)
    expect(click).toHaveBeenCalledTimes(1)
  } finally {
    act(() => root.unmount())
    vi.restoreAllMocks()
  }
})
