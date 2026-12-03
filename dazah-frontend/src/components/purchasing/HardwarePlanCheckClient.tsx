'use client'

import { useState } from 'react'
import { App, Button, Spin, Table, Tag, Upload } from 'antd'
import type { TableProps, UploadProps } from 'antd'
import {
  DownloadOutlined,
  InboxOutlined,
  ReloadOutlined,
  TableOutlined,
  UploadOutlined,
} from '@ant-design/icons'
import {
  checkHardwarePlanStock,
  downloadHardwarePlanResult,
} from '@/actions/purchasing'
import { getUserErrorMessage } from '@/lib/user-error'
import type { HardwarePlanCheckResult, HardwarePlanGroupRow } from '@/types/purchasing'

const { Dragger } = Upload
const ACCEPTED = '.xlsx,.xls'
const MAX_SIZE_MB = 20
const IN_STOCK_ROW_CLASS = 'hardware-plan-in-stock-row'

const statusTags: Record<string, { label: string; color: string }> = {
  enough: { label: '库存充足', color: 'success' },
  partial: { label: '部分库存', color: 'warning' },
  no_stock: { label: '无库存', color: 'default' },
  unit_mismatch: { label: '单位不一致', color: 'warning' },
  unverified: { label: '未核对', color: 'default' },
}

function formatSyncedTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '-'
  const pad = (part: number) => String(part).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`
}

function buildSummary(result: HardwarePlanCheckResult): string {
  const counts = [
    `库存充足 ${result.enough_groups ?? 0}`,
    `部分采购 ${result.partial_groups ?? 0}`,
    `无库存 ${result.no_stock_groups ?? 0}`,
    `单位不一致 ${result.unit_mismatch_groups ?? 0}`,
    `未核对 ${result.unverified_groups ?? 0}`,
  ].join('、')
  const summary = `明细 ${result.total_rows ?? 0} 行，汇总 ${
    result.group_count ?? 0
  } 项（${counts}）；库存数据截至 ${formatSyncedTime(result.stock_synced_at)}`
  const unsynced = result.unsynced_locations ?? []
  if (unsynced.length === 0) return summary
  return `${summary}；未同步地点：${unsynced.join('、')}`
}

function downloadBase64(base64: string, filename: string) {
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

export function HardwarePlanCheckClient() {
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [result, setResult] = useState<HardwarePlanCheckResult | null>(null)
  const [checking, setChecking] = useState(false)
  const [exporting, setExporting] = useState(false)
  // 失败原因留在页面上，直到下一次核对；弹出的提示几秒后就消失了。
  const [failureText, setFailureText] = useState<string | null>(null)

  const fail = (text: string) => {
    setFailureText(text)
    message.error(text)
  }

  const runCheck = async (nextFile: File) => {
    setChecking(true)
    setFailureText(null)
    setResult(null)
    try {
      const formData = new FormData()
      formData.append('file', nextFile)
      const response = await checkHardwarePlanStock(formData)
      // 结构化结果里的 data 是接口响应外壳，核对结果在它的 data 里。
      const payload = response.ok ? response.data?.data : null
      if (!payload) {
        fail(response.ok ? '库存核对结果无法解析' : response.message)
        return
      }
      setResult(payload)
    } catch (error) {
      // 核对不落库：未知异常直接提示重试，不引导去查业务记录。
      fail(getUserErrorMessage(error, '库存核对未完成，请稍后重试'))
    } finally {
      setChecking(false)
    }
  }

  const handleDownload = async () => {
    if (!file) return
    setExporting(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      const download = await downloadHardwarePlanResult(formData)
      if (!download.ok) {
        fail(download.message)
        return
      }
      downloadBase64(download.base64, download.filename)
    } catch (error) {
      fail(getUserErrorMessage(error, '核对结果下载失败，请稍后重试'))
    } finally {
      setExporting(false)
    }
  }

  const beforeUpload: UploadProps['beforeUpload'] = (nextFile) => {
    const name = nextFile.name.toLowerCase()
    if (!name.endsWith('.xlsx') && !name.endsWith('.xls')) {
      message.error('请上传 xlsx 或 xls 格式的五金月计划')
      return Upload.LIST_IGNORE
    }
    if (nextFile.size > MAX_SIZE_MB * 1024 * 1024) {
      message.error(`表格不能超过 ${MAX_SIZE_MB}MB`)
      return Upload.LIST_IGNORE
    }
    setFile(nextFile)
    void runCheck(nextFile)
    return Upload.LIST_IGNORE
  }

  const columns: TableProps<HardwarePlanGroupRow>['columns'] = [
    { title: '物料编码', dataIndex: 'material_code', key: 'material_code', width: 110 },
    {
      title: '物料描述',
      dataIndex: 'material_name',
      key: 'material_name',
      width: 220,
      ellipsis: true,
    },
    {
      title: '规格型号',
      key: 'specs',
      width: 180,
      ellipsis: true,
      render: (_, record) => (record.specs ?? []).join('、'),
    },
    { title: '单位', dataIndex: 'unit', key: 'unit', width: 70 },
    {
      title: '合计请购数量',
      dataIndex: 'requested_quantity',
      key: 'requested_quantity',
      width: 110,
      align: 'right',
    },
    {
      title: '申购部门',
      key: 'departments',
      width: 200,
      ellipsis: true,
      render: (_, record) => (record.departments ?? []).join('、'),
    },
    {
      title: '建议采购数量',
      dataIndex: 'suggested_purchase',
      key: 'suggested_purchase',
      width: 110,
      align: 'right',
    },
    {
      title: '库存情况',
      dataIndex: 'stock_remark',
      key: 'stock_remark',
      fixed: 'right',
      width: 340,
      render: (_, record) => {
        const meta = statusTags[record.stock_status] ?? {
          label: record.stock_status,
          color: 'default',
        }
        const remark =
          record.stock_remark === meta.label ? '' : record.stock_remark
        return (
          <span>
            <Tag color={meta.color}>{meta.label}</Tag>
            {remark}
          </span>
        )
      },
    },
  ]

  const hasStock = (status: string) => status === 'enough' || status === 'partial'

  return (
    <div className="space-y-4">
      <style jsx global>{`
        .hardware-plan-in-stock-row > td {
          background: var(--color-error-soft) !important;
        }
      `}</style>
      <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
        <Dragger
          accept={ACCEPTED}
          beforeUpload={beforeUpload}
          showUploadList={false}
          disabled={checking || exporting}
          maxCount={1}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">
            {checking
              ? `正在核对「${file?.name ?? ''}」…`
              : file
                ? `${file.name}（点击或拖拽可重新选择）`
                : '点击或拖拽五金月计划到此处'}
          </p>
          {!file && !checking ? (
            <p className="ant-upload-hint">支持 xlsx、xls 格式，不超过 20MB</p>
          ) : null}
        </Dragger>
        {!file && !checking && !failureText ? (
          <div className="mt-4 grid gap-3 sm:grid-cols-3">
            {[
              { icon: <UploadOutlined />, title: '上传月计划' },
              { icon: <TableOutlined />, title: '自动比对各车间库存' },
              { icon: <DownloadOutlined />, title: '下载核对结果' },
            ].map((step) => (
              <div
                key={step.title}
                className="flex items-center gap-3 rounded-[10px] border border-[var(--color-hairline-soft)] bg-[var(--color-surface-soft)] px-4 py-3"
              >
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--color-primary-soft)] text-[var(--color-primary)]">
                  {step.icon}
                </span>
                <span className="text-[13px] text-[var(--color-steel)]">
                  {step.title}
                </span>
              </div>
            ))}
          </div>
        ) : null}
        {file && !checking ? (
          <div className="mt-3 flex flex-wrap items-center justify-end gap-3">
            {failureText ? (
              <span className="text-[var(--color-error)]">{failureText}</span>
            ) : null}
            {result ? (
              <Button
                type="primary"
                icon={<DownloadOutlined />}
                loading={exporting}
                onClick={() => void handleDownload()}
              >
                下载核对结果
              </Button>
            ) : null}
            {failureText ? (
              <Button icon={<ReloadOutlined />} onClick={() => void runCheck(file)}>
                重新核对
              </Button>
            ) : null}
          </div>
        ) : null}
      </section>

      {checking ? (
        <section className="flex items-center justify-center gap-2 rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-6">
          <Spin />
          <span>正在核对库存</span>
        </section>
      ) : null}

      {result ? (
        <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
          <p className="mb-3 text-[13px] text-[var(--color-steel)]">
            {buildSummary(result)}
          </p>
          <Table<HardwarePlanGroupRow>
            columns={columns}
            dataSource={result.rows ?? []}
            rowKey={(record) =>
              `${record.material_code}|${record.unit}|${record.row_numbers?.[0] ?? 0}`
            }
            rowClassName={(record) =>
              hasStock(record.stock_status) ? IN_STOCK_ROW_CLASS : ''
            }
            size="small"
            bordered
            pagination={{
              defaultPageSize: 50,
              showSizeChanger: true,
              pageSizeOptions: [20, 50, 100, 200],
            }}
            scroll={{ x: 'max-content' }}
          />
        </section>
      ) : null}
    </div>
  )
}
