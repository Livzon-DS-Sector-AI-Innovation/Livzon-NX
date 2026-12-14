import { useState } from 'react'
import { Collapse, Descriptions, Select, Space, Typography } from 'antd'
import type { Fa450Snapshot, Fa450SourceRow } from '@/lib/fa450-source'
import { sourceRowUrl } from '@/lib/mv-integrity'
import MvProcessTrend from './MvProcessTrend'

type SheetTemplate = { key: string; name: string; groups: { title: string; fields: Record<string, string> }[] }
type SheetValues = Record<string, string | number | null | undefined>

function TemplateFields({ sheet, data }: { sheet: SheetTemplate; data: SheetValues }) {
  return <Space orientation="vertical" size={18} style={{ width: '100%' }}>
    {sheet.groups.map(group => (
      <Descriptions key={group.title} title={group.title} bordered size="small"
        column={{ xs: 1, sm: 2, xl: 3 }} styles={{ label: { overflowWrap: 'anywhere' }, content: { whiteSpace: 'pre-wrap' } }}
        items={Object.entries(group.fields).map(([column, label]) => ({ key: column, label, children: data[column] ?? '—' }))} />
    ))}
  </Space>
}

export default function StatinSheetPanel({ sheet, rows, snapshot, fallback, chart = false }: {
  sheet: SheetTemplate
  rows: Fa450SourceRow[]
  snapshot: Fa450Snapshot | null
  fallback: SheetValues
  chart?: boolean
}) {
  const [sourceRow, setSourceRow] = useState<number>()
  const matching = rows.filter(row => row.section === sheet.key)
  const selected = matching.find(row => row.row === sourceRow) ?? matching[0]
  const values = selected?.values ?? fallback
  const origin = snapshot?.sheets?.find(item => item.section === sheet.key)
  const emptyText = !snapshot?.url ? '飞书原表待接入'
    : !snapshot.version ? '等待首次同步' : !selected ? '本批没有匹配的源表记录' : '本表暂无实测读数'
  return <Space orientation="vertical" size={12} style={{ width: '100%' }}>
    {selected && origin && snapshot && <Space wrap>
      <Typography.Link href={sourceRowUrl(snapshot, selected)} target="_blank" rel="noopener noreferrer">
        {origin.title} · {selected.batch} · 第 {selected.row} {origin.url.includes('/base/') ? '条' : '行'}
      </Typography.Link>
      {matching.length > 1 && (
        <Select aria-label="选择源表记录" value={selected.row} onChange={setSourceRow} style={{ minWidth: 185 }}
          options={matching.map(row => ({ value: row.row, label: `${row.batch} · 第 ${row.row} 行` }))} />
      )}
    </Space>}
    {chart ? <>
      <MvProcessTrend metric={sheet.name} groups={sheet.groups} values={values} emptyText={emptyText} />
      <Collapse size="small" items={[
        { key: 'readings', label: '原表读数', children: <TemplateFields sheet={sheet} data={values} /> },
      ]} />
    </> : <TemplateFields sheet={sheet} data={values} />}
  </Space>
}
