'use client'

import Link from 'next/link'
import { useAuthStore } from '@/stores/auth'
import { hasProductionAnomalyProduct } from './useProductionPermissions'
import { useState } from 'react'
import { App, Button, Descriptions, Drawer, Select, Space, Switch, Tabs, Tooltip, Typography } from 'antd'
import dayjs from 'dayjs'
import { saveFa450BatchLink } from '@/actions/fermentation'
import type { Fa450Batch } from '@/lib/fa-450-details'
import { FA_450_TEMPLATE, type Fa450Sheet } from '@/lib/fa-450-template'
import { describeFa450Field } from '@/lib/fa450-dictionary'
import { fa450Review, fa450HandoffCheck, normalizeFa450Batch, type Fa450Snapshot, type Fa450SourceRow } from '@/lib/fa450-source'

type DetailValue = string | number | null | undefined
type BatchProps = {
  row: Fa450Batch
  snapshot: Fa450Snapshot | null
  rows: Fa450SourceRow[]
  sourceBatches: string[]
  canLink: boolean
  onSnapshot: (value: Fa450Snapshot) => void
}

function timeLabel(value?: string | null) {
  return value ? dayjs(value).format('YYYY-MM-DD HH:mm') : undefined
}

function HandoffCheck({ rows, systemYield }: { rows: Fa450SourceRow[]; systemYield?: number | null }) {
  const check = fa450HandoffCheck(rows, systemYield)
  const display = (value: typeof check.actual) => value.ambiguous ? '多行待核对' : value.text ?? '—'
  const difference = check.difference == null
    ? check.actual.ambiguous || check.handoff.ambiguous ? '多行待核对' : '待核对同批有效产量'
    : check.difference === 0 ? '相符' : `${check.difference > 0 ? '+' : ''}${check.difference} kg`
  return (
    <Descriptions
      title="交接量核对"
      column={{ xs: 1, sm: 2 }}
      bordered
      size="small"
      items={[
        { key: 'actual', label: check.usesSystemYield ? '看板罐产（kg）' : '原表实际罐产（kg）', children: display(check.actual) },
        { key: 'erp', label: 'ERP 交接罐产（原值）', children: display(check.erp) },
        { key: 'handoff', label: '交接表产量（kg）', children: display(check.handoff) },
        { key: 'difference', label: '交接量减实际罐产', children: difference },
      ]}
    />
  )
}

function SheetFields({ section, rows, snapshot, fallback, glossary }: {
  section: Fa450Sheet
  rows: Fa450SourceRow[]
  snapshot: Fa450Snapshot | null
  fallback: Record<string, DetailValue>
  glossary: boolean
}) {
  const [selectedIndex, setSelectedIndex] = useState(0)
  const source = rows[selectedIndex] ?? rows[0]
  const sheet = snapshot?.sheets?.find(item => item.section === section)
  let dataStatus = '待配置飞书原表'
  if (snapshot?.version) dataStatus = '本批在此工作表无匹配行'
  else if (snapshot?.url) dataStatus = '等待飞书同步'

  return (
    <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      {source && sheet ? (
        <Space wrap>
          <Typography.Link href={sheet.url.includes('/base/') ? sheet.url : `${sheet.url}&range=A${source.row}`} target="_blank" rel="noopener noreferrer">
            {sheet.title} · 同步时第 {source.row} {sheet.url.includes('/base/') ? '条' : '行'}
          </Typography.Link>
          {rows.length > 1 && (
            <Select aria-label="源表行" value={rows[selectedIndex] ? selectedIndex : 0} onChange={setSelectedIndex}
              options={rows.map((item, index) => ({ value: index, label: `第 ${item.row} 行` }))} />
          )}
          <Typography.Text type="secondary">— 原表空白</Typography.Text>
        </Space>
      ) : <Typography.Text type="secondary">{dataStatus}</Typography.Text>}
      {FA_450_TEMPLATE[section].groups.map(group => (
        <Descriptions
          key={group.title}
          title={group.title}
          bordered
          size="small"
          column={{ xs: 1, sm: 2, xl: 3 }}
          styles={{ label: { overflowWrap: 'anywhere' }, content: { whiteSpace: 'pre-wrap' } }}
          items={Object.entries(group.fields).map(([column, heading]) => {
            const value = source ? source.values[column] : fallback[column]
            const formula = source?.formulas[column]
            const info = describeFa450Field(section, group.title, column, heading)
            return {
              key: column,
              label: glossary ? (
                <Space orientation="vertical" size={2}>
                  {heading}
                  <Typography.Text type="secondary">原表 {column} 列{info.unit ? ` · ${info.unit}` : ''}</Typography.Text>
                  <Typography.Text type="secondary">{info.meaning}</Typography.Text>
                </Space>
              ) : heading,
              children: formula ? <Tooltip title={formula}>{value ?? '—'}</Tooltip> : value ?? '—',
            }
          })}
        />
      ))}
    </Space>
  )
}

function BatchFields({ row, rows, snapshot, sourceBatches, canLink, onSnapshot }: BatchProps) {
  const { message } = App.useApp()
  const [glossary, setGlossary] = useState(false)
  const [mappedBatch, setMappedBatch] = useState<string>()
  const [saving, setSaving] = useState(false)
  const { actual, record } = row
  const review = fa450Review(row, rows)
  const canHistory = hasProductionAnomalyProduct(useAuthStore(s => s.user), 'FA')
  const history = snapshot?.version !== snapshot?.versions?.[0]?.version
  const confirmed = snapshot?.links?.[normalizeFa450Batch(row.batch_no)]
  const values: Array<[string, DetailValue]> = [
    ['发酵罐（台账）', record?.fermenter],
    ['发酵罐（飞书）', review.tank],
    ['数据核对', review.issue ? '待核对 · ' + review.issue : review.tank && actual ? '罐号一致' : undefined],
    ['进罐日期', record?.entry_date],
    ['实际移种时刻', timeLabel(actual?.inoculated_at)],
    ['放罐日期', actual?.dump_date ?? record?.discharge_date],
    ['实际放罐时刻', timeLabel(actual?.dumped_at)],
    ['放罐罐号（排产档案）', actual?.discharge_tank],
    ['实际罐产（kg）', actual?.yield_kg],
    ['台账罐产（kg）', record?.tank_yield],
  ]
  const items = values.filter(([, value]) => value != null && value !== '')
  const fallback: Record<Fa450Sheet, Record<string, DetailValue>> = {
    summary: { N: record?.entry_date, O: record?.batch_no, BC: actual?.yield_kg, BF: record?.remarks || undefined },
    analysis: { C: record?.entry_date },
    volume: {},
    materials: {},
    handoff: { A: actual?.dump_date ?? record?.discharge_date },
  }

  async function updateLink(sourceBatch: string | null) {
    setSaving(true)
    try {
      const result = await saveFa450BatchLink({ system_batch: row.batch_no, source_batch: sourceBatch })
      if (result.code !== 200 || !result.data) {
        message.error(result.message ?? '批号对照保存失败')
        return
      }
      onSnapshot(result.data)
      setMappedBatch(undefined)
      message.success(sourceBatch ? '批号对照已确认' : '批号对照已解除')
    } catch {
      message.error('批号对照保存失败，请重试')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Space orientation="vertical" size={14} style={{ width: '100%' }}>
      {canHistory && (record || actual) && <Space wrap>
        <Link href={'/production/anomalies?' + new URLSearchParams({ product: 'FA', batch: row.batch_no })}>查看历史记录与异常</Link>
        <Link href={'/production/anomalies?' + new URLSearchParams({ product: 'FA', batch: row.batch_no, archive: '1' })}>批次档案</Link>
        {row.discharge_date && <Link href={'/production/daily-report?' + new URLSearchParams({ product: 'FA', day: row.discharge_date })}>查看放罐当日日报</Link>}
      </Space>}
      {items.length > 0 && <Descriptions
        bordered size="small" column={{ xs: 1, sm: 2, xl: 3 }}
        items={items.map(([label, value]) => ({ key: label, label, children: value }))}
      />}
      <Space wrap>
        <Typography.Text>
          {row.sourceBatch ? `飞书罐批 ${row.sourceBatch}${confirmed ? ' · 已确认对照' : ''}` : '尚无对应飞书罐批'}
        </Typography.Text>
        {canLink && !history && sourceBatches.length > 0 && (record || actual) && (
          <>
            <Select aria-label="选择飞书罐批" showSearch allowClear placeholder="选择飞书罐批" value={mappedBatch} onChange={setMappedBatch}
              style={{ width: 180 }} options={sourceBatches.map(value => ({ value, label: value }))} />
            <Button size="small" disabled={!mappedBatch} loading={saving} onClick={() => mappedBatch && void updateLink(mappedBatch)}>确认对照</Button>
            {confirmed && <Button size="small" disabled={saving} onClick={() => void updateLink(null)}>解除对照</Button>}
          </>
        )}
      </Space>
      <Tabs
        tabBarExtraContent={<Space><Typography.Text>字段释义</Typography.Text><Switch size="small" aria-label="字段释义" checked={glossary} onChange={setGlossary} /></Space>}
        items={(Object.keys(FA_450_TEMPLATE) as Fa450Sheet[]).map(key => ({
          key,
          label: FA_450_TEMPLATE[key].label,
          children: <Space orientation="vertical" size={16} style={{ width: '100%' }}>
            {key === 'handoff' && <HandoffCheck rows={rows} systemYield={actual?.yield_kg} />}
            <SheetFields
            key={`${snapshot?.version}-${row.sourceBatch}-${key}`}
              section={key}
              rows={rows.filter(item => item.section === key)}
              snapshot={snapshot}
              fallback={fallback[key]}
              glossary={glossary}
            />
          </Space>,
        }))}
      />
    </Space>
  )
}

export default function Fa450DataDetails({ row, onClose, ...props }: Omit<BatchProps, 'row'> & { row: Fa450Batch | null; onClose: () => void }) {
  return (
    <Drawer
      title={row ? `发酵批次详情 · ${row.batch_no}` : '发酵批次详情'}
      open={row != null}
      onClose={onClose}
      size="min(960px, 100vw)"
      destroyOnHidden
    >
      {row && <BatchFields key={row.id} row={row} {...props} />}
    </Drawer>
  )
}
