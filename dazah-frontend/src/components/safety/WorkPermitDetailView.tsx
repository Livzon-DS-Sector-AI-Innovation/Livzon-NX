'use client'

/**
 * 作业票详情（只读）：票面信息 + 审批步骤（含手写签名图）+ 交底 +
 * 气体分析/监测 + 措施签字 + 流转日志 + PDF 下载。
 *
 * 数据来自妙搭 OpenAPI（含签名图 base64）；本平台不提供任何写操作。
 */

import { useCallback, useMemo, useState } from 'react'
import {
  Button,
  Card,
  Descriptions,
  Empty,
  message,
  Space,
  Table,
  Tag,
  Timeline,
  Typography,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import Link from 'next/link'

import { WORK_PERMITS_PAGE_KEY, workPermitPdfUrl } from '@/lib/work-permit-api'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import PlatformNotice from '@/components/shared/PlatformNotice'
import {
  permitStatusLabel,
  permitTypeLabel,
  stepStatusLabel,
} from './workPermitConstants'
import { RISK_IDENTIFICATION_OPTIONS } from './workPermitOptions'

type StepItem = {
  step_order: number
  step_name: string
  approver_name: string | null
  sign_mode: string | null
  status: string
  status_label: string | null
  comment: string | null
  signed_at: string | null
  signature_url: string | null
}

type MeasureSignItem = {
  id: string | null
  section_key: string | null
  item_index: number | null
  label: string | null
  measure_text: string | null
  signer_kind: string | null
  signer_name: string | null
  cert_no: string | null
  status: string | null
  signed_at: string | null
  signature_url: string | null
}

type LogItem = {
  action: string | null
  operator_id: string | null
  detail: string | null
  created_at: string | null
}

export type MiaoPermitDetailShape = {
  id: string
  permit_no: string
  permit_type: string
  permit_type_label: string | null
  status: string
  status_label: string | null
  applicant_unit: string | null
  work_unit: string | null
  content: string | null
  location: string | null
  planned_start: string | null
  planned_end: string | null
  created_at_miao: string | null
  applicant_name: string | null
  current_step: number | null
  steps: StepItem[]
  guardian_name: string | null
  form_data: Record<string, string>
  risk_selected: number[]
  measures: Record<string, number[]>
  gas_records: Record<string, unknown>[]
  measure_signs: MeasureSignItem[]
  logs: LogItem[]
}

const STATUS_COLORS: Record<string, string> = {
  draft: 'default',
  signing: 'gold',
  pending: 'blue',
  approved: 'green',
  rejected: 'red',
  completed: 'cyan',
  cancelled: 'default',
}

const SECTION_LABELS: Record<string, string> = {
  processRisk: '工艺风险',
  constructionRisk: '施工风险',
}

const SIGNER_KIND_LABELS: Record<string, string> = {
  person: '人员库',
  external: '手填',
  user: '通讯录',
}

function fmtTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '-'
  return date.toLocaleString('zh-CN', { hour12: false })
}

function SignatureImage({ url }: { url: string | null }) {
  if (!url) return <Typography.Text type="secondary">未签</Typography.Text>
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={url} alt="手写签名" style={{ height: 36 }} />
  )
}

function parseJsonRows(text: string | undefined): Record<string, unknown>[] {
  if (!text) return []
  try {
    const parsed = JSON.parse(text)
    return Array.isArray(parsed)
      ? parsed.filter((item) => typeof item === 'object' && item !== null)
      : []
  } catch {
    return []
  }
}

export function WorkPermitDetailView({
  initialDetail,
}: {
  initialDetail: MiaoPermitDetailShape
}) {
  const permissions = usePagePermissions(WORK_PERMITS_PAGE_KEY)
  const [detail] = useState(initialDetail)
  const [downloading, setDownloading] = useState(false)

  const gasRows = useMemo(
    () => parseJsonRows(detail.form_data['gasRows']),
    [detail.form_data]
  )
  const handoverItems = useMemo(
    () => parseJsonRows(detail.form_data['handover.items']),
    [detail.form_data]
  )

  // 措施填空（measure.<分组>.<序号>.fill*）按分组汇总显示
  const measureFills = useMemo(() => {
    const grouped: Record<string, { index: number; fills: string }[]> = {}
    for (const [key, value] of Object.entries(detail.form_data)) {
      const match = key.match(/^measure\.([^.]+)\.(\d+)\.fill(?:\.\d+)?$/)
      if (!match || !value) continue
      const [, section, indexText] = match
      const list = grouped[section] ?? (grouped[section] = [])
      const index = Number(indexText)
      const existing = list.find((item) => item.index === index)
      if (existing) {
        existing.fills += ` / ${value}`
      } else {
        list.push({ index, fills: value })
      }
    }
    return grouped
  }, [detail.form_data])

  const handleDownloadPdf = useCallback(async () => {
    setDownloading(true)
    try {
      const response = await fetch(workPermitPdfUrl(detail.id), {
        headers: { 'X-Dazah-Page-Key': WORK_PERMITS_PAGE_KEY },
      })
      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as
          | { message?: string }
          | null
        message.error(body?.message ?? 'PDF 下载失败')
        return
      }
      const blob = await response.blob()
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `${detail.permit_no}.pdf`
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      URL.revokeObjectURL(url)
    } catch {
      message.error('PDF 下载失败')
    } finally {
      setDownloading(false)
    }
  }, [detail.id, detail.permit_no])

  const measureSignColumns: ColumnsType<MeasureSignItem> = useMemo(
    () => [
      {
        title: '分组',
        dataIndex: 'section_key',
        width: 100,
        render: (value: string | null) =>
          SECTION_LABELS[value ?? ''] ?? value ?? '-',
      },
      {
        title: '签字栏',
        dataIndex: 'label',
        width: 150,
        render: (value: string | null) => value || '-',
      },
      {
        title: '条文原文',
        dataIndex: 'measure_text',
        ellipsis: true,
        render: (value: string | null) => value || '-',
      },
      {
        title: '签字人',
        dataIndex: 'signer_name',
        width: 130,
        render: (value: string | null, row) =>
          value
            ? `${value}（${SIGNER_KIND_LABELS[row.signer_kind ?? ''] ?? row.signer_kind ?? '-'}）`
            : '-',
      },
      {
        title: '签字时间',
        dataIndex: 'signed_at',
        width: 160,
        render: (value: string | null) => fmtTime(value),
      },
      {
        title: '手写签名',
        dataIndex: 'signature_url',
        width: 120,
        render: (value: string | null) => <SignatureImage url={value} />,
      },
    ],
    []
  )

  const gasColumns: ColumnsType<Record<string, unknown>> = useMemo(
    () => [
      {
        title: '取样时间',
        dataIndex: 'sampleTime',
        width: 150,
        render: (value: unknown) => String(value || '-'),
      },
      {
        title: '代表性气体',
        dataIndex: 'representativeGas',
        render: (value: unknown) => String(value || '-'),
      },
      {
        title: '分析结果',
        dataIndex: 'analysisResult',
        render: (value: unknown) => String(value || '-'),
      },
      {
        title: '分析人',
        dataIndex: 'analystName',
        width: 100,
        render: (value: unknown) => String(value || '-'),
      },
    ],
    []
  )

  const logColumns: ColumnsType<LogItem> = useMemo(
    () => [
      {
        title: '时间',
        dataIndex: 'created_at',
        width: 170,
        render: (value: string | null) => fmtTime(value),
      },
      {
        title: '操作',
        dataIndex: 'action',
        width: 130,
        render: (value: string | null) => value || '-',
      },
      {
        title: '详情',
        dataIndex: 'detail',
        render: (value: string | null) => value || '-',
      },
    ],
    []
  )

  return (
    <Space orientation="vertical" size={16} style={{ display: 'flex' }}>
      {!permissions.canAccess && (
        <PlatformNotice
          type="warning"
          message="无权访问作业票台账页面"
          description="请联系管理员授予「作业票台账」页面权限。"
        />
      )}

      <Card
        title={
          <Space>
            <span>{detail.permit_no}</span>
            <Tag>
              {detail.permit_type_label ?? permitTypeLabel(detail.permit_type)}
            </Tag>
            <Tag color={STATUS_COLORS[detail.status] ?? 'default'}>
              {detail.status_label ?? permitStatusLabel(detail.status)}
            </Tag>
          </Space>
        }
        extra={
          <Space>
            <Link href="/safety/work-permits">返回台账</Link>
            <Button
              type="primary"
              loading={downloading}
              onClick={() => void handleDownloadPdf()}
            >
              下载 PDF
            </Button>
          </Space>
        }
      >
        <Descriptions column={3} size="small" bordered>
          <Descriptions.Item label="申请人">
            {detail.applicant_name || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="申请单位">
            {detail.applicant_unit || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="作业单位">
            {detail.work_unit || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="作业内容" span={2}>
            {detail.content || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="作业地点">
            {detail.location || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="计划开始">
            {detail.planned_start || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="计划结束">
            {detail.planned_end || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="创建时间">
            {fmtTime(detail.created_at_miao)}
          </Descriptions.Item>
          <Descriptions.Item label="监护人" span={3}>
            {detail.guardian_name || '-'}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card title="审批流程（含手写签名）">
        {detail.steps.length === 0 ? (
          <Empty description="暂无审批步骤" />
        ) : (
          <Timeline
            items={detail.steps.map((step) => ({
              color:
                step.status === 'approved'
                  ? 'green'
                  : step.status === 'pending'
                    ? 'blue'
                    : step.status === 'rejected'
                      ? 'red'
                      : 'gray',
              children: (
                <Space direction="vertical" size={2} style={{ display: 'flex' }}>
                  <Space wrap>
                    <Typography.Text strong>
                      {step.step_order}. {step.step_name}
                    </Typography.Text>
                    <Tag color={step.status === 'approved' ? 'green' : 'default'}>
                      {step.status_label ?? stepStatusLabel(step.status)}
                    </Tag>
                    {step.approver_name && (
                      <Typography.Text type="secondary">
                        审批人：{step.approver_name}
                      </Typography.Text>
                    )}
                    {step.signed_at && (
                      <Typography.Text type="secondary">
                        {fmtTime(step.signed_at)}
                      </Typography.Text>
                    )}
                  </Space>
                  {step.comment && (
                    <Typography.Text type="secondary">
                      意见：{step.comment}
                    </Typography.Text>
                  )}
                  <SignatureImage url={step.signature_url} />
                </Space>
              ),
            }))}
          />
        )}
      </Card>

      <Card title="风险辨识">
        {detail.risk_selected.length === 0 ? (
          <Typography.Text type="secondary">未勾选</Typography.Text>
        ) : (
          <Space wrap size={4}>
            {detail.risk_selected.map((index) => (
              <Tag key={index}>
                {RISK_IDENTIFICATION_OPTIONS[index] ?? `第 ${index + 1} 项`}
              </Tag>
            ))}
          </Space>
        )}
      </Card>

      <Card title="安全措施确认">
        {Object.keys(detail.measures).length === 0 &&
        Object.keys(measureFills).length === 0 ? (
          <Typography.Text type="secondary">未确认</Typography.Text>
        ) : (
          <Space direction="vertical" style={{ display: 'flex' }}>
            {Object.entries(detail.measures).map(([section, indexes]) => (
              <Typography.Text key={section}>
                {SECTION_LABELS[section] ?? section}：已确认 {indexes.length} 项
                {indexes.length > 0 &&
                  `（第 ${indexes.map((i) => i + 1).join('、')} 条）`}
              </Typography.Text>
            ))}
            {Object.entries(measureFills).map(([section, items]) => (
              <Typography.Text key={`fills-${section}`} type="secondary">
                {SECTION_LABELS[section] ?? section} 填空：
                {items
                  .map((item) => `第 ${item.index + 1} 条 = ${item.fills}`)
                  .join('；')}
              </Typography.Text>
            ))}
          </Space>
        )}
      </Card>

      <Card title="措施条文签字">
        {detail.measure_signs.length === 0 ? (
          <Typography.Text type="secondary">无条文签字记录</Typography.Text>
        ) : (
          <Table<MeasureSignItem>
            rowKey={(row) =>
              row.id ?? `${row.section_key}-${row.item_index}-${row.label}`
            }
            size="small"
            pagination={false}
            columns={measureSignColumns}
            dataSource={detail.measure_signs}
          />
        )}
      </Card>

      <Card title="气体分析（申请时填写）">
        {gasRows.length === 0 ? (
          <Typography.Text type="secondary">无气体分析行</Typography.Text>
        ) : (
          <Table<Record<string, unknown>>
            rowKey={(_, index) => String(index)}
            size="small"
            pagination={false}
            columns={gasColumns}
            dataSource={gasRows}
          />
        )}
      </Card>

      <Card title="作业过程气体监测">
        {detail.gas_records.length === 0 ? (
          <Typography.Text type="secondary">无监测记录</Typography.Text>
        ) : (
          <Table<Record<string, unknown>>
            rowKey={(_, index) => String(index)}
            size="small"
            pagination={false}
            columns={[
              {
                title: '记录',
                render: (_, row) => (
                  <Typography.Text>
                    {Object.entries(row)
                      .filter(([, value]) => value !== null && value !== '')
                      .map(([key, value]) => `${key}: ${String(value)}`)
                      .join('；')}
                  </Typography.Text>
                ),
              },
            ]}
            dataSource={detail.gas_records}
          />
        )}
      </Card>

      <Card title="安全交底">
        {!detail.form_data['handover.date'] &&
        handoverItems.length === 0 &&
        !detail.form_data['handover.remark'] ? (
          <Typography.Text type="secondary">无交底记录</Typography.Text>
        ) : (
          <Space direction="vertical" style={{ display: 'flex' }}>
            {detail.form_data['handover.date'] && (
              <Typography.Text>
                交底日期：{detail.form_data['handover.date']}
              </Typography.Text>
            )}
            {handoverItems.length > 0 && (
              <Typography.Text>
                逐条确认：
                {handoverItems
                  .map((item, index) => {
                    const result = String(item.result ?? '')
                    const label =
                      result === 'done'
                        ? '已交底'
                        : result === 'na'
                          ? '不适用'
                          : result
                    return `第 ${Number(item.index ?? index) + 1} 条 ${label}`
                  })
                  .join('；')}
              </Typography.Text>
            )}
            {detail.form_data['handover.remark'] && (
              <Typography.Text>
                备注：{detail.form_data['handover.remark']}
              </Typography.Text>
            )}
          </Space>
        )}
      </Card>

      <Card title="流转日志">
        {detail.logs.length === 0 ? (
          <Typography.Text type="secondary">无流转记录</Typography.Text>
        ) : (
          <Table<LogItem>
            rowKey={(row, index) => String(row.created_at ?? index)}
            size="small"
            pagination={false}
            columns={logColumns}
            dataSource={[...detail.logs].sort((a, b) =>
              String(b.created_at ?? '').localeCompare(String(a.created_at ?? ''))
            )}
          />
        )}
      </Card>
    </Space>
  )
}