'use client'

import { useMemo, useState } from 'react'
import { App, Button, Select, Space, Table, Tag, Upload } from 'antd'
import type { TableProps, UploadProps } from 'antd'
import {
  DownloadOutlined,
  InboxOutlined,
  ReloadOutlined,
} from '@ant-design/icons'
import {
  downloadFillReview,
  previewMaterialPriceFill,
  previewPlanReview,
} from '@/actions/purchasing'
import type {
  MaterialPriceFillMapping,
  MaterialPriceFillPreview,
  MaterialPriceFillRow,
  PlanReviewPreview,
  PlanReviewRow,
} from '@/types/purchasing'

const { Dragger } = Upload
const ACCEPTED = '.xlsx,.xlsm'
const MAX_SIZE_MB = 20

const sourceLabels: Record<string, { label: string; color: string }> = {
  live: { label: '实时入库', color: 'success' },
  history: { label: '历史价（含税）', color: 'processing' },
  name_fuzzy: { label: '名称匹配', color: 'warning' },
  unmatched: { label: '未匹配', color: 'default' },
}

function downloadBinary(base64: string, filename: string, contentType: string) {
  const binary = window.atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  const blob = new Blob([bytes], { type: contentType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

type MergedResultRow = {
  rowNumber: number
  fill: MaterialPriceFillRow | null
  review: PlanReviewRow | null
}

const mergedColumns: TableProps<MergedResultRow>['columns'] = [
  {
    title: '行号',
    key: 'row_number',
    width: 70,
    render: (_, row) => row.rowNumber,
  },
  {
    title: '物料编码',
    key: 'material_code',
    width: 110,
    render: (_, row) => row.fill?.material_code ?? '-',
  },
  {
    title: '物料名称',
    key: 'material_name',
    width: 200,
    ellipsis: true,
    render: (_, row) => row.fill?.material_name ?? '-',
  },
  {
    title: '匹配编码',
    key: 'matched_code',
    width: 110,
    render: (_, row) => row.fill?.matched_code ?? '-',
  },
  {
    title: '单位',
    key: 'material_unit',
    width: 70,
    render: (_, row) => row.fill?.material_unit ?? '-',
  },
  {
    title: '单价',
    key: 'unit_price',
    width: 170,
    align: 'right',
    render: (_, row) => {
      const fill = row.fill
      if (!fill) return '-'
      if (fill.unit_price) {
        const price = `${Number(fill.unit_price).toFixed(2)}${
          fill.unit ? ` / ${fill.unit}` : ''
        }`
        const meta = sourceLabels[fill.source] ?? { label: fill.source, color: 'default' }
        return (
          <Space size={4}>
            <span>{price}</span>
            <Tag color={meta.color}>{meta.label}</Tag>
          </Space>
        )
      }
      if (fill.message) {
        return <span className="whitespace-normal">{fill.message}</span>
      }
      return '-'
    },
  },
  {
    title: '缺项/问题',
    key: 'issues',
    render: (_, row) => {
      const issues = row.review?.issues ?? []
      return issues.length > 0 ? (
        <span className="whitespace-normal">{issues.join('；')}</span>
      ) : (
        '-'
      )
    },
  },
]

/**
 * 补价 + 预审合并面板：一次上传同时出补价匹配与阀门法兰预审，结果按行号合并成
 * 一张表（非阀门法兰行预审列显示"-"）；两半独立解析互不影响，补价失败时只显示
 * 预审行，反之亦然。
 */
export function MaterialPriceFillReviewPanel() {
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [fillPreview, setFillPreview] = useState<MaterialPriceFillPreview | null>(null)
  const [reviewPreview, setReviewPreview] = useState<PlanReviewPreview | null>(null)
  const [fillParsing, setFillParsing] = useState(false)
  const [reviewParsing, setReviewParsing] = useState(false)
  const [fillGenerating, setFillGenerating] = useState(false)
  const mapping = fillPreview?.mapping ?? null
  const busy = fillParsing || reviewParsing || fillGenerating

  const mergedRows = useMemo<MergedResultRow[]>(() => {
    const reviewByRow = new Map<number, PlanReviewRow>()
    for (const row of reviewPreview?.rows ?? []) {
      reviewByRow.set(row.row_number, row)
    }
    if (fillPreview) {
      return (fillPreview.rows ?? []).map((fill) => ({
        rowNumber: fill.row_number,
        fill,
        review: reviewByRow.get(fill.row_number) ?? null,
      }))
    }
    return (reviewPreview?.rows ?? []).map((review) => ({
      rowNumber: review.row_number,
      fill: null,
      review,
    }))
  }, [fillPreview, reviewPreview])

  const runFillPreview = async (
    nextFile: File,
    nextMapping: MaterialPriceFillMapping | null,
    sheetName?: string,
  ) => {
    setFillParsing(true)
    try {
      const formData = new FormData()
      formData.append('file', nextFile)
      if (nextMapping) formData.append('mapping', JSON.stringify(nextMapping))
      if (sheetName) formData.append('sheet_name', sheetName)
      const response = await previewMaterialPriceFill(formData)
      if (response.code !== 200 || !response.data) {
        message.error(response.message || '表格解析失败')
        setFillPreview(null)
        return
      }
      setFillPreview(response.data)
    } catch {
      message.error('表格解析失败，请稍后重试')
    } finally {
      setFillParsing(false)
    }
  }

  const runReviewPreview = async (nextFile: File) => {
    setReviewParsing(true)
    try {
      const formData = new FormData()
      formData.append('file', nextFile)
      const response = await previewPlanReview(formData)
      if (!response.ok) {
        message.error(response.message || '申购单预审失败')
        setReviewPreview(null)
        return
      }
      const payload = response.data
      if (payload.code !== 200 || !payload.data) {
        message.error(payload.message || '申购单预审失败')
        setReviewPreview(null)
        return
      }
      setReviewPreview(payload.data)
    } catch {
      message.error('申购单预审失败，请稍后重试')
    } finally {
      setReviewParsing(false)
    }
  }

  const beforeUpload: UploadProps['beforeUpload'] = (nextFile) => {
    const name = nextFile.name.toLowerCase()
    if (!name.endsWith('.xlsx') && !name.endsWith('.xlsm')) {
      message.error('仅支持 .xlsx / .xlsm 表格')
      return Upload.LIST_IGNORE
    }
    if (nextFile.size > MAX_SIZE_MB * 1024 * 1024) {
      message.error(`表格不能超过 ${MAX_SIZE_MB}MB`)
      return Upload.LIST_IGNORE
    }
    setFile(nextFile)
    setFillPreview(null)
    setReviewPreview(null)
    void runFillPreview(nextFile, null)
    void runReviewPreview(nextFile)
    return Upload.LIST_IGNORE
  }

  const updateMapping = (patch: Partial<MaterialPriceFillMapping>) => {
    if (!mapping || !file) return
    void runFillPreview(file, { ...mapping, ...patch })
  }

  const handleFillDownload = async () => {
    if (!file || !mapping || fillPreview?.mapping_issue || !reviewPreview) return
    setFillGenerating(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('mapping', JSON.stringify(mapping))
      formData.append('only_blank', 'true')
      const result = await downloadFillReview(formData)
      if (!result.ok) {
        message.error(result.message)
        return
      }
      downloadBinary(result.base64, result.filename, result.contentType)
      message.success(
        `已填入 ${result.filledCount} 个单价，预审结论已写入同一文件`,
      )
    } catch {
      message.error('生成失败，请稍后重试')
    } finally {
      setFillGenerating(false)
    }
  }

  const columnOptions = (fillPreview?.headers ?? []).map((title, index) => ({
    label: title ? `${index + 1}. ${title}` : `${index + 1} 列`,
    value: index + 1,
  }))

  return (
    <div className="space-y-4">
      <ul className="m-0 list-none space-y-1 rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] px-4 py-3 text-[13px] text-[var(--color-stone)]">
        <li>
          上传表格后同时进行补价匹配与阀门法兰预审，结果按行号合并为一张表（非阀门法兰行预审列显示“-”）；支持 .xlsx / .xlsm 文件
        </li>
        <li>
          仅审核阀门与法兰行，其余物料行不预审、结论留空：阀门需公称压力+DN+执行标准；法兰需类型/DN/压力/密封面/材质/执行标准（WN/SO 只收 20# 锻钢或 A105）；阀门法兰不论有无编码一律按新标准审核
        </li>
        <li>
          中文描述与缩写等价：直径/通径=DN、公称压力=PN、国标=GB、凸面/平面=密封面、不锈钢=材质
        </li>
        <li>结论颜色：绿色=通过可直接下单/询价，黄色=缺项待补（附照抄补法）</li>
        <li>
          生成并下载 = 单个文件：在原表副本回填单价并追加「缺项/问题」一列（无缺项留空、底色区分通过），文件名为「补价预审_原表名.xlsx」
        </li>
      </ul>

      <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
        <Dragger
          accept={ACCEPTED}
          maxCount={1}
          beforeUpload={beforeUpload}
          showUploadList={false}
          disabled={busy}
        >
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">
            {file
              ? `${file.name}（点击可重新选择）`
              : '点击或拖拽表格到此处：同时补价 + 预审'}
          </p>
          <p className="ant-upload-hint">单次一个文件，最大 {MAX_SIZE_MB}MB</p>
        </Dragger>
        {reviewParsing && <p className="mt-2 text-[13px]">正在逐行预审…</p>}
      </section>

      {(fillPreview || reviewPreview) && (
        <section className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[13px] text-[var(--color-stone)]">
              {fillPreview && (
                <span>
                  补价：数据 {fillPreview.total_rows} · 已匹配{' '}
                  <span className="font-medium text-[var(--color-success)]">
                    {fillPreview.matched_rows}
                  </span>{' '}
                  · 未匹配 {fillPreview.unmatched_rows}
                </span>
              )}
              {reviewPreview && (
                <span>
                  预审：通过{' '}
                  {(reviewPreview.counts?.skip ?? 0) + (reviewPreview.counts?.ok ?? 0)} ·
                  需补 {reviewPreview.counts?.warn ?? 0} · 不通过{' '}
                  {reviewPreview.counts?.bad ?? 0}
                </span>
              )}
            </div>
            <Space>
              <Button
                icon={<ReloadOutlined />}
                loading={fillParsing}
                disabled={reviewParsing || fillGenerating || !file}
                onClick={() => file && void runFillPreview(file, mapping)}
              >
                重新匹配
              </Button>
              <Button
                type="primary"
                icon={<DownloadOutlined />}
                loading={fillGenerating}
                disabled={
                  fillParsing ||
                  !mapping?.price_column ||
                  !!fillPreview?.mapping_issue ||
                  !reviewPreview
                }
                onClick={() => void handleFillDownload()}
              >
                生成并下载
              </Button>
            </Space>
          </div>

          {fillPreview && (
            <div className="mb-3 grid gap-3 border-t border-[var(--color-hairline-soft)] pt-3 sm:grid-cols-2 xl:grid-cols-5">
              <label className="text-[13px]">
                <span className="mb-1 block text-[var(--color-steel)]">
                  工作表
                </span>
                <Select
                  aria-label="工作表"
                  className="w-full"
                  value={mapping?.sheet_name}
                  options={(fillPreview.sheet_names ?? [fillPreview.mapping.sheet_name]).map(
                    (name) => ({ label: name, value: name }),
                  )}
                  disabled={busy}
                  onChange={(value) => file && void runFillPreview(file, null, value)}
                />
              </label>
              <label className="text-[13px]">
                <span className="mb-1 block text-[var(--color-steel)]">
                  物料编码列
                </span>
                <Select
                  aria-label="物料编码列"
                  className="w-full"
                  allowClear
                  value={mapping?.code_column ?? undefined}
                  disabled={busy}
                  options={columnOptions}
                  onChange={(value) =>
                    updateMapping({ code_column: value ?? null })
                  }
                />
              </label>
              <label className="text-[13px]">
                <span className="mb-1 block text-[var(--color-steel)]">
                  物料名称列
                </span>
                <Select
                  aria-label="物料名称列"
                  className="w-full"
                  allowClear
                  value={mapping?.name_column ?? undefined}
                  disabled={busy}
                  options={columnOptions}
                  onChange={(value) =>
                    updateMapping({ name_column: value ?? null })
                  }
                />
              </label>
              <label className="text-[13px]">
                <span className="mb-1 block text-[var(--color-steel)]">
                  单价列
                </span>
                <Select
                  aria-label="单价列"
                  className="w-full"
                  allowClear
                  value={mapping?.price_column ?? undefined}
                  disabled={busy}
                  options={columnOptions}
                  onChange={(value) =>
                    updateMapping({ price_column: value ?? null })
                  }
                />
              </label>
              <label className="text-[13px]">
                <span className="mb-1 block text-[var(--color-steel)]">
                  计价单位列
                </span>
                <Select
                  aria-label="计价单位列"
                  className="w-full"
                  value={mapping?.unit_column ?? undefined}
                  options={columnOptions}
                  disabled={busy}
                  onChange={(value) => updateMapping({ unit_column: value })}
                />
              </label>
            </div>
          )}
          {fillPreview?.mapping_issue && (
            <p role="status" className="mb-3 text-[13px] text-[var(--color-steel)]">
              {fillPreview.mapping_issue}
            </p>
          )}

          <Table<MergedResultRow>
            columns={mergedColumns}
            dataSource={mergedRows}
            rowKey="rowNumber"
            loading={fillParsing || reviewParsing}
            size="small"
            bordered
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            scroll={{ x: 1400 }}
          />
        </section>
      )}
    </div>
  )
}
