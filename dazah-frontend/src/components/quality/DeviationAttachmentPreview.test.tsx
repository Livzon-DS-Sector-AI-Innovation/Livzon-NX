/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import { DeviationAttachmentPreview } from './DeviationAttachmentPreview'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('aborts a replaced preview, discards late blobs and releases the active image on close', async () => {
  const root = createRoot(document.createElement('div'))
  const first = Promise.withResolvers<Response>()
  const fetcher = vi.fn<typeof fetch>().mockReturnValueOnce(first.promise)
    .mockResolvedValueOnce(new Response('new', { headers: { 'content-type': 'image/png' } }))
  vi.stubGlobal('fetch', fetcher)
  vi.spyOn(URL, 'createObjectURL').mockReturnValueOnce('blob:new').mockReturnValueOnce('blob:old')
  const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  const show = (url: string) => root.render(
    <App><DeviationAttachmentPreview key={url} source="workbench" preview={{ url, file_name: url }} onClose={vi.fn()} /></App>
  )
  try {
    await act(async () => show('/old'))
    await act(async () => show('/new'))
    expect(fetcher.mock.calls[0][1]?.signal?.aborted).toBe(true)
    await act(async () => first.resolve(new Response('old', { headers: { 'content-type': 'image/png' } })))
    expect(document.querySelector('img[alt="/new"]')?.getAttribute('src')).toBe('blob:new')
    expect(revoke).toHaveBeenCalledWith('blob:old')
    expect(revoke).not.toHaveBeenCalledWith('blob:new')
  } finally {
    await act(async () => root.unmount())
  }
  expect(revoke).toHaveBeenCalledWith('blob:new')
})

it('keeps workbench failures inline and hides the response body', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('private body', { status: 403 })))
  const root = createRoot(document.createElement('div'))
  try {
    await act(async () => root.render(
      <App><DeviationAttachmentPreview source="workbench" preview={{ url: '/blocked', file_name: '记录' }} onClose={vi.fn()} /></App>
    ))
    expect(document.body.textContent).toContain('预览失败')
    expect(document.body.textContent).not.toContain('private body')
  } finally {
    await act(async () => root.unmount())
  }
})
