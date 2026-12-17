'use client'

/**
 * 作业票详情（只读）：完整票面信息 + 风险辨识 + 措施确认/签字 +
 * 气体取样/监测 + 交底 + 审批流程（含手写签名图）+ 流转日志 + PDF 下载。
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
import {
  HANDOVER_ITEM_TEXTS,
  HANDOVER_TITLES,
  RISK_IDENTIFICATION_OPTIONS,
} from './workPermitOptions'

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

type RenderedMeasureSign = {
  signerName?: string | null
  cert?: string | null
  signedAt?: string | null
}

type RenderedMeasureItem = {
  order?: number | null
  text?: string | null
  checked?: boolean
  signs?: RenderedMeasureSign[]
}

type RenderedMeasureSection = {
  title?: string | null
  items?: RenderedMeasureItem[]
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
  rendered?: { measureSections?: RenderedMeasureSection[] } | null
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
  safetyMeasures: '安全措施',
}

const SIGNER_KIND_LABELS: Record<string, string> = {
  person: '人员库',
  external: '手填',
  user: '通讯录',
}

/** 票面字段中文名（键名与妙搭发起页一致，未知键按原文展示）。 */
const FORM_KEY_LABELS: Record<string, string> = {
  applyTime: '作业申请时间',
  hotWorkLocation: '动火地点及动火部位',
  hotLevel: '动火级别',
  hotMethod: '动火方式',
  relatedPermits: '关联的其他特殊作业票编号',
  guardian: '监护人',
  wiringPerson: '接电人',
  wiringCertNo: '接电人证号',
  wiringGuardian: '接线监护人',
  wiringGuardianCertNo: '接线监护人证号',
  electricityUser: '用电人',
  workingVoltage: '工作电压(V)',
  powerAccessPoint: '电源接入点(V)',
  equipmentNamePower: '用电设备名称',
  gasAnalysisTime: '气体分析时间',
  gasAnalysisPoint: '气体分析部位',
  gasDetectResult: '气体检测结果',
  gasAnalyst: '气体分析人',
  limitSpaceName: '受限空间名称',
  heightLevel: '高处作业级别',
  hoistLevel: '吊装级别',
  digDepth: '动土深度(m)',
  roadSection: '断路路段',
}

const FORM_PREFERRED_ORDER = [
  'applyTime',
  'hotWorkLocation',
  'hotLevel',
  'hotMethod',
  'relatedPermits',
  'guardian',
  'wiringPerson',
  'wiringCertNo',
  'wiringGuardian',
  'wiringGuardianCertNo',
  'electricityUser',
  'workingVoltage',
  'powerAccessPoint',
  'equipmentNamePower',
  'gasAnalysisTime',
  'gasAnalysisPoint',
  'gasDetectResult',
  'gasAnalyst',
]

/** 已在专用区块展示、不在「票面信息」重复的键。 */
const CONSUMED_FORM_KEYS = new Set([
  'content',
  'location',
  'applicantUnit',
  'applyTime',
  'gasRows',
])

const GAS_SAMPLE_LABELS: Record<string, string> = {
  sampleTime: '气体取样分析时间',
  representativeGas: '代表性气体',
  analysisResult: '分析结果/%',
  analyst: '分析人',
  analystName: '分析人',
  toxicGasName: '有毒气体名称',
  combustibleGasName: '可燃气体名称',
  oxygenContent: '氧含量/%',
  part: '部位',
}

const GAS_RECORD_LABELS: Record<string, string> = {
  sampleTime: '取样时间',
  representativeGas: '代表性气体',
  analysisResult: '分析结果',
  analyst: '分析人',
  analystName: '分析人',
  toxicGasName: '有毒气体',
  combustibleGasName: '可燃气体',
  oxygenContent: '氧含量',
  part: '部位',
  detector: '检测人',
}

const GAS_RECORD_SKIP_KEYS = new Set([
  'id',
  'permitId',
  'createdAt',
  'createdBy',
])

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

  const handoverTexts = HANDOVER_ITEM_TEXTS[detail.permit_type] ?? []
  const handoverTitle = HANDOVER_TITLES[detail.permit_type]

  // 票面字段（票种专属表头等），未知键按原文兜底展示
  const formEntries = useMemo(() => {
    return Object.entries(detail.form_data)
      .filter(
        ([key, value]) =>
          Boolean(value) &&
          !CONSUMED_FORM_KEYS.has(key) &&
          !key.startsWith('measure.') &&
          !key.startsWith('handover.') &&
          !key.includes('__')
      )
      .sort((a, b) => {
        const ia = FORM_PREFERRED_ORDER.indexOf(a[0])
        const ib = FORM_PREFERRED_ORDER.indexOf(b[0])
        return (
          (ia < 0 ? Number.MAX_SAFE_INTEGER : ia) -
            (ib < 0 ? Number.MAX_SAFE_INTEGER : ib) ||
          a[0].localeCompare(b[0])
        )
      })
      .map(([key, value]) => ({
        key,
        label: FORM_KEY_LABELS[key] ?? key,
        value,
      }))
  }, [detail.form_data])

  // 气体取样分析：按「第 N 次」横向展开（与妙搭票面一致，最多 4 次）
  const gasSampleRows = useMemo(() => {
    const samples = gasRows.slice(0, 4)
    if (samples.length === 0) return []
    const keys: string[] = []
    for (const sample of samples) {
      for (const key of Object.keys(sample)) {
        if (!keys.includes(key)) keys.push(key)
      }
    }
    return keys.map((key) => ({
      key,
      label: GAS_SAMPLE_LABELS[key] ?? key,
      values: [0, 1, 2, 3].map((index) =>
        samples[index] ? String(samples[index][key] ?? '-') : '-'
      ),
    }))
  }, [gasRows])

  // 妙搭整票全文（rendered.measureSections）：条文原文已嵌入填空值，
  // 并带勾选态与签字人；缺失时回退按序号摘要显示
  const renderedSections = useMemo(
    () =>
      (detail.rendered?.measureSections ?? []).filter(
        (section) => (section.items?.length ?? 0) > 0
      ),
    [detail.rendered]
  )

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

  const gasSampleColumns: ColumnsType<{ key: string; label: string; values: string[] }> =
    useMemo(
      () => [
        {
          title: '分析项目',
          dataIndex: 'label',
          width: 180,
          render: (value: string) => value,
        },
        ...[1, 2, 3, 4].map((attempt, index) => ({
          title: `第${attempt}次`,
          key: `attempt-${attempt}`,
          render: (_: unknown, row: { values: string[] }) =>
            row.values[index] || '-',
        })),
      ],
      []
    )

  const gasRecordLines = useMemo(
    () =>
      detail.gas_records.map((record) =>
        Object.entries(record)
          .filter(
            ([key, value]) =>
              !GAS_RECORD_SKIP_KEYS.has(key) &&
              value !== null &&
              value !== '' &&
              String(value).trim() !== ''
          )
          .map(([key, value]) => {
            const label = GAS_RECORD_LABELS[key] ?? key
            return `${label} ${String(value)}`
          })
          .join(' · ')
      ),
    [detail.gas_records]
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

  const inspectedRisks = new Set(detail.risk_selected)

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
          <Descriptions.Item label="作业申请时间">
            {detail.form_data['applyTime'] || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="作业内容" span={2}>
            {detail.content || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="作业地点">
            {detail.location || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="作业实施时间" span={2}>
            {detail.planned_start || detail.planned_end
              ? `自 ${detail.planned_start || '-'} 至 ${detail.planned_end || '-'}`
              : '-'}
          </Descriptions.Item>
          <Descriptions.Item label="创建时间">
            {fmtTime(detail.created_at_miao)}
          </Descriptions.Item>
          <Descriptions.Item label="作业单位">
            {detail.work_unit || '-'}
          </Descriptions.Item>
          <Descriptions.Item label="监护人" span={2}>
            {detail.guardian_name ||
              detail.form_data['guardian'] ||
              '-'}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      {formEntries.length > 0 && (
        <Card title="票面信息">
          <Descriptions column={2} size="small" bordered>
            {formEntries.map((entry) => (
              <Descriptions.Item key={entry.key} label={entry.label}>
                {entry.value}
              </Descriptions.Item>
            ))}
          </Descriptions>
        </Card>
      )}

      <Card title="风险辨识">
        {detail.risk_selected.length === 0 ? (
          <Typography.Text type="secondary">未勾选</Typography.Text>
        ) : (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
              gap: 8,
            }}
          >
            {RISK_IDENTIFICATION_OPTIONS.map((label, index) => {
              const checked = inspectedRisks.has(index)
              return (
                <Typography.Text
                  key={label}
                  strong={checked}
                  type={checked ? undefined : 'secondary'}
                >
                  {checked ? '☑' : '☐'} {label}
                </Typography.Text>
              )
            })}
          </div>
        )}
      </Card>

      <Card title="安全措施确认">
        {renderedSections.length === 0 &&
        Object.keys(detail.measures).length === 0 ? (
          <Typography.Text type="secondary">未确认</Typography.Text>
        ) : renderedSections.length > 0 ? (
          <Space direction="vertical" style={{ display: 'flex' }}>
            {renderedSections.map((section, sectionIndex) => (
              <div key={section.title ?? `section-${sectionIndex}`}>
                <Typography.Text strong>{section.title}</Typography.Text>
                <div style={{ display: 'grid', gap: 4, marginTop: 4 }}>
                  {(section.items ?? []).map((item, itemIndex) => {
                    const signText = (item.signs ?? [])
                      .map((sign) =>
                        [sign.signerName, sign.cert, sign.signedAt]
                          .filter((part) => part && String(part).trim() !== '')
                          .join(' · ')
                      )
                      .filter(Boolean)
                      .join('、')
                    return (
                      <Typography.Text
                        key={`${sectionIndex}-${item.order ?? itemIndex}`}
                        type={item.checked ? undefined : 'secondary'}
                      >
                        {item.checked ? '☑' : '☐'} 第 {item.order ?? itemIndex + 1}{' '}
                        条 {item.text || '-'}
                        {signText ? `（${signText}）` : ''}
                      </Typography.Text>
                    )
                  })}
                </div>
              </div>
            ))}
          </Space>
        ) : (
          <Space direction="vertical" style={{ display: 'flex' }}>
            {Object.entries(detail.measures).map(([section, indexes]) => (
              <Typography.Text key={section}>
                {SECTION_LABELS[section] ?? section}：已确认 {indexes.length} 项
                {indexes.length > 0 &&
                  `（第 ${indexes.map((i) => i + 1).join('、')} 条）`}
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

      <Card title="气体取样分析">
        {gasSampleRows.length === 0 ? (
          <Typography.Text type="secondary">无气体分析行</Typography.Text>
        ) : (
          <Table<{ key: string; label: string; values: string[] }>
            rowKey="key"
            size="small"
            pagination={false}
            columns={gasSampleColumns}
            dataSource={gasSampleRows}
          />
        )}
      </Card>

      <Card title="作业过程气体监测">
        {gasRecordLines.length === 0 ? (
          <Typography.Text type="secondary">无监测记录</Typography.Text>
        ) : (
          <Space direction="vertical" style={{ display: 'flex' }}>
            {gasRecordLines.map((line, index) => (
              <Typography.Text key={index}>{line || '-'}</Typography.Text>
            ))}
          </Space>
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
            {handoverTitle && (
              <Typography.Text strong>{handoverTitle}</Typography.Text>
            )}
            {handoverItems.map((item, index) => {
              const itemIndex = Number(item.index ?? index)
              const result = String(item.result ?? '')
              const resultLabel =
                result === 'done'
                  ? '已交底'
                  : result === 'na'
                    ? '不适用'
                    : result
              const itemText = handoverTexts[itemIndex]
              return (
                <Typography.Text key={itemIndex}>
                  第 {itemIndex + 1} 条{itemText ? ` ${itemText}` : ''}
                  <Tag
                    color={result === 'done' ? 'green' : 'default'}
                    style={{ marginLeft: 8 }}
                  >
                    {resultLabel}
                  </Tag>
                </Typography.Text>
              )
            })}
            {detail.form_data['handover.emergencyAck'] && (
              <Typography.Text>
                应急处置措施已告知：
                {detail.form_data['handover.emergencyAck'] === 'true'
                  ? '是'
                  : '否'}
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