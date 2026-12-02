/* @vitest-environment happy-dom */
import { App, ConfigProvider } from 'antd'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { getAntdTheme } from '@/lib/antd-theme'
import type { CertificateSheetDetail } from '@/types/registration'
import CertificateSheetPage from './CertificateSheetPage'

vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({ canOperate: false, canDelete: false }),
}))

vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh: vi.fn() }) }))

vi.mock('@/actions/registration', () => ({
  createCertificateEntry: vi.fn(),
  deleteCertificateEntry: vi.fn(),
  updateCertificateEntry: vi.fn(),
}))

it.each(['light', 'dark'] as const)('resizes and stores certificate column widths in %s mode', async (mode) => {
  const sheet = { sheet_key: 'certificate-test', sheet_name: '证书测试表', title: '证书测试表' }
  const detail: CertificateSheetDetail = {
    ...sheet,
    source_file_name: 'certificate-test.xlsx',
    updated_at: null,
    summary: {
      ...sheet,
      due_90_count: 0,
      expired_count: 0,
      issuer_count: 0,
      product_count: 0,
      total_pages: 0,
      total_records: 0,
    },
    columns: [{ key: 'certificate', label: '证书名称' }],
    rows: [],
  }
  const storageKey = 'registration-certificate-column-widths:certificate-test'
  localStorage.setItem(storageKey, JSON.stringify({ certificate: 210 }))
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)

  try {
    await act(async () => root.render(
      <ConfigProvider theme={getAntdTheme(mode)}>
        <App><CertificateSheetPage detail={detail} /></App>
      </ConfigProvider>,
    ))

    const header = [...container.querySelectorAll('th')].find((cell) => cell.textContent === '证书名称')
    expect(header?.style.width).toBe('210px')
    const handle = header?.querySelector('div[style*="col-resize"]')
    expect(handle).toBeInstanceOf(HTMLDivElement)
    await act(async () => {
      handle?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, clientX: 210 }))
      window.dispatchEvent(new MouseEvent('mousemove', { clientX: 90 }))
      window.dispatchEvent(new MouseEvent('mouseup'))
    })

    expect(header?.style.width).toBe('120px')
    expect(JSON.parse(localStorage.getItem(storageKey) ?? '{}')).toEqual({ sequence: 72, certificate: 120 })
  } finally {
    await act(async () => root.unmount())
    container.remove()
    localStorage.removeItem(storageKey)
  }
})
