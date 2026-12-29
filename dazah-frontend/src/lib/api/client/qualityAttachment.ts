export async function readAttachmentContent(response: Response) {
  const contentType = response.headers.get('content-type') || ''
  if (!contentType || contentType.includes('markdown') || contentType.startsWith('text/')) {
    return { text: await response.text(), blobUrl: '', contentType }
  }
  const blob = await response.blob()
  return { text: '', blobUrl: URL.createObjectURL(blob), contentType }
}

export async function fetchDeviationAttachment(url: string, signal?: AbortSignal) {
  const response = await fetch(url, { signal })
  if (!response.ok) throw new Error(`获取附件内容失败: ${response.status}`)
  return readAttachmentContent(response)
}
