/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { renderFeishuValue } from './renderFeishuValue'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('replaces and releases the thumbnail when the owning table changes for the same token', async () => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, blob: async () => new Blob(['photo']) })
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(URL, 'createObjectURL').mockReturnValueOnce('blob:first').mockReturnValueOnce('blob:second')
  const revoke = vi.spyOn(URL, 'revokeObjectURL')
  const container = document.createElement('div')
  const root = createRoot(container)
  const attachment = [{ name: '照片.png', file_token: 'same-token' }]
  const message = { error: vi.fn() }

  try {
    await act(async () => root.render(renderFeishuValue(attachment, message, {
      getAttachmentContentUrl: () => '/api/test/records/one/content?table_id=first',
    })))
    expect(container.querySelector('img')?.getAttribute('src')).toBe('blob:first')

    await act(async () => root.render(renderFeishuValue(attachment, message, {
      getAttachmentContentUrl: () => '/api/test/records/one/content?table_id=second',
    })))
    expect(container.querySelector('img')?.getAttribute('src')).toBe('blob:second')
    expect(fetchMock.mock.calls).toEqual([
      ['/api/test/records/one/thumbnail?table_id=first'],
      ['/api/test/records/one/thumbnail?table_id=second'],
    ])
    expect(revoke).toHaveBeenCalledWith('blob:first')
  } finally {
    await act(async () => root.unmount())
  }
  expect(revoke).toHaveBeenCalledWith('blob:second')
})

it('loads a same-origin content url without a feishu file token', async () => {
  vi.stubGlobal('IntersectionObserver', undefined)
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, blob: async () => new Blob(['photo']) })
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:content')
  const container = document.createElement('div')
  const root = createRoot(container)

  try {
    await act(async () => root.render(renderFeishuValue(
      [{ name: '整改前.jpg', content_url: '/api/v1/environment/hazards/records/rec1/attachments/content?index=0' }],
      { error: vi.fn() },
    )))
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/environment/hazards/records/rec1/attachments/thumbnail?index=0',
    )
    expect(container.querySelector('img')?.getAttribute('src')).toBe('blob:content')
  } finally {
    await act(async () => root.unmount())
  }
})

it('uses a caller-supplied direct URL when no domain proxy is provided', async () => {
  const fetchMock = vi.fn()
  const open = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('open', open)
  const container = document.createElement('div')
  const root = createRoot(container)

  try {
    await act(async () => root.render(renderFeishuValue(
      [{ name: '报告.pdf', file_token: 'case-token', url: 'https://example.test/report.pdf' }],
      { error: vi.fn() },
    )))
    await act(async () => container.querySelector('button')?.click())
    expect(open).toHaveBeenCalledWith('https://example.test/report.pdf', '_blank', 'noopener,noreferrer')
    expect(fetchMock).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
  }
})
