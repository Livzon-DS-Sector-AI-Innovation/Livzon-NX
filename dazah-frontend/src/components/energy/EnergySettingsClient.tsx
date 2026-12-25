'use client'

import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button, Empty, Form, Input, Skeleton, Switch, Tabs, Typography } from 'antd'
import { saveLedgerBot } from '@/actions/energy-ledger'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { ledgerRequest, resolveLedgerAction, type Bot, type BotWrite, type Options } from '@/lib/api/energy-ledger'
import { getUserErrorMessage } from '@/lib/user-error'
import { useAuthStore } from '@/stores/auth'
import { EnergyNotificationRuns } from './EnergyNotificationRuns'
import { EnergyEntryCardSettings } from './EnergyEntryCardSettings'
import styles from './EnergySettingsClient.module.css'

const botKey = ['energy-ledger', 'bot']
const subscribeToHydration = () => () => {}

type BotFormValues = BotWrite['definition'] & { app_secret?: string }

function BotConfigForm({ saved, canConfigure, onDirtyChange }: {
  saved: Bot
  canConfigure: boolean
  onDirtyChange: (dirty: boolean) => void
}) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  const [form] = Form.useForm<BotFormValues>()
  const [draftBase, setDraftBase] = useState<Bot>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const baseline = draftBase ?? saved
  const dirty = Boolean(draftBase)

  useEffect(() => {
    if (!dirty) form.setFieldsValue({ ...saved.definition, app_secret: '' })
  }, [dirty, form, saved])

  function applySaved(result: Bot) {
    // Reset the password input's visibility and clear any entered secret.
    form.resetFields()
    form.setFieldsValue({ ...result.definition, app_secret: '' })
    setDraftBase(undefined)
    onDirtyChange(false)
    setError('')
  }

  async function save({ app_secret, app_id, base_url, enabled }: BotFormValues) {
    if (!canConfigure || !dirty || saving) return
    setSaving(true)
    setError('')
    try {
      const result = await resolveLedgerAction(saveLedgerBot({
        definition: { app_id: app_id?.trim() ?? '', base_url: base_url?.trim() ?? '', enabled: Boolean(enabled) },
        app_secret: app_secret || undefined,
        version: baseline.version,
      }))
      await client.cancelQueries({ queryKey: botKey })
      client.setQueryData(botKey, result)
      applySaved(result)
      message.success('机器人配置已保存')
    } catch (cause) {
      setError(getUserErrorMessage(cause instanceof Error ? cause.message : undefined, '机器人配置未保存，请核对后重试'))
    } finally {
      setSaving(false)
    }
  }

  return <Form
    form={form}
    layout="vertical"
    initialValues={baseline.definition}
    disabled={!canConfigure || saving}
    onValuesChange={(_, values) => {
      const changed = Boolean(values.app_secret) ||
        (values.app_id?.trim() ?? '') !== (baseline.definition.app_id ?? '') ||
        (values.base_url?.trim() ?? '') !== (baseline.definition.base_url ?? '') ||
        Boolean(values.enabled) !== Boolean(baseline.definition.enabled)
      setDraftBase(changed ? baseline : undefined)
      onDirtyChange(changed)
      setError('')
    }}
    onFinish={values => {
      if (!canConfigure || !dirty || saving) return
      modal.confirm({
        title: '保存能源机器人配置？',
        content: '新配置将用于能源填报卡片和提交回执。',
        okText: '确认保存',
        cancelText: '取消',
        onOk: () => save(values),
      })
    }}
  >
    <div className={styles.botFields}>
      <Form.Item name="app_id" label="能源应用 App ID" dependencies={['enabled']} rules={[
        ({ getFieldValue }) => ({ required: Boolean(getFieldValue('enabled')), whitespace: true, message: '请输入能源应用 App ID' }),
      ]}>
        <Input autoComplete="off" maxLength={128} />
      </Form.Item>
      {canConfigure && <Form.Item name="app_secret" label="应用密钥" dependencies={['app_id', 'enabled']} rules={[
        ({ getFieldValue }) => ({
          required: Boolean(
            (getFieldValue('enabled') && !baseline.secret_configured) ||
            (baseline.definition.app_id && baseline.definition.app_id !== getFieldValue('app_id')?.trim()),
          ),
          message: '请输入当前应用的密钥',
        }),
      ]}>
        <Input.Password autoComplete="new-password" maxLength={1024} placeholder={baseline.secret_configured ? '已配置，留空保留' : undefined} />
      </Form.Item>}
      <Form.Item name="base_url" label="平台 HTTPS 访问地址（选填）" rules={[
        {
          validator: (_, value?: string) => {
            const address = value?.trim()
            if (!address) return Promise.resolve()
            const url = URL.canParse(address) ? new URL(address) : undefined
            return url?.protocol === 'https:' && url.hostname && !url.username && !url.password && !/[?#]/.test(address) && /^https:\/\//i.test(address)
              ? Promise.resolve()
              : Promise.reject(new Error('请输入不含账号、查询参数或片段的 HTTPS 地址'))
          },
        },
      ]}>
        <Input placeholder="https://平台域名" maxLength={500} />
      </Form.Item>
      <Form.Item name="enabled" label="启用机器人" valuePropName="checked">
        <Switch checkedChildren="启用" unCheckedChildren="停用" />
      </Form.Item>
      {canConfigure && <div className={`${styles.buttons} ${styles.botActions}`}>
        <Button htmlType="submit" type="primary" disabled={!dirty} loading={saving}>保存机器人配置</Button>
      </div>}
    </div>
    {error && <Typography.Text type="danger" aria-live="polite">{error}</Typography.Text>}
  </Form>
}

function FeishuSettings({ canConfigure, manager }: { canConfigure: boolean; manager: boolean }) {
  const [tab, setTab] = useState('plans')
  const { modal } = App.useApp()
  const bot = useQuery({ queryKey: botKey, queryFn: () => ledgerRequest<Bot>('/bot-config') })
  const [botDirty, setBotDirty] = useState(false)
  const [scheduleDirty, setScheduleDirty] = useState(false)
  const [draftRevision, setDraftRevision] = useState(0)
  const navigation = useRef<'idle' | 'confirming' | 'leaving'>('idle')
  const dirty = botDirty || scheduleDirty

  useEffect(() => {
    if (!dirty) return
    function beforeUnload(event: BeforeUnloadEvent) {
      if (navigation.current !== 'leaving') event.preventDefault()
    }
    function confirmNavigation(event: MouseEvent) {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (!(anchor instanceof HTMLAnchorElement) || anchor.href === window.location.href ||
          (anchor.target && anchor.target !== '_self') || anchor.hasAttribute('download')) return
      if (navigation.current === 'leaving') return
      event.preventDefault()
      event.stopImmediatePropagation()
      if (navigation.current === 'confirming') return
      navigation.current = 'confirming'
      modal.confirm({
        title: scheduleDirty ? '离开飞书填报计划' : '离开飞书机器人配置',
        content: '本次修改尚未保存，离开后将丢弃这些修改。',
        okText: '放弃并离开',
        cancelText: '继续编辑',
        onOk: () => {
          navigation.current = 'leaving'
          setBotDirty(false)
          setScheduleDirty(false)
          setDraftRevision(value => value + 1)
          anchor.click()
        },
        afterClose: () => { navigation.current = 'idle' },
      })
    }
    window.addEventListener('beforeunload', beforeUnload)
    document.addEventListener('click', confirmNavigation, true)
    return () => {
      window.removeEventListener('beforeunload', beforeUnload)
      document.removeEventListener('click', confirmNavigation, true)
    }
  }, [dirty, modal, scheduleDirty])

  const configuration = (
    <section className={styles.section} aria-labelledby="energy-bot-heading">
      <Typography.Title id="energy-bot-heading" level={4}>飞书机器人</Typography.Title>
      {bot.data ? <BotConfigForm
        key={draftRevision}
        saved={bot.data}
        canConfigure={canConfigure}
        onDirtyChange={setBotDirty}
      /> : bot.isPending ? <Skeleton active paragraph={{ rows: 2 }} /> : <PlatformNotice
        type="error"
        title={getUserErrorMessage(bot.error?.message)}
        showRulesLink={false}
        action={<Button size="small" loading={bot.isFetching} onClick={() => void bot.refetch()}>重新加载配置</Button>}
      />}
    </section>
  )
  function tabLabel(label: string, modified: boolean) {
    return <span className={styles.tabLabel}>{label}{modified && <Typography.Text type="warning">未保存</Typography.Text>}</span>
  }

  return <Tabs activeKey={tab} onChange={setTab} destroyOnHidden={false} items={[
    { key: 'plans', label: tabLabel('飞书填报计划', scheduleDirty), children: <EnergyEntryCardSettings key={draftRevision} botEnabled={Boolean(bot.data?.definition.enabled)} canConfigure={canConfigure} onDirtyChange={setScheduleDirty} /> },
    { key: 'notifications', label: '消息记录', children: <EnergyNotificationRuns active={tab === 'notifications'} canRetry={canConfigure} canRetryReceipt={manager} /> },
    { key: 'configuration', label: tabLabel('飞书配置', botDirty), children: configuration },
  ]} />
}

export function EnergySettingsClient({ options, optionsError, reloadOptions }: {
  options?: Options
  optionsError?: Error | null
  reloadOptions?: () => void
}) {
  const canQuery = useAuthStore(state => state.hasPagePermission('energy:settings', 'query'))
  const canConfigure = useAuthStore(state => state.hasPagePermission('energy:settings', 'operate', 'sync_config'))
  const hydrated = useSyncExternalStore(subscribeToHydration, () => true, () => false)
  if (!hydrated) return <Skeleton active />
  if (!canQuery) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="需要能源配置管理查看权限" />
  if (!options && optionsError) return <PlatformNotice
    type="error"
    title={getUserErrorMessage(optionsError.message)}
    showRulesLink={false}
    action={<Button size="small" onClick={reloadOptions}>重新加载配置权限</Button>}
  />
  if (!options) return <Skeleton active />
  return <FeishuSettings canConfigure={canConfigure} manager={options.is_manager} />
}
