import Image from 'next/image'
import { EyeOutlined } from '@ant-design/icons'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { AttachmentPreviewDialog } from './AttachmentPreviewDialog'

/** 标准 MD 预览渲染：表格带边框、图片经相对 API 路径加载（同源 cookie 鉴权） */
export const markdownPreviewComponents: Components = {
  img: (props) => (
    <Image
      src={typeof props.src === 'string' ? props.src : ''}
      alt={props.alt ?? ''}
      width={1200}
      height={900}
      unoptimized
      className="h-auto max-w-full rounded border border-[var(--color-hairline)]"
    />
  ),
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto">
      <table className="min-w-full border-collapse text-sm">{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th className="border border-[var(--color-hairline)] bg-[var(--color-surface)] px-2 py-1 text-left font-medium">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="border border-[var(--color-hairline)] px-2 py-1 align-top">{children}</td>
  ),
}

export function formatAttachmentSize(bytes?: number | null): string {
  if (!bytes) return '-'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

export interface DocumentPreviewContent {
  text: string
  blobUrl: string
  contentType: string
}

function PreviewBody({ fileName, content }: { fileName: string; content: DocumentPreviewContent }) {
  const { text, blobUrl, contentType } = content
  if (blobUrl) {
    if (contentType.includes('pdf')) {
      return <iframe src={blobUrl} title="PDF 预览" className="h-[68vh] w-full border-0" />
    }
    return <Image src={blobUrl} alt={fileName} width={1200} height={900} unoptimized className="h-auto max-w-full" />
  }
  return (
    <div className="whitespace-pre-wrap break-words bg-[var(--color-surface)] p-4 text-sm leading-relaxed">
      {text ? (
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownPreviewComponents}>{text}</ReactMarkdown>
      ) : '无预览内容'}
    </div>
  )
}

interface DocumentPreviewProps {
  open: boolean
  fileName: string
  loading: boolean
  content: DocumentPreviewContent | null
  onClose: () => void
  afterOpenChange?: (open: boolean) => void
}

export function DocumentPreview({ open, fileName, loading, content, onClose, afterOpenChange }: DocumentPreviewProps) {
  return (
    <AttachmentPreviewDialog
      title={<span><EyeOutlined className="mr-2" />附件预览 - {fileName}</span>}
      open={open}
      loading={loading}
      onClose={onClose}
      afterOpenChange={afterOpenChange}
    >
      {open && !loading && content && (
        <div className="max-h-[70vh] overflow-auto">
          <PreviewBody fileName={fileName} content={content} />
        </div>
      )}
    </AttachmentPreviewDialog>
  )
}
