import type { ReactNode } from 'react'
import { Image, Tag, Typography, type TableColumnsType, type TableColumnType } from 'antd'
import { apiV1 } from '@/lib/api-path'
import { base, type Row, type Sheet } from './reportingConfig'
import css from './ledgerColumns.module.css'

type Value = string | null | undefined
type ReadValue = (row: Row) => Value
const empty = '—'

function column(title: string, width: number, cell: (row: Row) => ReactNode): TableColumnType<Row> {
  return { key: title, title, width, render: (_, row) => cell(row) }
}

function text(title: string, width: number, read: ReadValue) {
  return column(title, width, row => {
    const value = read(row)
    if (!value) return empty
    if (value.length <= 14 && !value.includes('\n')) return value
    return <Typography.Paragraph className={css.prose}
      ellipsis={{ rows: 2, expandable: 'collapsible', symbol: expanded => expanded ? '收起' : '展开' }}>
      {value}
    </Typography.Paragraph>
  })
}

function code(title: string, read: ReadValue) {
  return column(title, 190, row => {
    const value = read(row)
    return value ? <span className={css.code}>{value}</span> : empty
  })
}

const localTime = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

function timestamp(title: string, read: ReadValue) {
  return column(title, 172, row => {
    const value = read(row)
    return value ? <time dateTime={value}>{localTime.format(new Date(value))}</time> : empty
  })
}

function photos(title: string, read: (row: Row) => string[] | undefined) {
  return column(title, 116, row => {
    const ids = read(row)
    if (!ids?.length) return empty
    const items = ids.map(id => apiV1(base + '/records/' + row.id + '/photos/' + id))
    return <div className={css.photos}>
      <Image.PreviewGroup items={items}>
        <Image src={items[0]} alt={title} loading="lazy" width={48} height={36} styles={{ image: { objectFit: 'cover' } }} />
      </Image.PreviewGroup>
      <span>{items.length} 张</span>
    </div>
  })
}

function money(title: string, read: ReadValue): TableColumnType<Row> {
  return {
    ...column(title, 148, row => {
      const value = read(row)
      return value ? <span className={css.amount}>{value} 元</span> : empty
    }),
    align: 'right',
  }
}

function result(value: Value) {
  if (!value) return empty
  return <Tag color={value === '符合要求' ? 'success' : value === '退回补充' ? 'warning' : 'error'}>{value}</Tag>
}

const description = text('隐患描述', 272, r => r.description)
const place = text('隐患部位', 160, r => r.place)
const workshop = text('隐患所在车间', 148, r => r.workshop)
const department = text('上报人所在车间', 148, r => r.reporter_department)
const position = text('上报人所在岗位', 144, r => r.reporter_position)
const level = column('风险等级', 94, r => <Tag color={r.level === '重大' ? 'red' : 'blue'}>{r.level}</Tag>)
const reporter = text('上报人', 110, r => r.reporter)
const reportedAt = timestamp('日期', r => r.reported_at)
const before = photos('隐患照片', r => r.before)
const check = column('隐患是否符合要求', 152, r => result(r.initial_result))
const leaders = text('隐患整改负责人', 160, r => r.leaders.join('、'))
const initial = text('初次核查分支', 156, r => r.initial.join('、'))
const due = text('预计整改日期', 132, r => r.due)
const measures = text('整改措施', 220, r => r.submission?.measures)
const control = text('整改期间控制措施', 220, r => r.submission?.control)
const after = photos('整改照片', r => r.submission?.photos)
const review = column('隐患整改复核结果', 152, r => result(r.review_result))
const source = code('来源记录ID', r => r.id)
const rewardFields = [
  money('一般隐患奖励', r => r.level === '一般' ? r.amount : null),
  money('重大隐患奖励金额', r => r.level === '重大' ? r.amount : null),
  text('一般隐患奖励核定人', 172, r => r.level === '一般' ? r.awarded_by : null),
  text('重大隐患奖励核定人', 172, r => r.level === '重大' ? r.awarded_by : null),
]

const reports = [
  description, place, department, workshop, position, level, reporter, reportedAt, before,
  text('核查人', 110, r => r.checker), check,
  // The original two action columns are read-only here. Only the Feishu card accepts a decision.
  column('符合', 80, r => r.initial_result === '符合要求' ? '已选' : empty),
  column('不符合', 86, r => r.initial_result === '不符合要求' ? '已选' : empty),
  leaders, text('隐患整改人员', 172, r => r.workers.join('、')), measures, due, control, after, review,
  ...rewardFields, initial,
  column('初核状态', 122, r => {
    if (r.initial_result) return <Tag color={r.initial_result === '符合要求' ? 'success' : 'error'}>
      {r.initial_result === '符合要求' ? '已通过' : '未通过'}
    </Tag>
    return <Tag>{r.phase === '待配置核查' ? '待配置核查' : '待核查'}</Tag>
  }),
  code('本轮初核码', r => r.initial_code), code('首轮核查人标识', r => r.checker_id),
  text('最近核查原因', 208, r => r.check_reason),
  // Initial checks have no supplemental form. Rectification photos belong to the later phase.
  column('最近补充说明', 196, () => empty), column('最近补充照片', 128, () => empty),
]

const rectifications = [
  check, column('进度说明', 174, r => r.dispatched_at ? '第' + r.round_no + '轮 · ' + r.phase : r.phase),
  workshop, leaders, text('派单时所选人员', 172, r => r.workers.join('、')), due,
  timestamp('确认派单时间', r => r.dispatched_at), text('本轮提交人', 124, r => r.submission?.actor),
  timestamp('整改提交时间', r => r.submission?.at), measures, control, after,
  text('原核查人', 120, r => r.checker), initial, timestamp('最近复核时间', r => r.reviewed_at),
  text('最近退回原因', 210, r => r.return_reason), review, timestamp('闭环时间', r => r.closed_at),
  description, place, before, level, reporter, reportedAt, department, position, source,
]

const rewards = [
  ...rewardFields, review, source, code('核定码', r => r.award), level,
  text('隐患概况', 300, r => r.workshop + ' · ' + r.place + '（' + r.level + '）' + r.description),
  reporter, column('核定状态', 118, r => r.amount === null
    ? <Tag color="processing">待核定</Tag> : <Tag color="success">{r.closed_at ? '已闭环' : '已核定'}</Tag>),
  code('核定回执ID', r => r.award_receipt), timestamp('核定时间', r => r.awarded_at),
  timestamp('通知上报人时间', r => r.notified_at),
]

// Receipt data belongs to this submission, never to the latest successful round of the case.
const accepted = (row: Row) => row.receipt_row && row.receipt_row.action !== '回执不采纳' ? row.receipt_row : null
const actor = (title: string) => text(title, 118, r => r.receipt_row?.actor)
const at = (title: string) => timestamp(title, r => r.receipt_row?.at)
const task = code('TaskID', r => r.receipt_row?.task_id)
const receiptStatus = (title: string) => column(title, 142, r => {
  const item = r.receipt_row
  if (!item) return empty
  if (item.action === '回执不采纳') return <Tag color="error">未采纳</Tag>
  if (item.action === '退回补充' || item.action === '不符合要求') return <Tag color="warning">已退回</Tag>
  return <Tag color="success">{item.action === '复核通过' ? '已通过' : '已采纳'}</Tag>
})

const dispatch = [
  text('选择整改人员', 190, r => accepted(r)?.remark),
  text('预计整改日期', 132, r => accepted(r) ? r.due : null), task,
  text('整改人员名单', 190, r => accepted(r) ? r.workers.join('、') : null),
  actor('派单人'), at('派单提交时间'), code('派单回执号', r => r.receipt_row?.receipt_id),
]

const submissions = [
  text('整改措施', 220, r => accepted(r)?.measures), text('整改期间控制措施', 220, r => accepted(r)?.control),
  photos('整改照片', r => accepted(r)?.photos), task, actor('实际提交人'), at('实际提交时间'), source,
  receiptStatus('回执状态'), text('对应核查分支', 164, r => r.initial.join('、')),
  code('回执编号', r => r.receipt_row?.receipt_id ?? accepted(r)?.receipt),
]

const reviews = [
  column('复核结论', 124, r => {
    const action = accepted(r)?.action
    return result(action === '复核通过' ? '符合要求' : action)
  }),
  text('退回原因', 224, r => accepted(r)?.remark),
  code('ReviewID', r => r.receipt_row?.task_id ?? r.receipt_row?.receipt),
  actor('复核人'), at('复核时间'), source, receiptStatus('复核处理状态'),
  code('复核回执号', r => r.receipt_row?.receipt_id),
]

const awards = [
  money('核定金额', r => accepted(r) ? r.amount : null),
  code('AwardID', r => r.receipt_row?.task_id ?? r.receipt_row?.receipt),
  actor('核定人'), at('核定时间'), source, receiptStatus('处理状态'),
]

const sheets = { reports, rectifications, rewards, dispatch, submissions, reviews, awards } satisfies Record<Sheet, TableColumnsType<Row>>

export function ledgerColumns(sheet: Sheet): TableColumnsType<Row> {
  return sheets[sheet]
}
