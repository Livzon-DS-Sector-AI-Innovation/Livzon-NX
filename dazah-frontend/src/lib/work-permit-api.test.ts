import { describe, expect, it } from 'vitest'

import {
  PERMITS_NEW_URL,
  certificateFileContentUrl,
  certificateFilePreviewUrl,
  workPermitPdfUrl,
} from './work-permit-api'

describe('work-permit url builders', () => {
  it('证件附件内容与预览地址', () => {
    expect(certificateFileContentUrl('c1', 'f1')).toBe(
      '/api/v1/safety/work-certificates/c1/files/f1/content',
    )
    expect(certificateFilePreviewUrl('c1', 'f1')).toBe(
      '/api/v1/safety/work-certificates/c1/files/f1/preview',
    )
  })

  it('妙搭发起入口与 PDF 代理地址', () => {
    expect(PERMITS_NEW_URL).toBe(
      'https://j0eukrlohu.feishuapp.com/app/app_17jq1g6gkxz/permits/new',
    )
    expect(workPermitPdfUrl('p1')).toBe(
      '/api/v1/safety/work-permits/p1/pdf',
    )
  })
})
