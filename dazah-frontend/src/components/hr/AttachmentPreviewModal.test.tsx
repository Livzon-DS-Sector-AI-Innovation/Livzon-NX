/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import AttachmentPreviewModal from './AttachmentPreviewModal'

it('keeps structured training blocks and suppresses the duplicate title', async () => {
  const host = document.createElement('div')
  const root = createRoot(host)
  const props = { open: true, title: '附件五', onClose: vi.fn() }
  try {
    await act(async () => root.render(<AttachmentPreviewModal {...props} loading preview={null} />))
    expect(document.querySelector('.ant-spin')).toBeTruthy()
    expect(document.body.textContent).not.toContain('暂无预览内容')
    await act(async () => root.render(<AttachmentPreviewModal {...props} loading={false} preview={{
      kind: 'doc', blocks: [{ type: 'p', text: '附件五' }, { type: 'p', text: '培训记录' },
        { type: 'table', rows: [['部门', '质量部']] }],
    }} />))
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog?.textContent?.match(/附件五/g)).toHaveLength(1)
    expect(dialog?.textContent).toContain('培训记录')
    expect(dialog?.querySelector('table')?.textContent).toContain('质量部')
  } finally {
    await act(async () => root.unmount())
  }
})
