import { Tag } from 'antd'
import {
  renderFeishuValue,
  type FeishuAttachment,
  type FeishuFieldTypeInfo,
} from '@/components/shared/renderFeishuValue'

export type { FeishuFieldTypeMap } from '@/components/shared/renderFeishuValue'

export type FeishuAttachmentUrlBuilder = (
  entityCode: string,
  recordId: string,
  fileToken: string,
) => string

export interface FeishuAttachmentPreviewContext {
  record: Record<string, unknown>
  attachment: FeishuAttachment
  entityCode?: string
}

export interface RenderFeishuValueOptions extends FeishuFieldTypeInfo {
  fieldName?: string
  attachmentUrlBuilder?: FeishuAttachmentUrlBuilder
  onAttachmentPreview?: (context: FeishuAttachmentPreviewContext) => void
}

const inspectionAttachmentUrl: FeishuAttachmentUrlBuilder = (
  entityCode,
  recordId,
  fileToken,
) =>
  `/api/v1/quality/inspection/feishu/${encodeURIComponent(entityCode)}/records/${encodeURIComponent(recordId)}/attachments/${encodeURIComponent(fileToken)}/content`

function renderInspectionConclusion(value: string) {
  if (value === '合格') return <Tag color="success">{value}</Tag>
  if (value === '不合格') return <Tag color="error">{value}</Tag>
  if (value === '待判定') return <Tag color="default">{value}</Tag>
  return value
}

export function renderQualityFeishuValue(
  value: unknown,
  record: Record<string, unknown>,
  entityCode: string | undefined,
  message: Parameters<typeof renderFeishuValue>[1],
  options?: RenderFeishuValueOptions,
) {
  const recordId = String(record.record_id ?? '')
  const attachmentUrl = options?.attachmentUrlBuilder ?? inspectionAttachmentUrl
  const onAttachmentPreview = options?.onAttachmentPreview
  return renderFeishuValue(value, message, {
    uiType: options?.uiType,
    resultUiType: options?.resultUiType,
    fieldName: options?.fieldName,
    getAttachmentContentUrl: recordId
      ? (fileToken) => attachmentUrl(entityCode ?? '', recordId, fileToken)
      : undefined,
    onAttachmentPreview: onAttachmentPreview
      ? (attachment) => onAttachmentPreview({ record, attachment, entityCode })
      : undefined,
    renderText: options?.fieldName === '结果判断' ? renderInspectionConclusion : undefined,
  })
}
