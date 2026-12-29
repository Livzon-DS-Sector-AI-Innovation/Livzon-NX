import { afterEach, expect, it, vi } from 'vitest'
import { fetchDeviationAttachment, readAttachmentContent } from './qualityAttachment'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it('preserves markdown and plain text without creating blob URLs', async () => {
  for (const type of ['text/plain', 'text/markdown', 'application/markdown']) {
    const response = new Response('正文', { headers: { 'content-type': type } })
    expect(await readAttachmentContent(response)).toEqual({ text: '正文', contentType: type, blobUrl: '' })
  }
})

it('passes the cancellation signal through, and rejects a failed response before reading the body', async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response('internal', { status: 403 }))
  vi.stubGlobal('fetch', fetcher)
  const { signal } = new AbortController()
  await expect(fetchDeviationAttachment('/fixture', signal)).rejects.toThrow('获取附件内容失败: 403')
  expect(fetcher).toHaveBeenCalledWith('/fixture', { signal })
})

it('provides the original PDF content type and an object URL', async () => {
  const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview')
  const response = new Response('pdf', { headers: { 'content-type': 'application/pdf' } })
  expect(await readAttachmentContent(response)).toEqual({ text: '', contentType: 'application/pdf', blobUrl: 'blob:preview' })
  expect(create).toHaveBeenCalledOnce()
})
