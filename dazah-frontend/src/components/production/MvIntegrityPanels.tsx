'use client'

import { useState } from 'react'
import { Button, Checkbox, Drawer, Empty, Input, InputNumber, Modal, Select, Space, Table, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { MV_FERMENTATION_TEMPLATE } from '@/lib/mv-fermentation-template'
import { batchKey, reviewLabels, sheetFields, sheetNames, sourceRowUrl, type BatchReview, type MvRules, type MvRule, type ReviewStatus } from '@/lib/mv-integrity'
import type { Fa450Snapshot, Fa450SourceRow } from '@/lib/fa450-source'
import type { MvFermentationBatch } from '@/lib/mv-fermentation-detail'
import type { MvChange } from '@/lib/mv-version-diff'

const colors: Partial<Record<ReviewStatus, string>> = { linked: 'success', waiting: 'processing', missing: 'warning', review: 'warning' }

export function ReviewTag({ status }: { status: ReviewStatus }) {
  return <Tag color={colors[status]} style={{ marginInlineEnd: 0 }}>{reviewLabels[status]}</Tag>
}

function time(value?: string | null) {
  return value ? dayjs(value).format('YYYY-MM-DD HH:mm') : '—'
}

function SourceLink({ snapshot, row, text }: { snapshot: Fa450Snapshot; row: Fa450SourceRow; text?: string }) {
  const href = sourceRowUrl(snapshot, row)
  const label = text ?? (href?.includes('/base/') ? '第 ' + row.row + ' 条 · 打开数据表' : '第 ' + row.row + ' 行')
  return href ? <Typography.Link href={href} target="_blank" rel="noopener noreferrer">{label}</Typography.Link> : <span>{label}</span>
}

export function MvReviewDrawer({ batch, review, snapshot, changes, comparing, diffError, onRetry, onClose, onDetails }: {
  batch: string
  review: BatchReview
  snapshot: Fa450Snapshot | null
  changes: MvChange[]
  comparing: boolean
  diffError: boolean
  onRetry: () => void
  onClose: () => void
  onDetails: () => void
}) {
  const related = new Set(review.sourceBatches)
  const recent = changes.filter(change => related.has(batchKey(change.batch)))
  return <Drawer open title={batch + ' · 数据核对'} onClose={onClose} size="min(780px, 100vw)"
    extra={<Button size="small" onClick={onDetails}>发酵详情</Button>}>
    <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      <Space wrap>
        <ReviewTag status={review.status} />
        <Typography.Text>已关联 {review.coverage}/{MV_FERMENTATION_TEMPLATE.length} 张工作表</Typography.Text>
        <Typography.Text type="secondary">本批最近数据更新 {time(review.updatedAt)}</Typography.Text>
      </Space>
      {review.status === 'unavailable' && <PlatformNotice title="完成一次飞书同步后即可核对" showRulesLink={false} />}
      {review.status === 'waiting' && <Typography.Text type="secondary">满足实际放罐后的核对时间时，将检查必填项。</Typography.Text>}
      {review.issues.length > 0 && snapshot && <>
        <Typography.Title level={5}>待处理项</Typography.Title>
        <Table size="small" pagination={{ pageSize: 6, hideOnSinglePage: true }} dataSource={review.issues.map((issue, index) => ({ ...issue, index }))}
          rowKey="index" columns={[
            { title: '问题', width: 110, dataIndex: 'type' },
            { title: '工作表', width: 122, render: (_, row) => sheetNames.get(row.section) },
            { title: '说明', render: (_, row) => <span className="break-all">{row.text}</span> },
            { title: '飞书来源', width: 110, render: (_, row) => row.rows.length
              ? <Space orientation="vertical">{row.rows.map(r => <SourceLink key={r.row} row={r} snapshot={snapshot} />)}</Space>
              : <Typography.Link href={snapshot.sheets?.find(s => s.section === row.section)?.url || snapshot.url} target="_blank" rel="noopener noreferrer">打开原表</Typography.Link> },
          ]} />
      </>}
      {snapshot?.version && <section>
        <Typography.Title level={5}>工作表关联</Typography.Title>
        <Table size="small" rowKey="key" pagination={false} dataSource={MV_FERMENTATION_TEMPLATE}
          columns={[
            { title: '工作表', dataIndex: 'name', width: 150 },
            { title: '关联记录', render: (_, sheet) => {
              const rows = review.rows.filter(r => r.section === sheet.key)
              return rows.length
                ? <Space wrap>{rows.map(r => <SourceLink key={r.row} snapshot={snapshot} row={r} text={r.batch + ' · 第 ' + r.row + (snapshot.sheets?.find(s => s.section === r.section)?.url.includes('/base/') ? ' 条' : ' 行')} />)}</Space>
                : <Typography.Text type="secondary">暂无关联</Typography.Text>
            } },
          ]} />
      </section>}
      {snapshot?.version && <section>
        <Typography.Title level={5}>与上一版本的单元格差异</Typography.Title>
        {diffError ? <PlatformNotice type="warning" title="上一版本读取失败" showRulesLink={false}
          action={<Button size="small" onClick={onRetry}>重试</Button>} /> :
          <Table<MvChange> size="small" loading={comparing}
            rowKey={r => JSON.stringify([r.batch, r.sheet, r.column, r.oldRow, r.newRow])}
            dataSource={recent} locale={{ emptyText: (snapshot.versions?.length ?? 0) < 2 ? '暂无上一版本' : '没有相关差异' }}
            pagination={{ pageSize: 6, hideOnSinglePage: true }} scroll={{ x: 560 }}
            columns={[
              { title: '变化', dataIndex: 'type', width: 64 },
              { title: '字段', render: (_, r) => <>{r.sheet} · {r.field}</> },
              { title: '原值', render: (_, r) => <span className="break-all">{r.before || '—'}</span> },
              { title: '新值', render: (_, r) => <span className="break-all">{r.after || '—'}</span> },
              { title: '位置', width: 92, render: (_, r) => {
                const row = review.rows.find(item => sheetNames.get(item.section) === r.sheet && item.batch === r.batch && item.row === r.newRow)
                return row ? <SourceLink snapshot={snapshot} row={row} /> : r.oldRow ? '原第 ' + r.oldRow + ' 行' : '—'
              } },
            ]} />}
      </section>}
    </Space>
  </Drawer>
}

export function MvRulesModal({ initial, saving, error, save, close }: {
  initial: MvRules
  saving: boolean
  error: string
  save: (rules: MvRules) => void
  close: () => void
}) {
  const [rules, setRules] = useState(initial)
  const [section, setSection] = useState<typeof MV_FERMENTATION_TEMPLATE[number]['key']>('summary')
  const rule = rules.sheets?.[section] ?? { required: false, columns: [], max_rows: 0 }
  const setRule = (values: Partial<MvRule>) => setRules(current => ({
    ...current, sheets: { ...current.sheets, [section]: { ...rule, ...values } },
  }))
  return <Modal open title="MV 数据核对规则" onCancel={close} onOk={() => save(rules)} okText="保存规则"
    cancelText="取消" confirmLoading={saving} closable={!saving} mask={{ closable: !saving }} width={640}>
    <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
      <label className="flex flex-wrap items-center gap-2">
        必填检查从实际放罐日期起延后
        <InputNumber aria-label="延后天数" min={0} max={30} precision={0} value={rules.delay_days ?? 0}
          onChange={days => setRules(current => ({ ...current, delay_days: days ?? 0 }))} disabled={saving} /> 天
      </label>
      <Select aria-label="请选择工作表" style={{ width: '100%' }} value={section} onChange={setSection} disabled={saving}
        options={MV_FERMENTATION_TEMPLATE.map(s => ({
          value: s.key, label: s.name + (rules.sheets?.[s.key]?.required || rules.sheets?.[s.key]?.columns?.length ? ' · 已设必填项' : ''),
        }))} />
      <Checkbox checked={rule.required} onChange={e => setRule({ required: e.target.checked })} disabled={saving}>要求本批次有该表记录</Checkbox>
      <Select mode="multiple" allowClear aria-label="必填字段" placeholder="选择必填字段，留空表示选填"
        style={{ width: '100%' }} value={rule.columns} onChange={columns => setRule({ columns })}
        options={sheetFields.get(section)?.filter(column => column.value !== 'A')} disabled={saving}
        optionFilterProp="label" />
      <Space wrap>
        <Typography.Text>同一原表批号的多行记录</Typography.Text>
        <Select aria-label="同批号多行记录规则" style={{ width: 180 }}
          value={rule.max_rows === null ? 'any' : rule.max_rows ? 'limit' : 'review'} disabled={saving}
          onChange={mode => setRule({ max_rows: mode === 'any' ? null : mode === 'limit' ? 1 : 0 })}
          options={[{ value: 'review', label: '多行时提示核对' }, { value: 'limit', label: '设置条数上限' }, { value: 'any', label: '允许多行' }]} />
        {!!rule.max_rows && <InputNumber aria-label="条数上限" min={1} max={1000} precision={0} disabled={saving}
          value={rule.max_rows} onChange={limit => setRule({ max_rows: limit ?? 1 })} />}
      </Space>
      <Typography.Text type="secondary">所选字段对该表中每条记录生效。数字 0 视为已填。</Typography.Text>
    </Space>
  </Modal>
}

export function MvUnmatchedDrawer({ snapshot, unmatched, batches, canSync, saving, error, save, close }: {
  snapshot: Fa450Snapshot
  unmatched: Map<string, Fa450SourceRow[]>
  batches: MvFermentationBatch[]
  canSync: boolean
  saving: boolean
  error: string
  save: (source: string, target: string | null) => void
  close: () => void
}) {
  const [query, setQuery] = useState('')
  const [activeLink, setActiveLink] = useState<string>()
  const [selection, setSelection] = useState<string>()
  const manual = Object.entries(snapshot.links ?? {})
  const tableRows = [...unmatched.entries()].filter(([batch]) => batch.includes(batchKey(query)))
  return <Drawer open title="未匹配的飞书记录" onClose={close} size="min(800px, 100vw)" closable={!saving}>
    <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
      <Input.Search aria-label="搜索未匹配批号" placeholder="搜索飞书批号" allowClear value={query} onChange={e => setQuery(e.target.value)} />
      <Table size="small" rowKey={r => r[0]} dataSource={tableRows} scroll={{ x: 600 }}
        pagination={{ pageSize: 8, hideOnSinglePage: true }} locale={{ emptyText: '没有未匹配的批号' }}
        columns={[
          { title: '飞书批号', width: 150, render: (_, [batch, rows]) => <>{batch}<div><Typography.Text type="secondary">{rows.length} 条记录</Typography.Text></div></> },
          { title: '飞书来源', render: (_, [, rows]) => <Space wrap>{rows.map(row =>
            <SourceLink key={row.section + row.row} snapshot={snapshot} row={row}
              text={sheetNames.get(row.section) + ' · ' + (snapshot.sheets?.find(s => s.section === row.section)?.url.includes('/base/') ? '记录 ' : '行 ') + row.row} />)}</Space> },
          { title: '首次入库', width: 145, render: (_, [batch]) => time(snapshot.first_seen_batches?.[batch]) },
          ...(canSync ? [{ title: '操作', width: 86, render: (_: unknown, [batch]: [string, Fa450SourceRow[]]) => (
            <Button size="small" disabled={saving} onClick={() => { setActiveLink(batch); setSelection(undefined) }}>核对关联</Button>
          ) }] : []),
        ]} />
      {activeLink && unmatched.has(activeLink) && <Space wrap>
        <Typography.Text strong>{activeLink}</Typography.Text>
        <Select aria-label="关联到系统批号" showSearch optionFilterProp="label" placeholder="关联到系统批号"
          style={{ width: 260 }} disabled={saving} value={selection} onChange={setSelection}
          options={batches.map(b => ({ value: b.batch_no, label: b.batch_no + (b.members.length > 1 ? ' · ' + b.members.map(m => m.batch_no).join(' / ') : '') }))} />
        <Button type="primary" disabled={!selection || saving} loading={saving} onClick={() => {
          if (selection) save(activeLink, selection)
        }}>保存关联</Button>
      </Space>}
      {manual.length > 0 ? <section>
        <Typography.Title level={5}>已保存的人工关联</Typography.Title>
        <Table size="small" rowKey={r => r[0]} dataSource={manual}
          pagination={{ pageSize: 8, hideOnSinglePage: true }} columns={[
            { title: '飞书批号', render: (_, [batch]) => batch },
            { title: '系统批号', render: (_, [, target]) => target },
            ...(canSync ? [{ title: '操作', render: (_: unknown, [batch]: [string, string]) =>
              <Button size="small" disabled={saving} onClick={() => save(batch, null)}>解除关联</Button> }] : []),
          ]} />
      </section> : unmatched.size === 0 && <Empty description="暂无人工关联" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
    </Space>
  </Drawer>
}
