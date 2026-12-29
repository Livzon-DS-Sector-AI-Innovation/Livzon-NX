// @vitest-environment happy-dom
import { Table } from 'antd'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ledgerColumns } from './LedgerColumns'
import { sheets, type Row, type Sheet } from './reportingConfig'

const now = '2026-12-27T12:13:00Z'
const current: NonNullable<Row['submission']> = {
  action: '整改回执已采纳', actor: '本轮人员', steps: ['04.01'], round_no: 2, at: now, remark: '',
  measures: '第二轮措施', control: '第二轮控制', photos: ['after'], receipt: 'review-2',
}
const record: Row = {
  id: 'case-id', created_at: '2026-12-26T00:00:00Z', reported_at: now, workshop: '发生车间',
  place: '材料库', description: '测试隐患', phase: '已闭环', mode: '测试', level: '一般',
  reporter: '上报员工', reporter_department: '上报车间', reporter_position: '巡检员', before: ['before'],
  initial: ['核查甲', '核查乙'], checker: '核查乙', checker_id: 'checker-2', initial_code: 'check-id',
  initial_result: '符合要求', check_reason: '', leaders: ['负责人'], workers: ['整改甲', '整改乙'],
  dispatched_at: now, pending: [], due: '2026-12-30', round_no: 2, submission: current,
  reviewed_at: now, review_result: '符合要求', return_reason: '补充照片', closed_at: now,
  amount: '0.00', award: 'award-id', awarded_at: now, awarded_by: '核定员工', award_receipt: 'award-receipt',
  notified_at: now, failed: 0, receipt_index: null, receipt_row: null,
}

function cells(sheet: Sheet, changes: Partial<Row> = {}) {
  const columns = ledgerColumns(sheet)
  const host = document.createElement('div')
  host.innerHTML = renderToStaticMarkup(<Table<Row> rowKey="id" columns={columns}
    dataSource={[{ ...record, ...changes }]} pagination={false} />)
  const values = host.querySelectorAll('tbody tr[data-row-key] td')
  expect(values).toHaveLength(columns.length)
  return Object.fromEntries(columns.map((col, index) => [String(col.key), values[index]]))
}

describe('七张隐患台账的可见字段', () => {
  it('按原多维表格逐表核对全部可见列名、顺序和独立列键', () => {
    expect(sheets.map(({ key }) => {
      const columns = ledgerColumns(key)
      expect(new Set(columns.map(col => col.key)).size).toBe(columns.length)
      expect(columns.every(col => Number(col.width) > 0)).toBe(true)
      return columns.map(col => col.title)
    })).toEqual([
      ['隐患描述', '隐患部位', '上报人所在车间', '隐患所在车间', '上报人所在岗位', '风险等级',
        '上报人', '日期', '隐患照片', '核查人', '隐患是否符合要求', '符合',
        '不符合', '隐患整改负责人', '隐患整改人员', '整改措施', '预计整改日期', '整改期间控制措施',
        '整改照片', '隐患整改复核结果', '一般隐患奖励', '重大隐患奖励金额', '一般隐患奖励核定人', '重大隐患奖励核定人',
        '初次核查分支', '初核状态', '本轮初核码', '首轮核查人标识', '最近核查原因', '最近补充说明',
        '最近补充照片'],
      ['隐患是否符合要求', '进度说明', '隐患所在车间', '隐患整改负责人', '派单时所选人员', '预计整改日期',
        '确认派单时间', '本轮提交人', '整改提交时间', '整改措施', '整改期间控制措施', '整改照片',
        '原核查人', '初次核查分支', '最近复核时间', '最近退回原因', '隐患整改复核结果', '闭环时间',
        '隐患描述', '隐患部位', '隐患照片', '风险等级', '上报人', '日期',
        '上报人所在车间', '上报人所在岗位', '来源记录ID'],
      ['一般隐患奖励', '重大隐患奖励金额', '一般隐患奖励核定人', '重大隐患奖励核定人', '隐患整改复核结果', '来源记录ID',
        '核定码', '风险等级', '隐患概况', '上报人', '核定状态', '核定回执ID',
        '核定时间', '通知上报人时间'],
      ['选择整改人员', '预计整改日期', 'TaskID', '整改人员名单', '派单人', '派单提交时间',
        '派单回执号'],
      ['整改措施', '整改期间控制措施', '整改照片', 'TaskID', '实际提交人', '实际提交时间',
        '来源记录ID', '回执状态', '对应核查分支', '回执编号'],
      ['复核结论', '退回原因', 'ReviewID', '复核人', '复核时间', '来源记录ID',
        '复核处理状态', '复核回执号'],
      ['核定金额', 'AwardID', '核定人', '核定时间', '来源记录ID', '处理状态'],
    ])
  })

  it('分开上报车间和发生车间，按提交时间展示，初核列只读，未启用的补充列不借用整改材料', () => {
    const c = cells('reports')
    expect(c.上报人所在车间.textContent).toBe('上报车间')
    expect(c.隐患所在车间.textContent).toBe('发生车间')
    expect(c.日期.querySelector('time')?.getAttribute('datetime')).toBe(now)
    expect(c.符合.textContent).toBe('已选')
    expect(c.符合.querySelector('button')).toBeNull()
    expect(c.不符合.textContent).toBe('—')
    expect(c.最近补充照片.textContent).toBe('—')
    expect(c.隐患照片.querySelector('img')?.getAttribute('src')).toBe('/api/v1/safety/hazard-reporting/records/case-id/photos/before')
    expect(c.整改照片.querySelector('img')?.getAttribute('src')).toContain('/photos/after')
    const failed = cells('reports', { initial_result: '不符合要求', check_reason: '重复上报' })
    expect(failed.初核状态.textContent).toBe('未通过')
    expect(failed.最近核查原因.textContent).toBe('重复上报')
  })

  it('分级核定金额允许为零，未核定时留空', () => {
    const general = cells('rewards')
    expect(general.一般隐患奖励.textContent).toBe('0.00 元')
    expect(general.重大隐患奖励金额.textContent).toBe('—')
    const major = cells('rewards', { level: '重大', amount: '60.00' })
    expect(major.重大隐患奖励金额.textContent).toBe('60.00 元')
    expect(major.重大隐患奖励核定人.textContent).toBe('核定员工')
    expect(major.一般隐患奖励核定人.textContent).toBe('—')
    expect(cells('rewards', { amount: null, awarded_by: '', closed_at: null }).核定状态.textContent).toBe('待核定')
  })

  it('历史回执保留自身材料、办理人和退回意见，主表展示最新材料', () => {
    const first = { ...current, round_no: 1, measures: '第一轮措施', actor: '原提交人',
      photos: ['first'], receipt: 'first-receipt', task_id: 'first-task' }
    const submitted = cells('submissions', { receipt_row: first })
    expect(submitted.整改措施.textContent).toBe('第一轮措施')
    expect(submitted.实际提交人.textContent).toBe('原提交人')
    expect(submitted.整改照片.querySelector('img')?.getAttribute('src')).toContain('/photos/first')
    expect(submitted.TaskID.textContent).toBe('first-task')
    expect(submitted.回执编号.textContent).toBe('first-receipt')
    const reviewed = cells('reviews', {
      receipt_row: { ...first, action: '退回补充', remark: '缺少照片', receipt_id: 'review-no' },
    })
    expect(reviewed.复核结论.textContent).toBe('退回补充')
    expect(reviewed.退回原因.textContent).toBe('缺少照片')
    expect(reviewed.复核处理状态.textContent).toBe('已退回')
    expect(reviewed.复核回执号.textContent).toBe('review-no')
    const main = cells('rectifications')
    expect(main.整改措施.textContent).toBe('第二轮措施')
    expect(main.进度说明.textContent).toBe('第2轮 · 已闭环')
  })

  it('派单回执呈现派单人，未采纳的回执不混入主表核定金额或照片', () => {
    const dispatch = cells('dispatch', {
      receipt_row: { ...current, action: '车间派单', actor: '负责人', remark: '整改甲、整改乙' },
    })
    expect(dispatch.派单人.textContent).toBe('负责人')
    expect(dispatch.整改人员名单.textContent).toBe('整改甲、整改乙')
    const invalid = { ...current, action: '回执不采纳', remark: '重复提交' }
    const award = cells('awards', { receipt_row: invalid })
    expect(award.核定金额.textContent).toBe('—')
    expect(award.处理状态.textContent).toBe('未采纳')
    expect(cells('submissions', { receipt_row: invalid }).整改照片.querySelector('img')).toBeNull()
  })
})
