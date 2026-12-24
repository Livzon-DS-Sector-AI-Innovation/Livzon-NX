'use client'

import {useState, useCallback, useMemo} from 'react'
import SourceSchedule, { announceSyncChange } from '@/components/shared/SourceSchedule'
import { loadApps, saveApps, type SavedApp } from '@/lib/production-feishu-apps'
import { invalidLink, linkPlaceholder, parseProductionLink } from '@/lib/production-feishu-link'
import { Button, Modal, Form, Input, AutoComplete, Typography, App, Space, Tag } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import { LinkOutlined, SyncOutlined, PlayCircleOutlined } from '@ant-design/icons'
import {
  runProductionSourceAction,
  syncProductionSource,
  saveScheduleFeishuConnection,
  syncScheduleFeishuConnection,
  testScheduleFeishuConnection,
} from '@/actions/production'
import {
  useProductionPermissions,
  type ProductionPageKey,
} from './useProductionPermissions'

const { Text } = Typography
const API = (p: string) => `/api/v1/production${p}`

async function authFetch(url: string, options?: RequestInit, pageContextHeaders?: HeadersInit) {
  const res = await fetch(url, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options?.headers, ...pageContextHeaders },
  })
  return res.json()
}

interface Props {
  productName: string
  syncTarget: 'seed_culture' | 'production_plan' | 'sales_plan' | 'schedule_excel' | 'dr_ledger' | 'fl_batch'
  onSync?: () => void
  onConfigSaved?: () => void
  buttonText?: string
  /** When supplied, the sync/config controls follow the reviewed page grant. */
  pageKey?: ProductionPageKey
  /** 数据表 ID 选填（留空自动同步多维表格中第一个数据表） */
  tableIdOptional?: boolean
  /** tableIdOptional 时自定义数据表 ID 帮助文案（如按月分表自动发现） */
  tableIdHelp?: string
}

export default function SyncSettingsButton({ productName, syncTarget, onSync, onConfigSaved, buttonText, pageKey, tableIdOptional = false, tableIdHelp }: Props) {
  const { message, modal } = App.useApp()
  const permissions = useProductionPermissions(pageKey || 'production:overview')
  const isSchedule = syncTarget === 'schedule_excel'
  const canSync = !pageKey || (isSchedule && pageKey === 'production:plan:scheduling'
    ? permissions.canQuery
    : permissions.canSync)
  const [visible, setVisible] = useState(false)
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [savedApp, setSavedApp] = useState('')
  const [saving, setSaving] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<{
    ok: boolean
    steps: { name: string; status: string; message: string }[]
  } | null>(null)
  const [configId, setConfigId] = useState<string | null>(null)
  const [lastSync, setLastSync] = useState<string>('')
  const [apps, setApps] = useState<SavedApp[]>([])
  const parsedUrl = parseProductionLink(Form.useWatch('feishu_url', form) || '')
  const busy = loading || saving || syncing || testing
  // 同步配置接口被多页面共享：显式携带页面上下文，
  // 不依赖 Referer 推断（生产网关可能剥离该头）
  const pageContextHeaders = useMemo(
    () => (pageKey ? { 'X-Dazah-Page-Key': pageKey } : undefined),
    [pageKey],
  )

  const open = async () => {
    if (!canSync) return
    const saved = isSchedule ? [] : loadApps()
    setApps(saved)
    setVisible(true); setTestResult(null); setDirty(false); setSavedApp('')
    setConfigId(null); setLastSync(''); form.resetFields()
    setLoading(true)
    try {
      const res = await authFetch(API('/feishu-configs'), undefined, pageContextHeaders)
      if (res.code === 200) {
        const cfg = res.data.find((c: { product_name: string; sync_target: string; id: string; updated_at?: string }) => c.product_name === productName && c.sync_target === syncTarget)
        if (cfg) {
          setConfigId(cfg.id)
          if (cfg.app_secret_configured) setSavedApp(cfg.app_id)
          form.setFieldsValue({
            feishu_url: undefined,
            app_name: undefined,
            app_id: cfg.app_id,
            bitable_app_token: cfg.bitable_app_token,
            table_id: cfg.table_id,
          })
        }
      }
    } catch {} finally { setLoading(false) }
  }

  const handleAppSelect = (name: string) => {
    if (!name) {
      form.setFieldsValue({ app_id: undefined, app_secret: undefined })
      return
    }
    const app = apps.find(a => a.name === name)
    if (app) {
      form.setFieldsValue({ app_id: app.app_id, app_secret: app.app_secret })
    }
  }

  const describeFailure = (message: string) => {
    setTestResult({ ok: false, steps: [{ name: '飞书同步', status: 'error', message }] })
  }

  const handleSync = useCallback(async (id = configId) => {
    if (!canSync || !id) return
    setSyncing(true)
    setTestResult(null)
    try {
      const workshop = syncTarget === 'production_plan'
        ? productName === '霉酚酸' ? 'mc' : productName === 'L-苯丙氨酸' ? 'fa' : undefined
        : undefined
      const result = isSchedule
        ? await syncScheduleFeishuConnection(id)
        : await syncProductionSource(id, pageKey || 'production:overview', workshop)
      if (result.code !== 200) {
        describeFailure(result.message || '请检查已保存的表格配置和模板')
        return
      }
      const data = result.data
      if (data && typeof data === 'object' && 'results' in data && data.results && typeof data.results === 'object') {
        const failed = Object.entries(data.results).filter(([, item]) => item?.error).map(([key]) => key)
        if (failed.length) {
          describeFailure(`以下工段未同步成功，请核对对应工作表和访问权限。\n${failed.join('、')}`)
          return
        }
      }
      setLastSync(new Date().toISOString())
      message.success(isSchedule ? result.message || '排产同步完成' : '飞书同步完成')
      onSync?.()
    } catch { describeFailure('同步结果未确认，请先查看记录后再试') }
    finally {
      if (isSchedule && pageKey) announceSyncChange(pageKey)
      setSyncing(false)
    }
  }, [canSync, configId, isSchedule, message, onSync, pageKey, productName, syncTarget])

  const submit = async (action: 'test' | 'save' | 'sync') => {
    if (!canSync || busy) return
    const vals = await form.validateFields().catch(() => null)
    if (!vals) return
    const link = vals.feishu_url?.trim() || ''
    const parsed = link ? parseProductionLink(link) : null
    if (link && !parsed) { describeFailure(invalidLink); return }
    const input = {
      product_name: productName, app_id: vals.app_id.trim(),
      app_secret: vals.app_secret?.trim() || '', source_url: link,
      bitable_app_token: parsed?.token ?? vals.bitable_app_token?.trim() ?? '',
      table_id: parsed?.sheetId ?? vals.table_id?.trim() ?? '',
    }
    const config = {
      ...input, name: `${productName} - 飞书配置`,
      sync_target: syncTarget, is_active: true,
    }
    setTestResult(null)
    setTesting(action === 'test')
    setSaving(action === 'save')
    setSyncing(action === 'sync')
    try {
      const page = pageKey || 'production:overview'
      if (action === 'test') {
        const result = isSchedule
          ? await testScheduleFeishuConnection(input)
          : await runProductionSourceAction('test', config, page)
        if (result.code !== 200 || !result.data) describeFailure(result.message || '请核对应用和表格配置')
        else setTestResult({ ok: Boolean(result.data.ok), steps: result.data.steps || [] })
        return
      }
      const result = isSchedule
        ? await saveScheduleFeishuConnection(input)
        : await runProductionSourceAction('save', config, page)
      if (result.code !== 200 || !result.data?.id) {
        describeFailure(result.message || '未保存来源，请核对应用和链接')
        return
      }
      const id = result.data.id
      setConfigId(id)
      setSavedApp(input.app_id)
      setDirty(false)
      form.setFieldValue('app_secret', undefined)
      if (!isSchedule && vals.app_name && !apps.some(a => a.name === vals.app_name)) {
        const updated = [...apps, { id: Date.now().toString(), name: vals.app_name, app_id: input.app_id, app_secret: '' }]
        saveApps(updated)
        setApps(updated)
      }
      if (isSchedule && pageKey) announceSyncChange(pageKey)
      onConfigSaved?.()
      if (action === 'save') message.success('保存成功')
      else await handleSync(id)
    } catch {
      describeFailure(action === 'sync' ? '同步结果未确认，请核对记录后再试' : '请求失败，请检查网络和应用配置')
    } finally {
      setTesting(false)
      setSaving(false)
      setSyncing(false)
    }
  }

  const startSync = () => {
    if (dirty || !configId) { void submit('sync'); return }
    if (!isSchedule) { void handleSync(); return }
    modal.confirm({
      title: `同步${productName}排产？`,
      content: '将检查已绑定的飞书排产表。首次同步或内容变化时生成存档，内容相同则保留当前排产。',
      okText: '同步排产',
      onOk: () => handleSync(),
    })
  }

  return (
    <>
      <Space size={4}>
        {canSync && (
          <Button type={buttonText ? 'link' : 'default'} size="small" icon={!buttonText && <SyncOutlined />} onClick={open} title="同步设置">
            {buttonText ?? '飞书同步'}
          </Button>
        )}
      </Space>
      <Modal title={`${productName} · 飞书同步设置`} open={visible && canSync} onCancel={() => setVisible(false)} width={520}
        footer={[
          <Button key="cancel" disabled={busy} onClick={() => setVisible(false)}>取消</Button>,
          <Button key="test" icon={<PlayCircleOutlined />} disabled={busy} loading={testing} onClick={() => submit('test')}>测试连接</Button>,
          <Button key="save" disabled={busy} loading={saving} onClick={() => submit('save')}>保存</Button>,
          <Button key="sync" type="primary" icon={<SyncOutlined />} loading={syncing}
            disabled={busy || (!configId && !dirty)} onClick={startSync}>同步</Button>,
        ]}>
        <Form form={form} layout="vertical" disabled={busy} onValuesChange={() => { setDirty(true); setTestResult(null) }}>
          <Form.Item name="feishu_url" label="飞书链接" rules={[{
            validator: (_, value) => !value?.trim() || parseProductionLink(value) ? Promise.resolve() : Promise.reject(new Error(invalidLink)),
          }]}>
            <Input placeholder={linkPlaceholder} prefix={<LinkOutlined />} allowClear />
          </Form.Item>
          {parsedUrl && <div className="mb-4">
            <Tag color="blue">{parsedUrl.label}</Tag>
            <Text type="secondary">{parsedUrl.type === 'wiki' ? '同步时识别知识库中的表格并检查权限' : '同步时检查当前应用的读取权限'}</Text>
          </div>}

          {!isSchedule && <Form.Item name="app_name" label="飞书应用">
            <AutoComplete
              allowClear
              placeholder="输入名称或点开选历史"
              onChange={handleAppSelect}
              onClear={() => form.setFieldsValue({ app_id: undefined, app_secret: undefined })}
              options={apps.map(a => ({ value: a.name, label: `${a.name} (${a.app_id.slice(-6)})` }))}
            />
          </Form.Item>}
          <Form.Item name="app_id" label="App ID" rules={[{ required: true, message: '请输入 App ID' }]}>
            <Input placeholder={isSchedule ? '输入飞书应用 App ID' : '选应用自动填入，或手动输入'} />
          </Form.Item>
          <Form.Item name="app_secret" label="App Secret" dependencies={['app_id', 'feishu_url']} rules={[{
            validator: (_, value) => value?.trim() || (savedApp && savedApp === form.getFieldValue('app_id') && (isSchedule || parsedUrl))
              ? Promise.resolve() : Promise.reject(new Error('首次配置或更换应用时，请填写 App Secret')),
          }]}>
            <Input.Password placeholder={savedApp
              ? isSchedule ? '已配置，同一应用留空即可复用' : '同一应用直接粘贴链接即可复用密钥'
              : '输入飞书应用 App Secret'} />
          </Form.Item>
          <Form.Item hidden={!!parsedUrl} name="bitable_app_token" label={isSchedule ? '电子表格 Token' : '多维表格 Token'}
            rules={parsedUrl ? [] : [{ required: true, message: '请粘贴链接或填写 Token' }]}>
            <Input placeholder="从飞书 URL 获取，或粘贴链接自动填入" />
          </Form.Item>
          <Form.Item hidden={!!parsedUrl} name="table_id" label={isSchedule ? '工作表 ID' : '数据表 ID'}
            rules={tableIdOptional || parsedUrl ? [] : [{ required: true, message: '请粘贴链接或填写子表 ID' }]}
            help={tableIdOptional ? tableIdHelp : undefined}>
            <Input placeholder="粘贴链接自动识别，或手动输入" />
          </Form.Item>
        </Form>
        {/* 排产同步方式只作用于已保存的数据源，不提交上方表单的草稿。 */}
        {visible && pageKey && permissions.canSync && <SourceSchedule key={configId} page={pageKey}
          name={productName} disabled={busy || (!isSchedule && dirty)} changed={onConfigSaved} />}
        {lastSync && <Text type="secondary" style={{ fontSize: 12 }}>上次同步：{new Date(lastSync).toLocaleString()}</Text>}
        {testResult && (
          <Alert className="mt-2" type={testResult.ok ? 'success' : 'error'}
            showRulesLink={false}
            title={testResult.ok ? '连接测试通过' : (
              testResult.steps.filter(step => step.status !== 'ok').map(step => step.message).filter(Boolean).join('。')
              || '飞书连接失败，请核对应用和文档查看权限'
            )} />
        )}
      </Modal>
    </>
  )
}
