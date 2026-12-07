'use client'

import { useState } from 'react'
import { App, Button, Input, Table, Tag, Upload } from 'antd'
import type { TableProps, UploadProps } from 'antd'
import { DownloadOutlined, FileDoneOutlined } from '@ant-design/icons'
import {
  downloadPlanReview,
  previewPlanReview,
} from '@/actions/purchasing'
import type { PlanReviewPreview, PlanReviewRow } from '@/types/purchasing'

const MAX_SIZE_MB = 20
const ACCEPTED = '.xlsx,.xlsm,.xls'

const conclusionTags: Record<string, { label: string; color: string }> = {
  skip: { label: '通过·直接下单', color: 'success' },
  ok: { label: '通过·可询价', color: 'processing' },
  warn: { label: '缺项', color: 'warning' },
  bad: { label: '不通过', color: 'error' },
}

const categoryLabels: Record<string, string> = {
  valve: '阀门',
  flange: '法兰',
  instrument: '仪表',
  plain: '普通五金',
}

export function downloadBinary(base64: string, filename: string) {
  const binary = window.atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  const blob = new Blob([bytes], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

const columns: TableProps<PlanReviewRow>['columns'] = [
  { title: '行号', dataIndex: 'row_number', width: 70 },
  { title: '物料编码', dataIndex: 'material_code', width: 110 },
  { title: '名称', dataIndex: 'material_name', width: 150, ellipsis: true },
  { title: '规格', dataIndex: 'spec', width: 180, ellipsis: true },
  {
    title: '类别',
    dataIndex: 'category',
    width: 90,
    render: (value: string) => categoryLabels[value] ?? value,
  },
  {
    title: '结论',
    dataIndex: 'conclusion',
    width: 130,
    render: (value: string) => {
      const meta = conclusionTags[value] ?? { label: value, color: 'default' }
      return <Tag color={meta.color}>{meta.label}</Tag>
    },
  },
  {
    title: '缺项/问题',
    dataIndex: 'issues',
    render: (issues: string[] | undefined) =>
      (issues ?? []).length > 0 ? (
        <span>{(issues ?? []).join('；')}</span>
      ) : (
        '-'
      ),
  },
  {
    title: '疑似编码',
    dataIndex: 'suspected_code',
    width: 110,
    render: (value: string | undefined) => value || '-',
  },
]

export function PlanReviewPanel() {
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [sheetUrl, setSheetUrl] = useState('')
  const [preview, setPreview] = useState<PlanReviewPreview | null>(null)
  const [parsing, setParsing] = useState(false)
  const [downloading, setDownloading] = useState(false)

  const runPreview = async (nextFile: File | null, url: string) => {
    setParsing(true)
    try {
      const formData = new FormData()
      if (nextFile) formData.append('file', nextFile)
      if (url) formData.append('sheet_url', url)
      const response = await previewPlanReview(formData)
      if (!response.ok) {
        message.error(response.message || '申购单预审失败')
        setPreview(null)
        return
      }
      const payload = response.data
      if (payload.code !== 200 || !payload.data) {
        message.error(payload.message || '申购单预审失败')
        setPreview(null)
        return
      }
      setPreview(payload.data)
    } catch {
      message.error('申购单预审失败，请稍后重试')
    } finally {
      setParsing(false)
    }
  }

  const beforeUpload: UploadProps['beforeUpload'] = (nextFile) => {
    const name = nextFile.name.toLowerCase()
    if (!name.endsWith('.xlsx') && !name.endsWith('.xlsm') && !name.endsWith('.xls')) {
      message.error('仅支持 .xls / .xlsx 表格')
      return Upload.LIST_IGNORE
    }
    if (nextFile.size > MAX_SIZE_MB * 1024 * 1024) {
      message.error(`表格不能超过 ${MAX_SIZE_MB}MB`)
      return Upload.LIST_IGNORE
    }
    setFile(nextFile)
    setSheetUrl('')
    setPreview(null)
    void runPreview(nextFile, '')
    return Upload.LIST_IGNORE
  }

  const submitByLink = async () => {
    if (!sheetUrl.trim()) {
      message.error('请先粘贴飞书电子表格链接')
      return
    }
    setFile(null)
    await runPreview(null, sheetUrl.trim())
  }

  const handleDownload = async () => {
    setDownloading(true)
    try {
      const formData = new FormData()
      if (file) formData.append('file', file)
      if (sheetUrl) formData.append('sheet_url', sheetUrl)
      const outcome = await downloadPlanReview(formData)
      if (!outcome.ok) {
        message.error(outcome.message)
        return
      }
      downloadBinary(outcome.base64, outcome.filename)
    } catch {
      message.error('预审回填表下载失败，请稍后重试')
    } finally {
      setDownloading(false)
    }
  }

  const rowColumns: TableProps<PlanReviewRow>['columns'] = [
    ...(columns ?? []),
    {
      title: '建议写法',
      dataIndex: 'suggestion',
      width: 260,
      render: (value: string | undefined) => value || '-',
    },
  ]

  return (
    <div className="space-y-4">
      <ul className="m-0 list-none space-y-1 rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-4 py-3 text-[13px] text-[var(--color-stone)]">
        <li>支持 .xlsx / .xls 文件或飞书电子表格链接（应用需加为该表协作者）</li>
        <li>逐行按四道关审核：阀门 8 要素、法兰 6 要素、仪表品牌+型号、普通五金规格+单位；阀门法兰不论有无编码一律按新标准审核</li>
        <li>结论颜色：绿色=通过可直接下单/询价，黄色=缺项待补（附照抄补法），红色=退回重报</li>
        <li>下载的回填表在原表副本上追加结论两列，文件名为「原表名-预审回填.xlsx」</li>
      </ul>

      <Upload.Dragger
        accept={ACCEPTED}
        maxCount={1}
        beforeUpload={beforeUpload}
        showUploadList={false}
        disabled={parsing || downloading}
      >
        <p className="ant-upload-text">
          {file ? file.name : '点击或拖拽申购单表格到此处'}
        </p>
        <p className="ant-upload-hint">单次一个文件，最大 {MAX_SIZE_MB}MB</p>
      </Upload.Dragger>

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[13px] text-[var(--color-stone)]">或粘贴飞书表格链接：</span>
        <Input
          allowClear
          placeholder="https://…/sheets/XXXXXXXX"
          value={sheetUrl}
          onChange={(event) => {
            setSheetUrl(event.target.value)
            if (event.target.value) setFile(null)
          }}
          style={{ maxWidth: 420 }}
        />
        <Button
          onClick={() => void submitByLink()}
          loading={parsing}
          disabled={downloading || !!file}
        >
          <FileDoneOutlined /> 预审该表
        </Button>
      </div>

      {parsing && <div className="text-[13px]">正在逐行预审…</div>}

      {preview && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span className="text-[13px] text-[var(--color-stone)]">
              工作表「{preview.sheet_name}」共 {preview.rows?.length ?? 0} 行 ·
              通过 {(preview.counts?.skip ?? 0) + (preview.counts?.ok ?? 0)} ·
              需补 {preview.counts?.warn ?? 0} · 不通过 {preview.counts?.bad ?? 0}
            </span>
            <Button
              type="primary"
              icon={<DownloadOutlined />}
              onClick={() => void handleDownload()}
              loading={downloading}
              disabled={(preview.rows?.length ?? 0) === 0}
            >
              下载预审回填表
            </Button>
          </div>
          <Table<PlanReviewRow>
            size="small"
            columns={rowColumns}
            dataSource={preview.rows ?? []}
            rowKey={(record) => `${record.row_number}`}
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            scroll={{ x: 1200 }}
          />
        </div>
      )}
    </div>
  )
}
