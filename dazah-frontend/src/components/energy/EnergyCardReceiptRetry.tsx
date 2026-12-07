import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Space, Typography } from 'antd'
import { retryEnergyEntryCardReceipt } from '@/actions/energy-ledger'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, reportQuery, type Notification } from '@/lib/api/energy-ledger'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import { useAuthStore } from '@/stores/auth'

export const energyNotificationKey = ['energy-ledger', 'notifications']
const receiptKey = ['energy-ledger', 'entry-card-receipts']

export function EnergyCardReceiptRetry({ row, page }: { row: Notification; page: 'reports' | 'settings' }) {
  const { message } = App.useApp()
  const client = useQueryClient()
  const retry = useMutation({
    mutationFn: async () => unwrapServerActionResult(await retryEnergyEntryCardReceipt(row.id, page)),
    onSuccess: async result => {
      await Promise.all([energyNotificationKey, receiptKey].map(async queryKey => {
        await client.cancelQueries({ queryKey })
        client.setQueriesData<Notification[]>({ queryKey }, rows => rows?.map(item => item.id === result.id
          ? { ...item, receipt_status: result.receipt_status } : item))
        await client.invalidateQueries({ queryKey })
      }))
      message.success('原卡片已加入更新队列')
    },
  })

  if (row.receipt_status === 'pending') return <Typography.Text type="secondary" role="status">卡片待更新</Typography.Text>
  if (row.receipt_status !== 'failed') return null
  return <Space orientation="vertical" size={4}>
    <Button size="small" loading={retry.isPending} onClick={() => retry.mutate()}>重试更新卡片</Button>
    {retry.error && <Typography.Text type="danger" aria-live="polite">{getActionErrorMessage(retry.error, '重试更新卡片')}</Typography.Text>}
  </Space>
}

export function OwnEnergyCardReceipts({ date, dataset }: { date: string; dataset: string }) {
  const userId = useAuthStore(state => state.user?.id)
  const query = reportQuery({ reading_date: date, dataset })
  const receipts = useQuery({
    queryKey: [...receiptKey, userId, query],
    queryFn: () => ledgerRequest<Notification[]>(`/entry-card-receipts?${query}`),
    enabled: Boolean(userId && date && dataset),
    refetchInterval: ({ state }) => state.data?.some(row => row.receipt_status === 'pending') ? 2_000 : 30_000,
  })

  if (receipts.isError) return <PlatformNotice
    type="error"
    title="无法加载飞书卡片更新状态"
    showRulesLink={false}
    action={<Button size="small" onClick={() => void receipts.refetch()}>重试加载</Button>}
  />
  if (!receipts.data?.length) return null
  return <Space orientation="vertical" size={8} aria-label="飞书填报卡片更新">
    {receipts.data.map(row => <Space key={row.id} wrap>
      <Typography.Text>飞书填报卡片{row.part_number && row.part_count ? `（${row.part_number}/${row.part_count}）` : ''}</Typography.Text>
      <EnergyCardReceiptRetry row={row} page="reports" />
    </Space>)}
  </Space>
}
