import { useQuery } from '@tanstack/react-query'
import { Button, Descriptions, Drawer, Empty, Space, Spin, Timeline, Typography } from 'antd'
import dayjs from 'dayjs'
import { formatAmount, fetchWorkbookHistory, QUALITY_LABELS, type WorkbookCell, type WorkbookReport } from '@/lib/api/energy-ledger'
import { quality } from './workbookQuality'
import { workbookCellSource, workbookCellText } from './workbook-view'

const sources: Record<string, string> = {
  platform: '平台填报', manual: '人工更正', feishu: '飞书填报', feishu_card: '飞书填报',
  literal: '原表数值', excel: 'Excel 导入', workbook_edit: '报表编辑', formula: '公式计算', reading: '原始读数',
}

function origin(cell: WorkbookCell) {
  const data = cell.provenance
  const kind = String(data?.source ?? data?.source_kind ?? '')
  const fallback = data?.reading_dates || data?.terms || data?.operation ? '系统计算' : workbookCellSource(cell).type
  return [sources[kind] ?? fallback, data?.source_sheet, data?.source_cell].filter(Boolean).join(' · ')
}

function references(cell: WorkbookCell) {
  const data = cell.provenance
  const values = data?.reading_values
  if (Array.isArray(data?.reading_dates) && Array.isArray(values)) {
    return data.reading_dates.map((date, index) => String(date) + ' = ' + (values[index] ?? '缺填'))
  }
  const inputs = data?.sources ?? data?.terms
  if (!Array.isArray(inputs)) return []
  return inputs.flatMap(item => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return []
    const name = [item.sheet, item.cell, item.metric_key].filter(Boolean).join('!')
    const value = item.value ?? item.coefficient
    return name ? [name + (value == null ? '' : (item.metric_key ? ' × ' : ' = ') + String(value))] : []
  })
}

export function EnergyWorkbookHistory({ dataset, day, column, cell, onClose }: {
  dataset: string; day: string; column: WorkbookReport['columns'][number]; cell: WorkbookCell; onClose: () => void
}) {
  const params = { dataset, day, column: Number(column.key) }
  const history = useQuery({
    queryKey: ['energy-ledger', 'workbook-history', params],
    queryFn: () => fetchWorkbookHistory(params),
    gcTime: 0, retry: false,
  })
  const original = history.data?.original
  const edit = cell.edit_input && history.data?.changes.find(change => ['workbook_edit', 'feishu'].includes(change.source))
  const refs = references(cell)
  const formula = cell.provenance?.formula
  return <Drawer open title="数据追溯" onClose={onClose} size={520}>
    <Descriptions column={1} size="small" title={day + ' · ' + column.label}>
      <Descriptions.Item label="报表">{dataset}</Descriptions.Item>
      <Descriptions.Item label="当前值">{workbookCellText(cell) || '—'}</Descriptions.Item>
      <Descriptions.Item label="状态">{Number(cell.value) < 0 && quality(cell, day, day, column) === 'abnormal' ? '负值待核对' : QUALITY_LABELS[cell.status] ?? cell.status}</Descriptions.Item>
      <Descriptions.Item label="来源">{edit?.source === 'feishu' ? sources.feishu : origin(cell)}</Descriptions.Item>
      {typeof formula === 'string' && <Descriptions.Item label="公式">{formula}</Descriptions.Item>}
      {typeof cell.provenance?.multiplier === 'string' && <Descriptions.Item label="倍率">{cell.provenance.multiplier}</Descriptions.Item>}
      {refs.length > 0 && <Descriptions.Item label="关联数据">{refs.join('，')}</Descriptions.Item>}
      {original && cell.edit_input && <Descriptions.Item label="当前底表">{origin(original)} · {workbookCellText(original) || '—'}</Descriptions.Item>}
      {original && typeof original.provenance?.formula === 'string' && cell.edit_input &&
        <Descriptions.Item label="来源公式">{original.provenance.formula} = {formatAmount(original.value)}</Descriptions.Item>}
    </Descriptions>
    <Typography.Title level={5}>修改记录{history.data?.changes.length === 200 && '（最近 200 条）'}</Typography.Title>
    {history.isLoading ? <Spin /> : history.error ? <Space>
      <Typography.Text type="danger">{history.error.message}</Typography.Text>
      <Button onClick={() => void history.refetch()}>重试</Button>
    </Space> : history.data?.changes.length ? <Timeline items={history.data.changes.map(change => ({
      content: <Space orientation="vertical" size={2}>
        <strong>{change.actor} · {sources[change.source] ?? '数据更新'} · 版本 {change.version}</strong>
        <Typography.Text type="secondary">{dayjs(change.created_at).format('YYYY-MM-DD HH:mm:ss')}</Typography.Text>
        <span>{change.before ?? '—'} → {change.after ?? '—'}</span>
        {change.reason && <span>原因：{change.reason}</span>}
      </Space>,
    }))} /> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无修改记录" />}
  </Drawer>
}
