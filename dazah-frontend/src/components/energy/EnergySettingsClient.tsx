'use client'

import { getUserErrorMessage } from '@/lib/user-error'
import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Form, Input, Skeleton, Switch, Table, Tabs } from 'antd'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { retryLedgerNotification, saveLedgerBot } from '@/actions/energy-ledger'
import { resolveLedgerAction, ledgerRequest, type Bot, type BotWrite, type Meter, type Notification, type Options } from '@/lib/api/energy-ledger'
import { EnergyImportClient } from './EnergyImportClient'
import { EnergyReviewClient } from './EnergyReviewClient'
import { EnergyEntryCardSettings } from './EnergyEntryCardSettings'

const notificationStatus: Record<string, string> = {
  pending: '待发送',
  sending: '发送中',
  retry: '待重试',
  failed: '发送失败',
  sent: '已发送',
  received: '已收件，待写入',
  completed: '填报已保存',
  submission_failed: '填报写入失败',
  skipped: '已跳过',
}

export function EnergySettingsClient({ options }: { options?: Options }) {
  const { message } = App.useApp()
  const client = useQueryClient()
  const [botForm] = Form.useForm<BotWrite['definition'] & { app_secret?: string }>()
  const [activeTab, setActiveTab] = useState('bot')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const enabled = Boolean(options?.is_manager)
  // Import mappings still read existing definitions; there are no editing tabs.
  const meters = useQuery({ queryKey: ['energy-ledger', 'meters'], queryFn: () => ledgerRequest<Meter[]>('/input-fields'), enabled: enabled && activeTab === 'imports' })
  const bot = useQuery({ queryKey: ['energy-ledger', 'bot'], queryFn: () => ledgerRequest<Bot>('/bot-config'), enabled: enabled && activeTab === 'bot' })
  const notifications = useQuery({ queryKey: ['energy-ledger', 'notifications'], queryFn: () => ledgerRequest<Notification[]>('/notification-runs'), enabled: enabled && activeTab === 'bot', refetchInterval: 30_000 })
  const queryError = activeTab === 'bot' ? bot.error || notifications.error : meters.error
  useEffect(() => { if (bot.data && !botForm.isFieldsTouched()) botForm.setFieldsValue(bot.data.definition) }, [bot.data, botForm])

  async function run(action: () => Promise<unknown>, text: string) {
    setBusy(true); setError('')
    try { await action(); await client.invalidateQueries({ queryKey: ['energy-ledger'] }); message.success(text) }
    catch (cause) { setError(getUserErrorMessage(cause instanceof Error ? cause.message : '操作未完成，请核对后重试', '操作未完成，请核对后重试')) }
    finally { setBusy(false) }
  }

  if (!options) return <Skeleton active />
  if (!options.is_manager) return <PlatformNotice type="warning" title="需要能源配置管理操作权限" />
  return <>
    {(error || queryError) && <PlatformNotice type="error" title={getUserErrorMessage(error || queryError?.message)} description="输入已保留，请核对错误后重试。" action={queryError ? <Button onClick={() => { if (activeTab === 'bot') { void bot.refetch(); void notifications.refetch() } else { void meters.refetch() } }}>重试</Button> : undefined} />}
    <Tabs activeKey={activeTab} onChange={key => { setActiveTab(key); setError('') }} items={[
      { key: 'bot', label: '飞书机器人', children: <>
        <PlatformNotice title="通过飞书机器人发送填报卡片和提交回执" description="启用能源自建应用的机器人与应用发消息权限，开通获取用户 user ID 权限，在飞书开放平台使用长连接接收卡片回传交互。收件人需具有原始数据填写权限，且在应用可用范围内。" />
        <Form form={botForm} layout="vertical" onFinish={({ app_secret, ...definition }) => void run(() => resolveLedgerAction(saveLedgerBot({ definition, app_secret: app_secret || undefined, version: bot.data?.version || 0 })), '机器人配置已保存')}>
          <Button onClick={() => botForm.setFieldsValue(bot.data?.definition || { enabled: false })}>载入已保存配置</Button>
          <Form.Item name="app_id" label="能源应用 App ID"><Input autoComplete="off" /></Form.Item><Form.Item name="app_secret" label={bot.data?.secret_configured ? '应用密钥（已配置，留空保留）' : '应用密钥'}><Input.Password autoComplete="new-password" /></Form.Item><Form.Item name="base_url" label="平台 HTTPS 访问地址"><Input placeholder="https://平台域名" /></Form.Item><Form.Item name="enabled" label="启用机器人" valuePropName="checked"><Switch /></Form.Item><Button htmlType="submit" type="primary" loading={busy}>保存机器人配置</Button>
        </Form>
        <EnergyEntryCardSettings botEnabled={Boolean(bot.data?.definition.enabled)} />
        <Table<Notification>
          rowKey="id"
          loading={notifications.isPending}
          dataSource={notifications.data}
          scroll={{ x: 720 }}
          columns={[
            { title: '消息', render: (_, row) => row.is_entry_card ? `${row.dataset}填报` : '提交回执' },
            { title: '收件人', dataIndex: 'recipient_name' },
            { title: '填报日期', dataIndex: 'reading_date' },
            { title: '状态', dataIndex: 'status', render: (status: string) => notificationStatus[status] ?? status },
            { title: '尝试次数', dataIndex: 'attempts' },
            { title: '处理结果', dataIndex: 'error' },
            { title: '操作', render: (_, row) => <Button disabled={!['failed', 'retry'].includes(row.status)} onClick={() => void run(() => resolveLedgerAction(retryLedgerNotification(row.id)), '消息已加入重试队列')}>重试</Button> },
          ]}
        />
      </> },
      { key: 'imports', label: 'Excel 导入', children: meters.isPending ? <Skeleton active /> : queryError ? null : <EnergyImportClient meters={meters.data ?? []} onChanged={() => client.invalidateQueries({ queryKey: ['energy-ledger'] })} /> },
      { key: 'reviews', label: '待确认复核', children: <EnergyReviewClient /> },
    ]} />
  </>
}
