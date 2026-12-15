import { useEffect, useState } from 'react'
import { App, AutoComplete, Button, Form, Input, Modal, Spin } from 'antd'
import { DownOutlined, SettingOutlined } from '@ant-design/icons'
import { getIpcPhotoFeishuConfig, saveIpcPhotoFeishuConfig } from '@/actions/ipc-photos'
import PlatformNotice from '@/components/shared/PlatformNotice'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'

type Config = components['schemas']['IpcPhotoFeishuConfigView']
type ConfigUpdate = components['schemas']['IpcPhotoFeishuConfigUpdate']

import SourceSchedule from '@/components/shared/SourceSchedule'

function SettingsModal({ onClose }: { onClose: () => void }) {
  const { message } = App.useApp()
  const [form] = Form.useForm<ConfigUpdate>()
  const appId = Form.useWatch('app_id', form)
  const [initial, setInitial] = useState<Config>()
  const [loadError, setLoadError] = useState('')
  const [saveError, setSaveError] = useState('')
  const [saving, setSaving] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    void (async () => {
      try {
        const value = unwrapServerActionResult(await getIpcPhotoFeishuConfig())
        if (active) setInitial(value)
      } catch (error) {
        if (active) setLoadError(getActionErrorMessage(error, '加载配置'))
      }
    })()
    return () => { active = false }
  }, [attempt])

  const save = async (values: ConfigUpdate) => {
    setSaveError('')
    setSaving(true)
    try {
      const { chat_id, ...application } = values
      unwrapServerActionResult(await saveIpcPhotoFeishuConfig({
        ...application,
        ...(chat_id && chat_id !== initial?.chat_id ? { chat_id } : {}),
      }))
      void message.success('飞书机器人配置已保存')
      onClose()
    } catch (error) {
      setSaveError(getActionErrorMessage(error, '保存机器人配置'))
    } finally {
      setSaving(false)
    }
  }

  const selectedApp = initial?.applications.find((app) => app.app_id === (appId ?? initial.app_id))

  const selectApplication = (name: string) => {
    const app = initial?.applications.find((item) => item.name === name)
    if (!app) return
    setSaveError('')
    form.setFieldsValue({ app_id: app.app_id, app_secret: '' })
  }

  return (
    <Modal open title="飞书机器人设置" width={520} footer={null}
      onCancel={saving ? undefined : onClose} closable={!saving}
      mask={{ closable: !saving }} keyboard={!saving}>
      {loadError ? (
        <PlatformNotice type="error" title={loadError} showRulesLink={false}
          action={<Button onClick={() => { setLoadError(''); setAttempt((value) => value + 1) }}>重试</Button>} />
      ) : !initial ? (
        <Spin aria-label="正在读取机器人设置" />
      ) : (
        <Form<ConfigUpdate> form={form} layout="vertical" disabled={saving} onFinish={save}
          initialValues={{ name: initial.name, app_id: initial.app_id, chat_id: initial.chat_id }}>
          <SourceSchedule page="production:shift-log:shift-log-quality" code="ipc" disabled={saving} />
          <Form.Item name="name" label="应用名称" rules={[
            { required: true, whitespace: true, message: '请选择或输入应用名称' },
          ]}>
            <AutoComplete<string> aria-label="应用名称" placeholder="下拉选择或直接输入"
              suffixIcon={initial.applications.length > 0 ? <DownOutlined /> : undefined}
              maxLength={80} allowClear virtual={false} defaultActiveFirstOption={false}
              options={initial.applications.map((app) => ({ value: app.name }))}
              onSelect={selectApplication}
              onClear={() => form.setFieldsValue({ app_id: '', app_secret: '' })} />
          </Form.Item>
          <Form.Item name="app_id" label="App ID" rules={[
            { required: true, message: '请输入飞书应用 App ID' },
            { pattern: /^cli_[A-Za-z0-9]+$/, message: '请输入以 cli_ 开头的 App ID' },
          ]}>
            <Input maxLength={128} autoComplete="off" placeholder="选择应用自动填入，或手动输入"
              onChange={() => form.setFieldValue('app_secret', '')} />
          </Form.Item>
          <Form.Item name="app_secret" label="App Secret" dependencies={['app_id']}
            extra={selectedApp?.app_secret_configured ? '留空即可沿用此应用的密钥。' : undefined}
            rules={[({ getFieldValue }) => ({
              validator(_, value: string | undefined) {
                const hasSavedSecret = initial.applications.some(
                  (app) => app.app_id === getFieldValue('app_id') && app.app_secret_configured,
                )
                if (value?.trim() || hasSavedSecret) {
                  return Promise.resolve()
                }
                return Promise.reject(new Error('请输入 App Secret'))
              },
            })]}>
            <Input.Password maxLength={256} autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="chat_id" label="质控飞书群 ID"
            extra="台账共用的接收群，切换应用时保留此设置。"
            rules={[
              { required: Boolean(initial.chat_id), message: '请输入质控飞书群 ID' },
              { pattern: /^oc_[A-Za-z0-9]+$/, message: '请输入以 oc_ 开头的群 ID' },
            ]}>
            <Input maxLength={128} autoComplete="off" />
          </Form.Item>
          {saveError && <PlatformNotice type="error" title={saveError} showRulesLink={false} />}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>取消</Button>
            <Button type="primary" htmlType="submit" loading={saving}>保存</Button>
          </div>
        </Form>
      )}
    </Modal>
  )
}

export default function IpcPhotoFeishuSettings({ buttonText, changed }: { buttonText?: string; changed?: () => void } = {}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button size={buttonText ? 'small' : undefined} type={buttonText ? 'link' : 'default'} icon={!buttonText && <SettingOutlined />} onClick={() => setOpen(true)}>{buttonText ?? '飞书机器人设置'}</Button>
      {open && <SettingsModal onClose={() => { setOpen(false); changed?.() }} />}
    </>
  )
}
