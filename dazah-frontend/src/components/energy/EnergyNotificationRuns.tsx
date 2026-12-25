import { useEffect, useRef, useState, type ComponentRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, DatePicker, Input, Modal, Select, Table, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import { retryLedgerNotification } from '@/actions/energy-ledger'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, reportQuery, resolveLedgerAction, type Notification } from '@/lib/api/energy-ledger'
import { getUserErrorMessage } from '@/lib/user-error'
import type { components, paths } from '@/types/generated/schema'
import { EnergyCardReceiptRetry, energyNotificationKey as notificationKey } from './EnergyCardReceiptRetry'
import styles from './EnergySettingsClient.module.css'

const notificationPageSize = 10
const notificationIdleInterval = 5_000
const notificationActiveInterval = 2_000
const recipientDebounce = 250
type NotificationQuery = NonNullable<paths['/api/v1/energy/notification-runs']['get']['parameters']['query']>
type NotificationFilters = { [Key in Exclude<keyof NotificationQuery, 'page' | 'page_size'>]?: NonNullable<NotificationQuery[Key]> }
const sendStatus: Partial<Record<string, { label: string; color: string }>> = {
  unknown: { label: '结果未知', color: 'warning' },
  missed: { label: '跨天未发', color: 'warning' },
  closed: { label: '已核验关闭', color: 'default' },
  pending: { label: '待发送', color: 'default' },
  sending: { label: '发送中', color: 'default' },
  retry: { label: '待重试', color: 'warning' },
  failed: { label: '发送失败', color: 'error' },
  sent: { label: '已发送', color: 'success' },
  skipped: { label: '已跳过', color: 'default' },
}
const saveStatus: Partial<Record<string, { label: string; color: string }>> = {
  sent: { label: '未保存', color: 'default' },
  received: { label: '已收件，待写入', color: 'default' },
  completed: { label: '填报已保存', color: 'success' },
  submission_failed: { label: '填报写入失败', color: 'error' },
}
const shanghaiMinute = new Intl.DateTimeFormat('sv-SE', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Shanghai',
})

function formatNotificationTime(value?: string | null) {
  const timestamp = value ? Date.parse(value) : NaN
  return Number.isNaN(timestamp) ? '—' : <time dateTime={value ?? undefined}>{shanghaiMinute.format(timestamp)}</time>
}

function NotificationRetry({ row }: { row: Notification }) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  type Review = components['schemas']['NotificationReview']
  const [review, setReview] = useState(false)
  const [reason, setReason] = useState('')
  const saving = row.status === 'submission_failed'
  const uncertain = row.status === 'unknown' || row.status === 'missed'
  const retry = useMutation({
    mutationFn: (decision?: Review) => resolveLedgerAction(decision
      ? retryLedgerNotification(row.id, decision) : retryLedgerNotification(row.id)),
    onSuccess: async (_, decision) => {
      setReview(false)
      setReason('')
      await client.cancelQueries({ queryKey: notificationKey })
      await client.invalidateQueries({ queryKey: notificationKey })
      message.success(decision?.action === 'dismiss' ? '已关闭，不再补发' : decision?.action === 'save' ? '已安排重新保存' : '消息已加入重试队列')
    },
  })
  if (uncertain || (saving && row.failed_values?.length)) {
    const disabled = !reason.trim() || retry.isPending
    return <>
      <Button size="small" onClick={() => setReview(true)}>{saving ? '核对并保存' : '核验结果'}</Button>
      <Modal open={review} title={saving ? '核对填报内容' : '核验发送结果'}
        onCancel={() => { if (!retry.isPending) setReview(false) }}
        footer={<div className={styles.buttons}>
          <Button disabled={retry.isPending} onClick={() => setReview(false)}>取消</Button>
          {uncertain && <Button disabled={disabled} onClick={() => retry.mutate({ action: 'dismiss', reason })}>关闭不补发</Button>}
          <Button type="primary" danger={uncertain} disabled={disabled} loading={retry.isPending}
            onClick={() => retry.mutate({ action: saving ? 'save' : 'resend', reason })}>
            {saving ? '重新保存' : '确认未收到并补发'}
          </Button>
        </div>}>
        <p>{row.reading_date} · {row.dataset} · {row.recipient_name || '原收件人'}</p>
        <p>任务编号 {row.id}</p>
        {saving ? <>
          <p>将使用原提交内容重新校验并保存，字段已变更时会停止写入。</p>
          <ul>{row.failed_values?.map((line, index) => <li key={index}>{line}</li>)}</ul>
        </> : <p>请先与收件人核实。已收到或无需补发时请选择关闭，重复发送可能产生多张卡片。</p>}
        <label htmlFor={row.id}>处理原因（必填）</label>
        <Input.TextArea id={row.id} value={reason} maxLength={300} onChange={event => setReason(event.target.value)} />
        {retry.error && <Typography.Text type="danger" aria-live="polite">{getUserErrorMessage(retry.error.message, '处理未完成')}</Typography.Text>}
      </Modal>
    </>
  }
  if (!['failed', 'retry'].includes(row.status) && !retry.isPending) return '—'
  return <div className={styles.rowAction}>
    <Button size="small" loading={retry.isPending} onClick={() => modal.confirm({
      title: '重试发送能源消息？',
      content: `该消息将重新进入飞书发送队列${row.recipient_name ? `，收件人为${row.recipient_name}` : ''}。`,
      okText: '确认重试',
      cancelText: '取消',
      onOk: () => retry.mutate(undefined),
    })}>重试</Button>
    {retry.error && <Typography.Text type="danger" aria-live="polite">{getUserErrorMessage(retry.error.message, '消息重试未完成')}</Typography.Text>}
  </div>
}

function notificationPageQuery(page: number, filters: NotificationFilters) {
  const query = reportQuery({ page, page_size: notificationPageSize, ...filters })
  return {
    queryKey: [...notificationKey, page, filters],
    queryFn: () => ledgerRequest<Notification[]>(`/notification-runs?${query}`),
    staleTime: 0,
  }
}

export function EnergyNotificationRuns({ active, canRetry, canRetryReceipt }: {
  active: boolean
  canRetry: boolean
  canRetryReceipt: boolean
}) {
  const [{ page, filters }, setView] = useState<{ page: number; filters: NotificationFilters }>({ page: 1, filters: {} })
  const [recipient, setRecipient] = useState('')
  const table = useRef<ComponentRef<typeof Table>>(null)
  useEffect(() => {
    const name = recipient.trim() || undefined
    const timer = setTimeout(() => {
      setView(view => view.filters.recipient === name
        ? view : { page: 1, filters: { ...view.filters, recipient: name } })
    }, recipientDebounce)
    return () => clearTimeout(timer)
  }, [recipient])

  const notifications = useQuery({
    ...notificationPageQuery(page, filters),
    enabled: active,
    refetchOnWindowFocus: true,
    refetchInterval: ({ state }) => {
      if (!active) return false
      const processing = state.data?.some(row => row.receipt_status === 'pending' || ['pending', 'sending', 'received'].includes(row.status)
        || (row.status === 'retry' && (!row.next_attempt_at
          || Date.parse(row.next_attempt_at) <= Date.now() + notificationIdleInterval)))
      return processing ? notificationActiveInterval : notificationIdleInterval
    },
  })
  const fullPage = notifications.data?.length === notificationPageSize
  const nextPage = useQuery({
    ...notificationPageQuery(page + 1, filters),
    enabled: active && fullPage,
    refetchInterval: active && fullPage ? notificationIdleInterval : false,
  })
  const canGoNext = fullPage && (Boolean(nextPage.data?.length) || nextPage.isError)
  const filtered = Object.values(filters).some(Boolean)
  const dateRange = filters.reading_date_from || filters.reading_date_to
    ? [filters.reading_date_from ? dayjs(filters.reading_date_from) : null, filters.reading_date_to ? dayjs(filters.reading_date_to) : null] as const : null

  function changePage(next: number) {
    table.current?.scrollTo({ top: 0 })
    setView(view => ({ ...view, page: next }))
  }

  function filter(next: Partial<NotificationFilters>) {
    table.current?.scrollTo({ top: 0 })
    setView(view => ({ page: 1, filters: { ...view.filters, ...next } }))
  }

  function clearFilters() {
    table.current?.scrollTo({ top: 0 })
    setRecipient('')
    setView({ page: 1, filters: {} })
  }

  return <section className={styles.section} aria-label="消息记录">
    <div className={styles.notificationFilters} role="group" aria-label="消息筛选">
      <div className={styles.notificationFilter}>
        <label htmlFor="energy-notification-type">消息类型</label>
        <Select<NotificationFilters['message_type']> id="energy-notification-type" aria-label="消息类型" allowClear placeholder="全部类型"
          value={filters.message_type} onChange={message_type => filter({ message_type })}
          options={[{ value: 'entry_card', label: '填报卡片' }, { value: 'submission_receipt', label: '提交回执' }]} />
      </div>
      <div className={styles.notificationFilter}>
        <label htmlFor="energy-notification-recipient">收件人</label>
        <Input id="energy-notification-recipient" allowClear maxLength={160} placeholder="输入姓名" value={recipient}
          onChange={event => setRecipient(event.target.value)} />
      </div>
      <div className={`${styles.notificationFilter} ${styles.notificationDateFilter}`}>
        <label htmlFor="energy-notification-date-from">填报日期</label>
        <DatePicker.RangePicker id={{ start: 'energy-notification-date-from', end: 'energy-notification-date-to' }}
          aria-label="填报日期范围" placeholder={['开始日期', '结束日期']} allowEmpty={[true, true]}
          value={dateRange ? [...dateRange] : null} onChange={range => filter({
            reading_date_from: range?.[0]?.format('YYYY-MM-DD'),
            reading_date_to: range?.[1]?.format('YYYY-MM-DD'),
          })} />
      </div>
      <div className={styles.notificationFilter}>
        <label htmlFor="energy-notification-send-status">发送状态</label>
        <Select<NotificationFilters['send_status']> id="energy-notification-send-status" aria-label="发送状态" allowClear placeholder="全部状态"
          value={filters.send_status} onChange={send_status => filter({ send_status })}
          options={Object.entries(sendStatus).map(([value, status]) => ({ value, label: status?.label }))} />
      </div>
      <div className={styles.notificationFilter}>
        <label htmlFor="energy-notification-save-status">保存状态</label>
        <Select<NotificationFilters['save_status']> id="energy-notification-save-status" aria-label="保存状态" allowClear placeholder="全部状态"
          value={filters.save_status} onChange={save_status => filter({ save_status })}
          options={Object.entries(saveStatus).map(([value, status]) => ({ value: value === 'sent' ? 'unsaved' : value, label: status?.label }))} />
      </div>
      <Button disabled={!filtered && !recipient} onClick={clearFilters}>清空筛选</Button>
    </div>
    {notifications.error && <PlatformNotice
      type="error"
      title={getUserErrorMessage(notifications.error.message)}
      showRulesLink={false}
      action={<Button size="small" loading={notifications.isFetching} onClick={() => void notifications.refetch()}>重新加载记录</Button>}
    />}
    <Table<Notification>
      ref={table}
      rowKey="id"
      size="small"
      loading={notifications.isPending}
      dataSource={notifications.data}
      locale={{ emptyText: notifications.error ? '暂无可显示的记录' : filtered ? '没有符合筛选条件的记录' : '暂无消息记录' }}
      pagination={false}
      scroll={{ x: 1200, y: 'min(360px, 50vh)' }}
      columns={[
        { title: '消息', width: 160, render: (_, row) => {
          if (!row.is_entry_card) return '提交回执'
          const part = row.part_number && row.part_count ? `（${row.part_number}/${row.part_count}）` : ''
          return `${row.dataset}填报${part}`
        } },
        { title: '收件人', width: 125, render: (_, row) => row.recipient_name || '—' },
        { title: '填报日期', width: 120, render: (_, row) => row.reading_date || '—' },
        { title: '发送卡片', width: 110, render: (_, row) => {
          const status = saveStatus[row.status] ? 'sent' : row.status
          const state = sendStatus[status]
          return <Tag color={state?.color}>{state?.label ?? status}</Tag>
        } },
        { title: '发送时间', width: 145, render: (_, row) => formatNotificationTime(row.sent_at) },
        { title: '填写保存', width: 130, render: (_, row) => {
          const state = row.is_entry_card ? saveStatus[row.status] : undefined
          return state ? <Tag color={state.color}>{state.label}</Tag> : '—'
        } },
        { title: '保存时间', width: 145, render: (_, row) => formatNotificationTime(row.saved_at) },
        { title: '尝试次数', width: 90, align: 'right', dataIndex: 'attempts' },
        { title: '下次重试', width: 145, render: (_, row) => row.status === 'sending' ? '—' : formatNotificationTime(row.next_attempt_at) },
        { title: '处理结果', dataIndex: 'error', render: (error?: string) => error ? <span className={styles.result}>{error}</span> : '—' },
        ...(canRetry || canRetryReceipt ? [{
          title: '操作', width: 128, render: (_: unknown, row: Notification) => row.receipt_status
            ? canRetryReceipt && <EnergyCardReceiptRetry row={row} page="settings" />
            : canRetry && <NotificationRetry row={row} />,
        }] : []),
      ]}
    />
    {(page > 1 || canGoNext) && <nav aria-label="消息记录分页" className={`${styles.buttons} ${styles.notificationPagination}`}>
      <Button size="small" disabled={page === 1} onClick={() => changePage(page - 1)}>上一页</Button>
      <Typography.Text aria-live="polite">第 {page} 页</Typography.Text>
      <Button size="small" disabled={!canGoNext} onClick={() => changePage(page + 1)}>下一页</Button>
    </nav>}
  </section>
}
