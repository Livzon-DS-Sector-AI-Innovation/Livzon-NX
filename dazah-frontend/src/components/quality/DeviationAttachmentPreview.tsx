import { useEffect, useState } from 'react'
import { App } from 'antd'
import { fetchDeviationAttachment } from '@/lib/api/client/qualityAttachment'
import { getUserErrorMessage } from '@/lib/user-error'
import { DocumentPreview, type DocumentPreviewContent } from '@/components/shared/DocumentPreview'

interface Props {
  preview: { url: string; file_name: string }
  source: 'history' | 'workbench'
  onClose: () => void
}

export function DeviationAttachmentPreview({ preview, source, onClose }: Props) {
  const [content, setContent] = useState<DocumentPreviewContent | null>(null)
  const [ready, setReady] = useState(source === 'workbench')
  const { modal } = App.useApp()
  const { url, file_name: fileName } = preview

  useEffect(() => {
    if (!ready) return
    const controller = new AbortController()
    let blobUrl = ''
    void fetchDeviationAttachment(url, controller.signal)
      .then(result => {
        if (controller.signal.aborted) {
          if (result.blobUrl) URL.revokeObjectURL(result.blobUrl)
          return
        }
        blobUrl = result.blobUrl
        setContent(result)
      })
      .catch(error => {
        if (controller.signal.aborted) return
        if (source === 'history') {
          modal.error({ title: '预览失败', content: getUserErrorMessage(error instanceof Error ? error.message : '无法读取附件内容') })
        }
        setContent({ text: source === 'workbench' ? '预览失败' : '', blobUrl: '', contentType: '' })
      })
    return () => {
      controller.abort()
      if (blobUrl) URL.revokeObjectURL(blobUrl)
    }
  }, [ready, url, modal, source])

  return (
    <DocumentPreview
      open
      fileName={fileName}
      loading={!content}
      content={content}
      onClose={onClose}
      afterOpenChange={setReady}
    />
  )
}
