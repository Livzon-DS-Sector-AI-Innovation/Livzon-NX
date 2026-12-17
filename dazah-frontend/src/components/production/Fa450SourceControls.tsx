'use client'

import { useState } from 'react'
import SourceSchedule from '@/components/shared/SourceSchedule'
import { App, AutoComplete, Button, Form, Input, Modal, Select, Space, Tabs, Typography } from 'antd'
import type { setMvWorkbookSchedule } from '@/actions/production'
import { MvSyncLog, MvVersionDiff } from './MvSyncHistory'
import { SyncOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { getFa450WorkbookSnapshot, setFa450WorkbookSchedule, syncFa450Workbook, testFa450Connection } from '@/actions/fermentation'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { loadApps, type SavedApp } from '@/lib/production-feishu-apps'
import { feishuLabels, parseProductionLink, invalidLink, linkPlaceholder } from '@/lib/production-feishu-link'
import type { Fa450Snapshot } from '@/lib/fa450-source'

type ConfigFields = { url: string; app_id: string; app_secret?: string }

const defaultOperations = { read: getFa450WorkbookSnapshot, sync: syncFa450Workbook, schedule: setFa450WorkbookSchedule }
type WorkbookOperations = Pick<typeof defaultOperations, 'read' | 'sync'> & { schedule?: typeof setMvWorkbookSchedule }

export default function Fa450SourceControls({ snapshot, canSync, onChange, buttonText, label = '450', managed = false, operations = defaultOperations }: {
  snapshot: Fa450Snapshot | null
  canSync: boolean
  onChange: (value: Fa450Snapshot) => void
  buttonText?: string
  label?: string
  managed?: boolean
  operations?: WorkbookOperations
}) {
  const { message } = App.useApp()
  const [form] = Form.useForm<ConfigFields>()
  const parsed = parseProductionLink(Form.useWatch('url', form) || '')
  const [open, setOpen] = useState(false)
  const isFa = operations === defaultOperations
  const linkHelp = parsed?.type === 'wiki'
    ? (isFa ? '，测试连接或同步时自动识别其中的表格' : '，同步时自动识别其中的表格')
    : parsed?.type === 'base' ? '，按模板匹配同名数据表和字段' : ''
  const [apps, setApps] = useState<SavedApp[]>([])
  const [checked, setChecked] = useState('')
  const appId = Form.useWatch('app_id', form)
  const appName = apps.find(app => app.app_id === appId)?.name
  const [busy, setBusy] = useState<'test' | 'sync' | 'version' | 'schedule' | 'refresh'>()
  const [tab, setTab] = useState('source')
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState('')
  const historical = snapshot?.version && snapshot.version !== snapshot.versions?.[0]?.version
  const version = snapshot?.version

  function closeDialog() {
    form.setFieldValue('app_secret', undefined)
    setApps([])
    setOpen(false)
  }

  async function checkConnection() {
    const values = await form.validateFields().catch(() => null)
    if (!values) return
    setBusy('test')
    setChecked('')
    setError('')
    try {
      const { code, data, message: detail } = await testFa450Connection({ ...values, url: values.url.trim(), app_id: values.app_id.trim() })
      if (code === 200 && data) {
        setChecked(`连接成功，已识别为${feishuLabels[data.kind]}，已匹配 ${data.matched} 张表`)
      } else {
        setError(detail || '无法连接，请检查链接和应用权限')
      }
    } catch {
      setError('测试连接失败，请重试')
    } finally {
      setBusy(undefined)
    }
  }

  async function run(kind: Exclude<typeof busy, undefined | 'test'>, action: () => Promise<{ code: number; data?: Fa450Snapshot; message?: string }>) {
    setBusy(kind)
    setChecked('')
    setError('')
    try {
      const result = await action()
      if (result.code !== 200 || !result.data) {
        setError(result.message ?? `${label} 飞书数据操作未完成`)
        return
      }
      onChange(result.data)
      if ((!dirty || !open) && kind === 'refresh') {
        form.setFieldsValue({ url: result.data.url, app_id: result.data.app_id, app_secret: undefined })
      }
      if (kind === 'schedule') message.success(result.data.auto_sync ? '已开启定时同步' : '已关闭定时同步')
      if (kind === 'sync') {
        setDirty(false)
        form.setFieldsValue({ url: result.data.url, app_id: result.data.app_id, app_secret: undefined })
        message.success(result.data.sync_runs?.[0]?.outcome === 'unchanged' ? '同步完成，原表数据无变化' : `已读取 ${result.data.rows?.length ?? 0} 条源表记录`)
      }
    } catch {
      setError(`${label} 飞书数据操作失败，请重试`)
    } finally {
      setBusy(undefined)
    }
  }

  const connection = <>
    {managed && open && version && <SourceSchedule
      key={version} code={isFa ? 'FA' : label}
      page={isFa ? 'production:batches:workshop-103:ws103-phenylalanine' : 'production:overview'}
      disabled={!canSync || !!busy || !!historical || dirty}
      changed={() => void run('refresh', () => operations.read())} />}
    {canSync && (
          <Form form={form} layout="vertical" disabled={Boolean(busy)} onValuesChange={changed => {
            setDirty(true)
            setError('')
            setChecked('')
            if (isFa && 'app_id' in changed) form.setFieldValue('app_secret', undefined)
          }} onFinish={values => void run('sync', () => operations.sync({ ...values, url: values.url.trim(), app_id: values.app_id.trim() }))}>
            <Form.Item name="url" label="飞书原表链接" rules={[{ validator: (_, value) => parseProductionLink(value || '') ? Promise.resolve() : Promise.reject(new Error(invalidLink)) }]}
              extra={parsed ? `已识别为${parsed.label}${linkHelp}` : undefined}>
              <Input allowClear placeholder={linkPlaceholder} />
            </Form.Item>
            <Form.Item name="app_id" label={isFa ? `飞书应用 · App ID${appName ? '（' + appName + '）' : ''}` : '飞书 App ID'} rules={[{ pattern: /^cli_[a-zA-Z0-9]+$/, required: true, message: '请填写有效的飞书 App ID' }]}>
              {isFa ? <AutoComplete
                allowClear
                placeholder="选择已用应用或输入 App ID"
                options={apps.map(app => ({ value: app.app_id, label: `${app.name}（${app.app_id.slice(-6)}）` }))}
                onSelect={id => {
                  const app = apps.find(item => item.app_id === id)
                  if (id !== snapshot?.app_id && app?.app_secret) form.setFieldValue('app_secret', app.app_secret)
                }}
              /> : <Input autoComplete="off" />}
            </Form.Item>
            <Form.Item name="app_secret" label="App Secret" dependencies={['app_id']} rules={[{
              validator: (_, value) => value?.trim() || (snapshot?.app_id && snapshot.app_id === form.getFieldValue('app_id'))
                ? Promise.resolve() : Promise.reject(new Error('首次配置或更换应用时，请填写 App Secret')),
            }]}>
              <Input.Password autoComplete="new-password" placeholder="首次配置或更换应用时填写" />
            </Form.Item>
            <Space wrap>
              {isFa && <Button onClick={() => void checkConnection()} loading={busy === 'test'}>测试连接</Button>}
              <Button htmlType="submit" type="primary" loading={busy === 'sync'}>同步</Button>
              {checked && <Typography.Text type="success" role="status">{checked}</Typography.Text>}
            </Space>
          </Form>
        )}
  </>

  return <>
    <Button size="small" type={buttonText ? 'link' : 'default'} icon={!buttonText && <SyncOutlined />} onClick={() => {
      setError('')
      setDirty(false)
      setChecked('')
      if (isFa && canSync) setApps(loadApps())
      setTab('source')
      if (managed && !historical && (buttonText || snapshot?.version)) void run('refresh', () => operations.read())
      form.setFieldsValue({ url: snapshot?.url, app_id: snapshot?.app_id, app_secret: undefined })
      setOpen(true)
    }}>{buttonText ?? (isFa ? '飞书同步' : `${label} 数据来源`)}</Button>
    <Modal
      title={isFa ? 'L-苯丙氨酸 · 飞书同步设置' : `${label} 发酵数据来源`}
      open={open}
      onCancel={closeDialog}
      closable={!busy} mask={{ closable: !busy }} keyboard={!busy}
      footer={<Button disabled={!!busy} onClick={closeDialog}>关闭</Button>}
      width={managed ? 800 : 620}
    >
      <Space orientation="vertical" size={14} style={{ width: '100%' }}>
        {error && <PlatformNotice type="error" title={error} showRulesLink={false} />}
        <Typography.Text>
          {!snapshot?.url ? '待配置飞书原表' : !snapshot.version ? '已配置，等待第一次同步' : (
            `${historical ? '正在查看历史版本' : '最近同步'} · ${dayjs(snapshot.synced_at ?? undefined).format('YYYY-MM-DD HH:mm')} · ${snapshot.rows?.length ?? 0} 条源表记录`
          )}
        </Typography.Text>
        {!!snapshot?.versions?.length && (
          <Select
            aria-label="同步版本"
            value={snapshot.version ?? undefined}
            loading={busy === 'version'}
            disabled={Boolean(busy)}
            style={{ width: 240 }}
            options={snapshot.versions?.map((item, index) => ({
              value: item.version,
              label: `${index === 0 ? '最新 · ' : ''}${dayjs(item.synced_at).format('YYYY-MM-DD HH:mm:ss')}`,
            }))}
            onChange={id => void run('version', () => operations.read(id === snapshot.versions?.[0].version ? undefined : id))}
          />
        )}
        {managed ? <Tabs activeKey={tab} onChange={key => {
          setTab(key)
          if (key === 'log' && !busy) void run('refresh', () => operations.read(historical ? snapshot?.version ?? undefined : undefined))
        }} items={[
          { key: 'source', label: '同步设置', children: connection },
          { key: 'log', label: '同步日志', disabled: !!busy, children: <MvSyncLog snapshot={snapshot} loading={busy === 'refresh'}
            refresh={() => void run('refresh', () => operations.read(historical ? snapshot?.version ?? undefined : undefined))} /> },
          { key: 'diff', label: '版本对比', disabled: !!busy || !snapshot?.version,
            children: tab === 'diff' && snapshot && <MvVersionDiff key={snapshot.version} snapshot={snapshot} read={operations.read} /> },
        ]} /> : connection}
      </Space>
    </Modal>
  </>
}
