import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { LeftOutlined, RightOutlined } from '@ant-design/icons'
import { App, Button, DatePicker, Select, Space, Typography } from 'antd'
import dayjs from 'dayjs'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, reportQuery, type EntryCardDayProgress, type EntryCardSchedule, type EntryCardSettings, type EntryCardSettingsWrite } from '@/lib/api/energy-ledger'
import { shanghaiDate } from './useEntryCardFields'
import styles from './EnergySettingsClient.module.css'

export function formatSendDates(dates: string[]) {
  const ranges: number[][] = []
  for (const date of dates) {
    const n = Number(date.slice(-2))
    const last = ranges.at(-1)
    if (last && last[1] + 1 === n) last[1] = n
    else ranges.push([n, n])
  }
  return dayjs(dates[0]).format('YYYY年M月') +
    ranges.map(([start, end]) => start === end ? start : `${start}–${end}`).join('、') + '日'
}

const shanghaiTime = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit' })
const scopes = ['全月', '周一至周五', '周末'] as const
export type TemplatePreview = { name: string; scope: typeof scopes[number] | string[] }

export type TemplateDraft = { name: string; month: string; days?: EntryCardSchedule[] }

function hasPlan(plan: EntryCardSchedule) {
  return Boolean(plan.send_time && (plan.recipient_id || plan.assignments?.length))
}

function progressLabel(progress: EntryCardDayProgress) {
  const { completed, failed, pending, total } = progress
  if (failed) return { tone: 'error', text: '填报异常', short: '异常' }
  if (completed === total) return { tone: 'done', text: '已完成', short: '完成' }
  if (completed) return { tone: 'waiting', text: `已填 ${completed}/${total}`, short: '部分' }
  if (pending === total) return { tone: 'waiting', text: '发送中', short: '发送中' }
  return { tone: 'waiting', text: '待填报', short: '待填' }
}

export function EnergyEntryCalendar({ rows, settings, canConfigure, saving, preview, onPreview, onEdit, onRestore, onTemplate, onApplyTemplate, onDelete }: {
  rows: EntryCardSchedule[]
  settings: EntryCardSettings
  canConfigure: boolean
  saving: boolean
  preview?: TemplatePreview
  onPreview: (next?: TemplatePreview) => void
  onEdit: (row: EntryCardSchedule, dates: string[], source?: string) => void
  onTemplate: (row: EntryCardSchedule, template: TemplateDraft) => void
  onApplyTemplate: (draft: EntryCardSettingsWrite) => Promise<void>
  onDelete: (draft: EntryCardSettingsWrite) => Promise<void>
  onRestore: (row: EntryCardSchedule, dates: string[]) => Promise<void>
}) {
  const { modal } = App.useApp()
  const now = new Date()
  const today = shanghaiDate.format(now)
  const [month, setMonth] = useState(() => dayjs(today).startOf('month'))
  const [dataset, setDataset] = useState(rows[0].dataset)
  const [sourceDate, setSourceDate] = useState<string>()
  const [selected, setSelected] = useState<string[]>([])
  const anchor = useRef<string | undefined>(undefined)
  const daily = rows.find(row => row.dataset === dataset) ?? rows[0]
  const overrides = new Map((settings.dated_schedules ?? [])
    .filter(item => item.dataset === dataset)
    .map(({ send_date, ...plan }) => [send_date, plan]))
  const days = Array.from({ length: month.daysInMonth() }, (_, i) => month.date(i + 1))
  const period = month.format('YYYY-MM')
  const history = useQuery({
    queryKey: ['energy-ledger', 'entry-card-calendar', dataset, period],
    enabled: period <= today.slice(0, 7),
    refetchInterval: period === today.slice(0, 7) ? 60_000 : false,
    queryFn: async () => {
      const params = reportQuery({ dataset, year: month.year(), month: month.month() + 1 })
      const result = await ledgerRequest<EntryCardDayProgress[]>(`/entry-card-calendar?${params}`)
      if (!Array.isArray(result)) throw new Error('填报进度加载失败')
      return result
    },
  })
  const progress = new Map(history.data?.map(item => [item.send_date, item]))
  const templates = (settings.templates ?? []).filter(item => item.schedule.dataset === dataset)
  const template = canConfigure && preview ? templates.find(item => item.name === preview.name) : undefined
  const monthly = template?.daily_schedules ?? []
  const mismatch = Boolean(template && monthly.length !== days.length)
  const todayTime = !mismatch && period === today.slice(0, 7) ? monthly[Number(today.slice(-2)) - 1]?.send_time : undefined
  const elapsed = todayTime && todayTime <= shanghaiTime.format(now)
  const available = days.map(day => day.format('YYYY-MM-DD')).filter(date =>
    date >= today && date !== sourceDate && !progress.has(date) &&
    (date !== today || (!elapsed && !history.isPending && !history.isError)))
  const weekdays = available.filter(date => dayjs(date).day() % 6 !== 0)
  const weekends = available.filter(date => dayjs(date).day() % 6 === 0)

  const ranges = { 全月: available, 周一至周五: weekdays, 周末: weekends }
  const scope = template && preview ? preview.scope : selected
  const targets = typeof scope === 'string' ? ranges[scope] : scope

  function chooseTemplate(name?: string) {
    anchor.current = undefined
    onPreview(name ? { name, scope: template || selected.length ? scope : '全月' } : undefined)
  }

  function updateDates(next: string[]) {
    if (template) onPreview({ name: template.name, scope: next })
    else setSelected(next)
  }

  function selectDates(next: string[]) {
    anchor.current = undefined
    updateDates(next)
  }

  function changeMonth(day: dayjs.Dayjs | null) {
    if (!day || day.isSame(month, 'month')) return
    setMonth(day.startOf('month'))
    setSelected([])
    anchor.current = undefined
    onPreview()
  }

  function toggleDay(date: string, shift: boolean, ctrl: boolean) {
    const start = anchor.current
    if (shift && start && dates.includes(start)) {
      const [from, to] = [start, date].sort()
      updateDates(available.filter(value => dates.includes(value) || (value >= from && value <= to)))
      return
    }
    if (!ctrl && !template) {
      anchor.current = date
      updateDates(dates.length === 1 && dates[0] === date ? [] : [date])
      return
    }
    const picked = dates.includes(date)
    anchor.current = picked ? undefined : date
    updateDates(picked ? dates.filter(value => value !== date) : [...dates, date])
  }

  const names = new Map(settings.people.map(person => [person.id, person.name]))
  const dates = mismatch ? [] : available.filter(date => targets.includes(date))
  const custom = dates.filter(date => overrides.has(date))

  const first = overrides.get(dates[0]) ?? daily
  const copied = sourceDate ? overrides.get(sourceDate) ?? daily : undefined
  const plan = copied ?? first
  const fieldMonth = month.format('YYYY-MM-DD')
  const source = sourceDate ? `复制自 ${sourceDate}` : undefined

  const baseHint = !source && dates.length > 1 && custom.length
    ? `以 ${dates[0]} 的${overrides.has(dates[0]) ? '单独安排' : '日常计划'}为基础` : undefined

  function describe(row: EntryCardSchedule, compact = false) {
    const ids = row.recipient_id ? [row.recipient_id] : row.assignments?.map(item => item.recipient_id) ?? []
    const count = row.assignments?.reduce((sum, group) => sum + group.point_ids.length, 0)
    if (!hasPlan(row)) return '无定时发送'
    const recipients = ids.map(id => names.get(id) ?? '已失效').join('、')
    const timing = `${row.send_time} · ${recipients}`
    return compact ? timing : [timing, count ? count + ' 个字段' : '整表', row.previous_day ? '填报前一天' : '填报当天'].join(' · ')
  }

  function applyTemplate() {
    if (!template || mismatch || !dates.length || saving) return
    modal.confirm({
      centered: true,
      title: `应用${dataset}模板「${template.name}」？`,
      width: 620,
      content: <div className={styles.planSummary}>
        <span>{formatSendDates(dates)} 共 {dates.length} 天将按模板替换，其他日期不变。</span>
        {custom.length > 0 && <Typography.Text type="warning">将覆盖单独安排 · {formatSendDates(custom)}</Typography.Text>}
        <div style={{ maxHeight: '40vh', overflow: 'auto' }}>
          {dates.map(date => <div key={date}>{date} · {describe(monthly[Number(date.slice(-2)) - 1])}</div>)}
        </div>
      </div>,
      okText: '确认保存', cancelText: '取消',
      onOk: () => onApplyTemplate({
        version: settings.version, apply_template: template.name,
        send_dates: dates, schedules: [{ dataset, previous_day: false }],
      }),
    })
  }

  function removeTemplate(name: string) {
    modal.confirm({
      centered: true,
      title: `删除${dataset}模板「${name}」？`,
      content: '删除后不能再应用此模板，已排日期和日常计划不变。',
      okText: '确认删除', cancelText: '取消', okButtonProps: { danger: true },
      onOk: () => onDelete({
        version: settings.version, schedules: [{ dataset, previous_day: false }],
        template: { name, field_month: fieldMonth, action: 'delete' },
      }),
    })
  }

  function restore() {
    modal.confirm({
      centered: true,
      title: `恢复${dataset}日常计划？`,
      content: `${formatSendDates(custom)} 的单独安排将移除，之后按日常计划执行。`,
      okText: '确认恢复', cancelText: '取消',
      onOk: () => onRestore(daily, custom),
    })
  }

  return <div className={styles.calendarPanel} inert={saving}>
    <div className={styles.calendarToolbar} data-preview={template ? true : undefined}>
      <div className={styles.calendarTools} role="group" aria-label="数据表与月份">
        <div className={styles.actions}>
          <Typography.Text strong>发送日期（北京时间）</Typography.Text>
          <Typography.Text type="secondary">日常计划 · {describe(daily)}</Typography.Text>
        </div>
        <div className={styles.actions}>
          <Select style={{ minWidth: 120 }} aria-label="原始数据表" value={dataset} options={rows.map(row => ({ value: row.dataset }))}
            onChange={value => { setDataset(value); setSelected([]); anchor.current = undefined; setSourceDate(undefined); onPreview() }} />
          <Space.Compact>
            <Button aria-label="上个月" icon={<LeftOutlined />} disabled={period === '2000-01'}
              onClick={() => changeMonth(month.subtract(1, 'month'))} />
            <DatePicker style={{ width: 136 }} aria-label="排班月份" picker="month" allowClear={false} format="YYYY年MM月"
              value={month} minDate={dayjs('2000-01-01')} maxDate={dayjs('2100-12-31')} onChange={changeMonth} />
            <Button aria-label="下个月" icon={<RightOutlined />} disabled={period === '2100-12'}
              onClick={() => changeMonth(month.add(1, 'month'))} />
          </Space.Compact>
          <Button size="small" disabled={period === today.slice(0, 7)} onClick={() => changeMonth(dayjs(today))}>本月</Button>
        </div>
      </div>
      {canConfigure && <>
        <div className={styles.calendarTools} role="group" aria-label="月排班模板">
          <div className={styles.actions}>
            <Typography.Text strong>{sourceDate ? '复制排班' : '月排班模板'}</Typography.Text>
            {template && !mismatch && <Typography.Text type="secondary">{template.name} · {monthly.length} 天</Typography.Text>}
            {mismatch && <Typography.Text type="danger" role="status">{monthly.length
              ? `${month.format('YYYY年M月')}有 ${days.length} 天，与模板的 ${monthly.length} 天不匹配`
              : '旧模板未设置月份，请编辑后再应用'}</Typography.Text>}
          </div>
          <div className={styles.actions}>
            {sourceDate ? <>
              <Typography.Text strong>复制自 {sourceDate}</Typography.Text>
              <Button size="small" onClick={() => setSourceDate(undefined)}>取消复制</Button>
              <Typography.Text>{describe(plan)}</Typography.Text>
            </> : <>
              <Select id="energy-plan-template" aria-label="排班模板" placeholder="选择模板预览排班" className={styles.templateSelect}
                showSearch={{ optionFilterProp: 'label' }} allowClear value={template?.name} notFoundContent="暂无模板，请先新建模板"
                options={templates.map(item => ({
                  value: item.name, label: [item.name, item.field_month && dayjs(item.field_month).format('YYYY年M月'),
                    item.daily_schedules?.length ? item.daily_schedules.length + ' 天' : '未设置月份'].filter(Boolean).join(' · '),
                }))}
                onChange={chooseTemplate} />
              {template ? <>
                <Button onClick={() => chooseTemplate()}>取消选择模板</Button>
                <Button type="text" onClick={() => onTemplate(template.schedule, { name: template.name, month: template.field_month ?? fieldMonth, days: monthly })}>编辑模板</Button>
                <Button type="text" danger onClick={() => removeTemplate(template.name)}>删除模板</Button>
              </> : <Button type="primary" ghost onClick={() => onTemplate(dates.length === 1 ? first : daily, { name: '', month: fieldMonth })}>新建模板</Button>}
            </>}
          </div>
        </div>
        <div className={styles.calendarTools} role="group" aria-label="快捷选日">
          <div className={styles.actions}>
            <Typography.Text strong>{template ? '适用日期' : '快捷选日'}</Typography.Text>
            <Typography.Text type="secondary">{template ? '点击日期可选中或取消' : '按住 Ctrl 点击日期可多选'}</Typography.Text>
          </div>
          <div className={styles.actions}>
            {scopes.map(key => <Button key={key} size="small" disabled={mismatch || !ranges[key].length}
              aria-pressed={template ? scope === key : undefined} type={scope === key ? 'primary' : 'default'}
              onClick={() => {
                anchor.current = undefined
                if (template) onPreview({ name: template.name, scope: key })
                else selectDates(ranges[key])
              }}>{!template && key === '全月' ? '全选可排日期' : key}</Button>)}
            {template && <Button size="small" disabled={mismatch} aria-pressed={Array.isArray(scope)} type={Array.isArray(scope) ? 'primary' : 'default'}
              onClick={() => { if (!Array.isArray(scope)) selectDates([]) }}>自选日期</Button>}
            <Button size="small" disabled={!dates.length} onClick={() => selectDates([])}>清空选择</Button>
          </div>
        </div>
        <div className={styles.calendarTools} role="group" aria-label="所选日期操作">
          <div className={styles.actions}>
            <Typography.Text strong type={template && !mismatch ? 'warning' : undefined}>{mismatch ? '无法预览' : template ? '排班预览 · 未保存' : '所选日期操作'}</Typography.Text>
            {template && !mismatch && <Typography.Text>{dates.length ? formatSendDates(dates) : available.length ? '请选择发送日期' : '本月暂无可排日期'}</Typography.Text>}
            {template && custom.length > 0 && <Typography.Text type="warning">将覆盖单独安排 · {formatSendDates(custom)}</Typography.Text>}
            {!template && dates.length === 1 && !source && <Typography.Text>{dates[0]} · {describe(first)}</Typography.Text>}
            {!template && dates.length > 1 && <Typography.Text type="secondary">
              {formatSendDates(dates)}{baseHint && ` · ${baseHint}`}
            </Typography.Text>}
          </div>
          <div className={styles.actions}>
            <Typography.Text strong={dates.length > 0} aria-live="polite">已选 {dates.length} 天{custom.length ? `（${custom.length} 天已单独安排）` : ''}</Typography.Text>
            {template ? <Button type="primary" disabled={!dates.length || saving}
              onClick={applyTemplate}>核对并应用模板</Button>
              : <Button type="primary" disabled={!dates.length || saving} onClick={() => onEdit(plan, dates, source ?? baseHint)}>
              {sourceDate ? '复制到所选日期' : '设置所选日期'}
            </Button>}
            {!template && !source && <Button title="选择一天作为来源，再选择目标日期" disabled={dates.length !== 1 || !hasPlan(first)}
              onClick={() => { setSourceDate(dates[0]); selectDates([]) }}>复制排班</Button>}
            {custom.length > 0 && (template || custom.length < dates.length) &&
              <Button onClick={() => selectDates(dates.filter(date => !overrides.has(date)))}>排除单独安排</Button>}
            {custom.length > 0 && !template && !source && <Button onClick={restore}>恢复日常计划</Button>}
          </div>
        </div>
      </>}
    </div>
    {history.isError && <PlatformNotice type="error" title="本月填报进度加载失败" showRulesLink={false}
      action={<Button size="small" loading={history.isFetching} onClick={() => void history.refetch()}>重新加载进度</Button>} />}
    <div className={styles.calendar} role="group" aria-label="发送日期（北京时间）">
      {Array.from('一二三四五六日', weekday => <Typography.Text type="secondary" key={weekday}>周{weekday}</Typography.Text>)}
      {days.map(day => {
        const date = day.format('YYYY-MM-DD')
        const plan = overrides.get(date) ?? daily
        const overridden = overrides.has(date)
        const picked = dates.includes(date)
        const proposed = picked ? monthly[day.date() - 1] : undefined
        const origin = date === sourceDate
        const past = date < today
        const isToday = date === today
        const relative = past ? '已过' : isToday ? '今天' : '未来'
        const record = progress.get(date)
        const stopped = overridden && !hasPlan(plan)
        const scheduled = stopped ? '停发' : overridden ? '调整排班' : hasPlan(plan) ? '日常排班' : '未排班'
        const schedule = past && !overridden ? (record ? '已排班' : '') : scheduled
        const status = record ? progressLabel(record)
          : date <= today && (history.isError || history.isPending)
            ? { tone: 'muted', text: history.isError ? '进度未知' : '加载中', short: history.isError ? '未知' : '…' }
            : past ? { tone: 'muted', text: '无发送记录', short: '无记录' }
              : { tone: overridden ? 'custom' : hasPlan(plan) ? 'daily' : 'muted',
                  text: scheduled, short: stopped ? '停发' : overridden ? '调整' : hasPlan(plan) ? '日常' : '未排' }
        const display = proposed
          ? overridden
            ? { tone: 'waiting', text: '预览 · 覆盖', short: '覆盖' }
            : { tone: 'custom', text: '模板预览', short: '预览' }
          : status
        const detail = record ? `已完成 ${record.completed}/${record.total} 张卡片，异常 ${record.failed} 张` : ''
        const label = [date, relative, schedule !== status.text && schedule, status.text, detail,
          (!past || overridden) && describe(plan), origin && '复制来源',
          proposed && `模板预览 · ${describe(proposed)}`, isToday && elapsed && !record && '模板发送时间已过'].filter(Boolean).join(' · ')
        const summary = proposed ? describe(proposed, true) : overridden && !stopped && !past && !record ? describe(plan, true) : ''
        const selectable = canConfigure && !mismatch && available.includes(date)
        return <Button type="text" key={date} aria-pressed={picked} aria-label={label}
          title={selectable && !template ? label + ' · Ctrl 点击多选，Shift 点击连选' : label}
          aria-current={isToday ? 'date' : undefined}
          data-period={past ? 'past' : isToday ? 'today' : 'future'}
          data-tone={display.tone} data-preview={proposed ? true : undefined}
          disabled={!selectable}
          style={{ gridColumnStart: day.date() === 1 ? (day.day() || 7) : undefined }}
          onClick={event => toggleDay(date, event.shiftKey, event.ctrlKey || event.metaKey)}>
          <span className={styles.dateLine}>
            <strong>{picked && '✓ '}{day.date()}</strong>
            <span>{origin ? '来源' : relative}</span>
          </span>
          <span className={styles.dayDetails}>
            <span className={styles.dayStatus}>
              <span className={styles.fullStatus}>
                {!proposed && overridden && status.text !== scheduled && '调整 · '}
                {display.text}{record && record.completed === record.total && ' ✓'}
              </span>
              <span className={styles.shortStatus}>{origin ? '来源' : display.short}</span>
            </span>
            {summary && <span className={styles.daySummary}>{summary}</span>}
            {proposed && <span className={styles.previewTime}>{proposed.send_time}</span>}
          </span>
        </Button>
      })}
    </div>
  </div>
}
