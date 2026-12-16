'use client'

import { useState } from 'react'
import { App, Button, Tag, Upload } from 'antd'
import type { UploadProps } from 'antd'
import { uploadContractTemplate } from '@/actions/purchasing'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { useAuthStore } from '@/stores/auth'

const TEMPLATES = [
  { category: 'raw-materials', label: '原材料' },
  { category: 'consumables', label: '耗材（与五金同一份）' },
  { category: 'hardware', label: '五金' },
  { category: 'fixed-assets', label: '固定资产' },
] as const

export function ProcurementContractTemplateSettings() {
  const { message } = App.useApp()
  const canUpload = useAuthStore((state) =>
    state.hasPagePermission('purchasing:settings', 'operate', 'sync_config'),
  )
  const [uploading, setUploading] = useState('')

  const upload = (category: string, label: string): UploadProps['beforeUpload'] => (file) => {
    if (!canUpload) {
      message.warning('未获得采购设置的配置权限')
      return Upload.LIST_IGNORE
    }
    const lowerName = file.name.toLowerCase()
    if (!lowerName.endsWith('.doc') && !lowerName.endsWith('.docx')) {
      message.error('请上传 doc 或 docx 合同模板')
      return Upload.LIST_IGNORE
    }
    setUploading(category)
    const formData = new FormData()
    formData.append('file', file)
    void uploadContractTemplate(category, formData)
      .then((result) => {
        const response = unwrapServerActionResult(result)
        if (response.code >= 200 && response.code < 300) {
          message.success(`${label}合同模板已更新`)
        } else {
          message.error(response.message || '合同模板上传失败')
        }
      })
      .catch((error: unknown) => {
        message.error(getActionErrorMessage(error, '合同模板上传'))
      })
      .finally(() => setUploading(''))
    return Upload.LIST_IGNORE
  }

  return (
    <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)]">
      <div className="border-b border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-4 py-4">
        <h2 className="text-[16px] font-semibold text-[var(--color-charcoal)]">合同模板</h2>
        <p className="mt-1 max-w-[760px] text-[13px] leading-6 text-[var(--color-stone)]">
          上传 doc 或 docx 后自动识别模板原文。红色字体或红色底色是填写位置，合同页面按这份模板显示。
        </p>
      </div>
      <div className="grid gap-3 p-4 md:grid-cols-2">
        {TEMPLATES.map((item) => (
          <div
            key={item.category}
            className="flex items-center justify-between gap-3 rounded-[10px] border border-[var(--color-hairline)] px-4 py-3"
          >
            <div>
              <div className="font-medium text-[var(--color-charcoal)]">{item.label}</div>
              <Tag className="mt-2">doc / docx</Tag>
            </div>
            <Upload
              accept=".doc,.docx"
              beforeUpload={upload(item.category, item.label)}
              disabled={!canUpload || uploading === item.category}
              maxCount={1}
              showUploadList={false}
            >
              <Button loading={uploading === item.category} disabled={!canUpload}>
                上传模板
              </Button>
            </Upload>
          </div>
        ))}
      </div>
    </section>
  )
}
