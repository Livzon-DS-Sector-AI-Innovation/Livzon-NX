'use client'

import { useState } from 'react'
import {
  App,
  Button,
  Card,
  Descriptions,
  Select,
  Space,
  Table,
  Tag,
  Upload,
} from 'antd'
import type { TableProps, UploadProps } from 'antd'
import { ImportOutlined, UndoOutlined } from '@ant-design/icons'
import {
  importPriceHistory,
  previewPriceHistoryImport,
} from '@/actions/purchasing'
import type {
  PriceImportPreview,
  PriceImportPreviewSheet,
  PriceImportResult,
} from '@/types/purchasing'

const MAX_SIZE_MB = 25

const recognizedByLabels: Record<string, { label: string; color: string }> = {
  rules: { label: '表头识别', color: 'success' },
  ai: { label: 'AI 识别', color: 'processing' },
  manual: { label: '按确认结果', color: 'default' },
}

const roleLabels: Record<string, string> = {
  material_code: '物料编码',
  material_name: '物料名称',
  material_alias: '物料别名',
  unit_price: '单价',
  quantity: '数量',
  received_quantity: '收入数量',
  returned_quantity: '退货数量',
  amount: '金额',
  unit: '单位',
  supplier_name: '供应商',
  department: '部门',
  sub_inventory: '仓库',
  batch_no: '批次',
  doc_no: '单据号',
  data_date: '日期',
  material_category: '物料类别',
  cost_category: '成本类别',
}

const yearOptions = Array.from({ length: 8 }, (_, index) => {
  const year = 2020 + index
  return { label: `${year}年`, value: year }
})

type SheetYearChoice = Record<string, number>

function buildSheetPlan(
  sheets: PriceImportPreviewSheet[],
  years: SheetYearChoice,
): string {
  const plan = sheets.map((sheet) => ({
    sheet_name: sheet.sheet_name,
    header_row: sheet.header_row,
    year: sheet.year ?? years[sheet.sheet_name] ?? null,
    columns: sheet.columns,
  }))
  return JSON.stringify(plan)
}

type SampleRow = {
  key: string
  material_code: string
  material_name: string
  unit: string
  unit_price: string
  quantity: string
  amount: string
}

const sampleColumns: TableProps<SampleRow>['columns'] = [
  { title: '物料编码', dataIndex: 'material_code', width: 120 },
  { title: '物料名称', dataIndex: 'material_name', ellipsis: true },
  { title: '单位', dataIndex: 'unit', width: 70 },
  { title: '单价', dataIndex: 'unit_price', width: 100, align: 'right' },
  { title: '数量', dataIndex: 'quantity', width: 90, align: 'right' },
  { title: '金额', dataIndex: 'amount', width: 110, align: 'right' },
]

function SheetCard({
  sheet,
  year,
  onYearChange,
}: {
  sheet: PriceImportPreviewSheet
  year?: number
  onYearChange: (sheetName: string, year: number) => void
}) {
  const badge = recognizedByLabels[sheet.recognized_by] ?? {
    label: sheet.recognized_by,
    color: 'default',
  }
  return (
    <div className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <Space size={8}>
          <span className="text-[15px] font-semibold text-[var(--color-charcoal)]">
            {sheet.sheet_name}
          </span>
          <Tag color={badge.color}>{badge.label}</Tag>
          <Tag>{sheet.record_count} 行</Tag>
        </Space>
        {sheet.year === null && (
          <Space size={6}>
            <span className="text-[13px] text-[var(--color-warning)]">
              未识别年度，请选择
            </span>
            <Select
              size="small"
              placeholder="年度"
              value={year}
              options={yearOptions}
              onChange={(value) => onYearChange(sheet.sheet_name, value)}
              style={{ width: 110 }}
            />
          </Space>
        )}
        {sheet.year !== null && <Tag color="blue">{sheet.year} 年</Tag>}
      </div>
      <Descriptions
        size="small"
        column={1}
        items={[
          {
            key: 'mapping',
            label: '识别列',
            children: (
              <Space size={[4, 4]} wrap>
                {Object.entries(sheet.columns).map(([role, column]) => (
                  <Tag key={role}>
                    {roleLabels[role] ?? role} → 第 {column} 列{' '}
                    {sheet.headers?.[column - 1] || ''}
                  </Tag>
                ))}
              </Space>
            ),
          },
        ]}
      />
      {(sheet.samples ?? []).length > 0 && (
        <Table<SampleRow>
          size="small"
          columns={sampleColumns}
          dataSource={(sheet.samples ?? []).map((row, index) => ({
            key: `${sheet.sheet_name}-${index}`,
            ...row,
          }))}
          pagination={false}
          className="mt-2"
        />
      )}
    </div>
  )
}

export function ProcurementPriceImportSettings() {
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<PriceImportPreview | null>(null)
  const [result, setResult] = useState<PriceImportResult | null>(null)
  const [parsing, setParsing] = useState(false)
  const [importing, setImporting] = useState(false)
  const [years, setYears] = useState<SheetYearChoice>({})

  const runPreview = async (nextFile: File) => {
    setParsing(true)
    setResult(null)
    try {
      const formData = new FormData()
      formData.append('file', nextFile)
      const response = await previewPriceHistoryImport(formData)
      if (!response.ok) {
        message.error(response.message || '历史价格解析失败')
        setPreview(null)
        return
      }
      const payload = response.data
      if (payload.code !== 200 || !payload.data) {
        message.error(payload.message || '历史价格解析失败')
        setPreview(null)
        return
      }
      setPreview(payload.data)
      setYears({})
    } catch {
      message.error('历史价格解析失败，请稍后重试')
    } finally {
      setParsing(false)
    }
  }

  const beforeUpload: UploadProps['beforeUpload'] = (nextFile) => {
    const name = nextFile.name.toLowerCase()
    if (!name.endsWith('.xls') && !name.endsWith('.xlsx') && !name.endsWith('.xlsm')) {
      message.error('仅支持 .xls / .xlsx 表格')
      return Upload.LIST_IGNORE
    }
    if (nextFile.size > MAX_SIZE_MB * 1024 * 1024) {
      message.error(`表格不能超过 ${MAX_SIZE_MB}MB`)
      return Upload.LIST_IGNORE
    }
    setFile(nextFile)
    setPreview(null)
    void runPreview(nextFile)
    return Upload.LIST_IGNORE
  }

  const missingYear = (preview?.sheets ?? []).some(
    (sheet) => sheet.year === null && !years[sheet.sheet_name]
  )

  const handleImport = async () => {
    if (!file || !preview) return
    if (missingYear) {
      message.error('请先为未识别年度的工作表选择年度')
      return
    }
    setImporting(true)
    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('sheet_plan', buildSheetPlan(preview.sheets ?? [], years))
      const outcome = await importPriceHistory(formData)
      if (!outcome.ok) {
        message.error(outcome.message)
        return
      }
      setResult(outcome.result)
      message.success(
        `已导入 ${outcome.result.total_records} 行（新增 ${outcome.result.inserted}，覆盖 ${outcome.result.updated}）`,
      )
    } catch {
      message.error('历史价格导入失败，请稍后重试')
    } finally {
      setImporting(false)
    }
  }

  const changeYear = (sheetName: string, year: number) => {
    setYears((current) => ({ ...current, [sheetName]: year }))
  }

  return (
    <Card title="历史价格导入" bordered={false}>
      <div className="space-y-4">
        <Upload.Dragger
          accept=".xls,.xlsx,.xlsm"
          maxCount={1}
          beforeUpload={beforeUpload}
          showUploadList={false}
          disabled={parsing || importing}
        >
          <p className="ant-upload-text">
            {file ? file.name : '点击或拖拽价格表格到此处（.xls / .xlsx）'}
          </p>
          <p className="ant-upload-hint">单次一个文件，最大 {MAX_SIZE_MB}MB</p>
        </Upload.Dragger>

        {parsing && <div className="text-[13px]">正在识别表格…</div>}

        {preview && (
          <div className="space-y-3">
            {(preview.sheets ?? []).map((sheet) => (
              <SheetCard
                key={sheet.sheet_name}
                sheet={sheet}
                year={years[sheet.sheet_name]}
                onYearChange={changeYear}
              />
            ))}
            {(preview.skipped_sheets ?? []).length > 0 && (
              <div className="rounded-[12px] border border-[var(--color-hairline)] p-3 text-[13px] text-[var(--color-stone)]">
                {(preview.skipped_sheets ?? []).map((line) => (
                  <div key={line}>{line}</div>
                ))}
              </div>
            )}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <span className="text-[13px] text-[var(--color-stone)]">
                共 {preview.total_records} 行 · 预计新增 {preview.estimated_new} ·
                覆盖 {preview.estimated_update}
                {preview.ai_used ? ' · 表头由 AI 识别' : ''}
              </span>
              <Space>
                <Button
                  icon={<UndoOutlined />}
                  onClick={() => void runPreview(file!)}
                  loading={parsing}
                >
                  重新识别
                </Button>
                <Button
                  type="primary"
                  icon={<ImportOutlined />}
                  onClick={() => void handleImport()}
                  loading={importing}
                  disabled={preview.total_records === 0 || missingYear}
                >
                  确认导入
                </Button>
              </Space>
            </div>
          </div>
        )}

        {result && (
          <div className="rounded-[12px] border border-[var(--color-hairline)] bg-[var(--color-surface-soft)] p-4 text-[13px]">
            <div>
              已写入 {result.total_records} 行：新增 {result.inserted}，覆盖{' '}
              {result.updated}
              {result.ai_used ? ' · 表头由 AI 识别' : ''}
            </div>
            {(result.skipped_sheets ?? []).map((line) => (
              <div key={line} className="text-[var(--color-stone)]">
                {line}
              </div>
            ))}
          </div>
        )}
      </div>
    </Card>
  )
}
