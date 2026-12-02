import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Form, Input, Modal, Radio, Segmented, Space, Table, Typography } from 'antd'
import { useRouter } from 'next/navigation'

import {
  fetchCertificateReminderDispatches,
  reviewCertificateReminderDispatch,
} from '@/actions/registration'
import {
  fetchRegulatoryNotificationDispatches,
  reviewRegulatoryNotificationDispatch,
} from '@/actions/regulatory-tracker'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { useAuthStore } from '@/stores/auth'
import type { components } from '@/types/generated/schema'

type RegulatoryBatch = components['schemas']['RegulatoryNotificationDispatchReviewItem']
type Batch = components['schemas']['CertificateReminderDispatchReviewItem'] | RegulatoryBatch
type Review = components['schemas']['CertificateReminderReviewSent']
  | components['schemas']['CertificateReminderReviewNotSent']

const reasons: Record<string, string> = {
  retry_window_expired: '发送恢复窗口已结束',
  recipient_setting_changed: '通知开关或接收人已变更',
  destination_changed: '飞书发送目标已变更',
}
const attemptTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short',
})

interface NotificationDispatchReviewProps {
  kind: 'certificate' | 'regulatory'
  onPendingCountChange?: (count: number) => void
}

export default function NotificationDispatchReview({ kind, onPendingCountChange }: NotificationDispatchReviewProps) {
  const { canQuery, canSync } = usePagePermissions('registration:registration-settings')
  const actorId = useAuthStore((state) => state.user?.id)
  const { message } = App.useApp()
  const router = useRouter()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [status, setStatus] = useState<'pending' | 'reviewed'>('pending')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<Batch | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm<Review>()
  const outcome = Form.useWatch('outcome', form)
  const regulatory = kind === 'regulatory'
  const subject = regulatory ? '法规通知' : '证书提醒'
  const unit = regulatory ? '条法规更新' : '份证书'
  const queryKey = ['registration', 'notification-dispatches', kind, actorId]
  const reviews = useQuery({
    queryKey: [...queryKey, status, page],
    queryFn: async () => regulatory
      ? unwrapServerActionResult(await fetchRegulatoryNotificationDispatches(page, status))
      : unwrapServerActionResult(await fetchCertificateReminderDispatches(page)),
    enabled: open && canQuery,
    retry: false,
  })

  if (!canQuery) return null
  const editable = canSync && status === 'pending'
  const regulatoryDetails = selected && 'card_content' in selected ? selected : null

  function cancelReview() {
    if (selected && editable) form.resetFields()
    setSelected(null)
  }

  async function confirmReview(values: Review) {
    if (!selected || saving || !editable) return
    setSaving(true)
    try {
      if (regulatory) {
        const result = unwrapServerActionResult(await reviewRegulatoryNotificationDispatch(selected.dispatch_id, values))
        onPendingCountChange?.(result.pending_count)
      } else {
        unwrapServerActionResult(await reviewCertificateReminderDispatch(selected.dispatch_id, values))
        if (values.outcome === 'not_sent') router.refresh()
      }
      message.success('核对结果已记录')
      cancelReview()
      if (reviews.data?.items.length === 1 && page > 1) setPage(page - 1)
      await queryClient.invalidateQueries({ queryKey })
    } catch (error) {
      message.error(getActionErrorMessage(error, `${subject}核对`))
    } finally {
      setSaving(false)
    }
  }

  const columns = [
    { title: '批次 ID', dataIndex: 'dispatch_id', ellipsis: true, width: 210 },
    { title: '通知人', dataIndex: 'recipient_name', render: (name: string | null) => name || '—' },
    { title: '尝试时间', dataIndex: 'attempted_at', render: (timestamp: string) => attemptTime.format(new Date(timestamp)) },
    { title: regulatory ? '法规数' : '证书数', dataIndex: 'record_count', width: 75 },
    ...(regulatory && status === 'reviewed' ? [{
      title: '核对结果', key: 'outcome', width: 100,
      render: (_value: unknown, batch: Batch) => 'message_id' in batch && batch.message_id ? '已发送' : '未发送',
    }] : []),
    ...(editable || regulatory ? [{
      title: '操作', key: 'review', width: 80,
      render: (_value: unknown, batch: Batch) => (
        <Button type="link" onClick={() => setSelected(batch)}>{editable ? '核对' : '查看'}</Button>
      ),
    }] : []),
  ]

  return (
    <>
      <Button size="small" onClick={() => { setPage(1); setStatus('pending'); setOpen(true) }}>
        {regulatory ? '法规发送核对' : '发送核对'}
      </Button>
      <Modal
        title={selected
          ? (editable ? `记录${subject}核对结果` : `${subject}批次详情`)
          : `${subject}${status === 'pending' ? '待核对批次' : '核对记录'}`}
        open={open}
        width={780}
        footer={null}
        onCancel={() => { if (!saving) { cancelReview(); setOpen(false) } }}
      >
        {selected ? (
          <>
            <Typography.Paragraph>
              <Typography.Text copyable>{selected.dispatch_id}</Typography.Text>
              <br />
              {selected.recipient_name || '—'} · {selected.record_count} {unit} · {attemptTime.format(new Date(selected.attempted_at))}
            </Typography.Paragraph>
            {regulatoryDetails && (
              <>
                <Typography.Paragraph>核对原因：{reasons[regulatoryDetails.review_reason] || '未取得发送回执'}</Typography.Paragraph>
                {regulatoryDetails.reviewed_at && (
                  <Typography.Paragraph>
                    {regulatoryDetails.reviewer_name || '—'} · {attemptTime.format(new Date(regulatoryDetails.reviewed_at))}
                    <br />
                    {regulatoryDetails.message_id ? `已发送 · ${regulatoryDetails.message_id}` : '未发送'}
                    <br />
                    核对依据：{regulatoryDetails.review_note}
                  </Typography.Paragraph>
                )}
                <Typography.Text strong>{regulatoryDetails.card_title}</Typography.Text>
                <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 160, overflow: 'auto' }}>
                  {regulatoryDetails.card_content}
                </Typography.Paragraph>
              </>
            )}
            {editable ? (
              <Form form={form} layout="vertical" onFinish={confirmReview}>
                <Form.Item name="outcome" label="核对结果" rules={[{ required: true, message: '请选择核对结果' }]}>
                  <Radio.Group options={[
                    { label: '已发送', value: 'sent' },
                    { label: '未发送', value: 'not_sent' },
                  ]} />
                </Form.Item>
                {outcome === 'sent' && (
                  <Form.Item name="message_id" label="飞书消息 ID" preserve={false} rules={[
                    { required: true, pattern: /^om_\S+$/, max: 128, message: '请输入有效的飞书消息 ID' },
                  ]}>
                    <Input maxLength={128} />
                  </Form.Item>
                )}
                <Form.Item name="note" label="核对依据" rules={[{ required: true, whitespace: true, message: '请输入核对依据' }]}>
                  <Input.TextArea rows={3} maxLength={500} />
                </Form.Item>
                <Space wrap>
                  <Button onClick={cancelReview} disabled={saving}>返回列表</Button>
                  <Button type="primary" htmlType="submit" loading={saving} disabled={!outcome}>
                    {outcome === 'not_sent' ? '确认未发送，允许后续调度' : '确认已发送'}
                  </Button>
                </Space>
              </Form>
            ) : <Button onClick={cancelReview}>返回列表</Button>}
          </>
        ) : (
          <Space orientation="vertical" style={{ width: '100%' }}>
            {regulatory && (
              <Segmented<'pending' | 'reviewed'>
                value={status}
                options={[{ label: '待核对', value: 'pending' }, { label: '核对记录', value: 'reviewed' }]}
                onChange={(value) => { setStatus(value); setPage(1) }}
              />
            )}
            {reviews.isError ? (
              <Space>
                <Typography.Text>{getActionErrorMessage(reviews.error, `加载${subject}批次`)}</Typography.Text>
                <Button onClick={() => void reviews.refetch()}>重试</Button>
              </Space>
            ) : (
              <Table
                size="small"
                rowKey="dispatch_id"
                columns={columns}
                dataSource={reviews.data?.items ?? []}
                loading={open && reviews.isFetching}
                locale={{ emptyText: status === 'pending' ? '暂无待核对批次' : '暂无核对记录' }}
                scroll={{ x: 640 }}
                pagination={{ current: page, pageSize: 20, total: reviews.data?.total ?? 0, onChange: setPage }}
              />
            )}
          </Space>
        )}
      </Modal>
    </>
  )
}
