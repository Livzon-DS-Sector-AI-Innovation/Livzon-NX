'use client'

import { useState } from 'react'
import { App, Button, Tag, Upload } from 'antd'
import type { UploadProps } from 'antd'
import { InboxOutlined, UploadOutlined } from '@ant-design/icons'
import { importSupplierTable } from '@/actions/purchasing'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { useAuthStore } from '@/stores/auth'

const { Dragger } = Upload
const MAX_SUPPLIER_UPLOAD_SIZE_MB = 50
const MAX_SUPPLIER_UPLOAD_SIZE_BYTES = MAX_SUPPLIER_UPLOAD_SIZE_MB * 1024 * 1024
const SUPPLIER_FILE_EXTENSIONS = ['.xlsx', '.xlsm', '.csv', '.tsv']

function isSupportedSupplierFile(fileName: string) {
  const normalized = fileName.toLowerCase()
  return SUPPLIER_FILE_EXTENSIONS.some((extension) => normalized.endsWith(extension))
}

export function ProcurementSupplierImportSettings() {
  const { message } = App.useApp()
  const canImport = useAuthStore((state) =>
    state.hasPagePermission('purchasing:settings', 'operate', 'sync_config'),
  )
  const [uploading, setUploading] = useState(false)

  const importFile = async (file: File, clean: boolean) => {
    const formData = new FormData()
    formData.append('file', file)
    const result = await importSupplierTable(formData, clean)
    const response = unwrapServerActionResult(result)
    if (response.code < 200 || response.code >= 300) {
      throw new Error(response.message || '供应商清单导入失败')
    }
    const created = response.data?.created_count ?? 0
    const updated = response.data?.updated_count ?? 0
    const removed = Number(
      (response.data as { removed_count?: number } | null | undefined)?.removed_count ?? 0,
    )
    const fields = response.data?.recognized_fields?.join('、') || '已识别字段'
    const source = response.data?.recognized_by === 'rules+ai' ? '规则和 AI' : '表头规则'
    const cleaned = clean ? `，清除缺少信用代码或银行账号的 ${removed} 家` : ''
    message.success(`「${file.name}」新增 ${created} 家，补充 ${updated} 家${cleaned}。${source}识别：${fields}`)
  }

  const handleImport: UploadProps['beforeUpload'] = (file, fileList) => {
    if (!canImport) {
      message.warning('未获得采购设置的配置权限')
      return Upload.LIST_IGNORE
    }
    if (!isSupportedSupplierFile(file.name)) {
      message.error('请上传 xlsx、xlsm、csv 或 tsv 文件')
      return Upload.LIST_IGNORE
    }
    if (file.size > MAX_SUPPLIER_UPLOAD_SIZE_BYTES) {
      message.error(`表格文件不能超过 ${MAX_SUPPLIER_UPLOAD_SIZE_MB}MB`)
      return Upload.LIST_IGNORE
    }
    if (fileList[fileList.length - 1] !== file) return Upload.LIST_IGNORE
    setUploading(true)
    void (async () => {
      try {
        const files = fileList as File[]
        for (let index = 0; index < files.length; index += 1) {
          await importFile(files[index], index === files.length - 1)
        }
      } catch (error: unknown) {
        message.error(getActionErrorMessage(error, '供应商清单导入'))
      } finally {
        setUploading(false)
      }
    })()
    return Upload.LIST_IGNORE
  }

  return (
    <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)]">
      <div className="border-b border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-4 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-[16px] font-semibold text-[var(--color-charcoal)]">供应商资料导入</h2>
            <p className="mt-1 max-w-[760px] text-[13px] leading-6 text-[var(--color-stone)]">
              银行账户表和企业资料表可以分开上传，系统按供应商编码互相补充。表头变了会用 AI
              识别列名，单元格里的内容仍按原表读取。已有供应商不会被另一份表清空。
            </p>
          </div>
          <Tag icon={<UploadOutlined />}>互补合并</Tag>
        </div>
      </div>
      <div className="p-4">
        <Dragger
          accept=".xlsx,.xlsm,.csv,.tsv"
          beforeUpload={handleImport}
          disabled={uploading || !canImport}
          multiple
          showUploadList={false}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">
            {canImport ? '点击或拖拽一份或多份供应商表格到此处' : '未获得采购设置的配置权限'}
          </p>
          <p className="ant-upload-hint">支持 xlsx、xlsm、csv、tsv。可以一次放入两份互补的表。</p>
        </Dragger>
        {uploading ? (
          <Button className="mt-3" loading type="link">
            正在识别并合并
          </Button>
        ) : null}
      </div>
    </section>
  )
}
