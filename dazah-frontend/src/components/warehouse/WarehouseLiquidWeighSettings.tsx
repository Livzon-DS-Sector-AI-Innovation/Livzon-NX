'use client'

import { useEffect, useState } from 'react'
import { App, Button, Form, Input, Select, Switch } from 'antd'
import { getUserErrorMessage } from '@/lib/user-error'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import {
  fetchWarehouseLiquidWeighNotifyContacts,
  fetchWarehouseLiquidWeighNotifySettings,
} from '@/lib/api/client/warehouse'
import { saveWarehouseLiquidWeighNotifySettingsAction } from '@/actions/warehouse'

type ContactOption = { value: string; label: string }

export function WarehouseLiquidWeighSettings() {
  const { message } = App.useApp()
  const { canSync } = usePagePermissions('warehouse:warehouse-settings')
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [passwordConfigured, setPasswordConfigured] = useState(false)
  const [contactOptions, setContactOptions] = useState<ContactOption[]>([])

  useEffect(() => {
    let cancelled = false
    fetchWarehouseLiquidWeighNotifySettings()
      .then((settings) => {
        if (cancelled) return
        setPasswordConfigured(settings.scale_password_configured)
        setContactOptions(
          settings.recipient_open_ids.map((openId) => ({ value: openId, label: openId }))
        )
        form.setFieldsValue({
          enabled: settings.enabled,
          scale_base_url: settings.scale_base_url,
          scale_username: settings.scale_username,
          scale_organ_code: settings.scale_organ_code,
          poll_interval_minutes: settings.poll_interval_minutes,
          recipient_open_ids: settings.recipient_open_ids,
          recipient_chat_ids: settings.recipient_chat_ids.join('\n'),
        })
        void fetchWarehouseLiquidWeighNotifyContacts('').then((rows) => {
          if (cancelled) return
          const named = rows.map((row) => ({ value: row.open_id, label: row.name }))
          setContactOptions((current) => {
            const seen = new Set(named.map((item) => item.value))
            return [...named, ...current.filter((item) => !seen.has(item.value))]
          })
        })
      })
      .catch((error: unknown) => {
        message.error(getUserErrorMessage(error instanceof Error ? error.message : '加载失败'))
      })
    return () => {
      cancelled = true
    }
  }, [form, message])

  const searchContacts = async (keyword: string) => {
    try {
      const rows = await fetchWarehouseLiquidWeighNotifyContacts(keyword)
      setContactOptions(rows.map((row) => ({ value: row.open_id, label: row.name })))
    } catch (error) {
      message.error(getUserErrorMessage(error instanceof Error ? error.message : '搜索失败'))
    }
  }

  const save = async () => {
    if (!canSync) return
    const values = await form.validateFields()
    setLoading(true)
    try {
      await saveWarehouseLiquidWeighNotifySettingsAction({
        enabled: Boolean(values.enabled),
        scale_base_url: String(values.scale_base_url || ''),
        scale_username: String(values.scale_username || ''),
        scale_organ_code: String(values.scale_organ_code || ''),
        poll_interval_minutes: Number(values.poll_interval_minutes || 5),
        scale_password: values.scale_password ? String(values.scale_password) : undefined,
        recipient_open_ids: (values.recipient_open_ids || []) as string[],
        recipient_chat_ids: String(values.recipient_chat_ids || '')
          .split(/[\n,]/)
          .map((item) => item.trim())
          .filter(Boolean),
      })
      if (values.scale_password) setPasswordConfigured(true)
      form.setFieldValue('scale_password', '')
      message.success('液体过磅通知设置已保存')
    } catch (error) {
      message.error(getUserErrorMessage(error instanceof Error ? error.message : '保存失败'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Form form={form} layout="vertical" disabled={!canSync} style={{ maxWidth: 640 }}>
      <Form.Item name="enabled" label="发送液体过磅通知" valuePropName="checked">
        <Switch />
      </Form.Item>
      <Form.Item
        name="poll_interval_minutes"
        label="抓取频率（分钟）"
        rules={[{ required: true, message: '请填写抓取频率' }]}
      >
        <Input type="number" min={1} max={1440} />
      </Form.Item>
      <Form.Item name="scale_base_url" label="地磅接口地址">
        <Input placeholder="http://地磅接口地址" />
      </Form.Item>
      <Form.Item name="scale_username" label="地磅账号">
        <Input />
      </Form.Item>
      <Form.Item name="scale_organ_code" label="地磅组织编码">
        <Input />
      </Form.Item>
      <Form.Item
        name="scale_password"
        label="地磅口令"
        extra={passwordConfigured ? '已保存口令，留空表示不修改' : '保存后不再显示明文'}
      >
        <Input.Password autoComplete="new-password" />
      </Form.Item>
      <Form.Item name="recipient_open_ids" label="接收人">
        <Select
          mode="multiple"
          showSearch
          filterOption={false}
          onSearch={searchContacts}
          options={contactOptions}
          placeholder="输入姓名搜索"
        />
      </Form.Item>
      <Form.Item name="recipient_chat_ids" label="接收群 chat_id" extra="一行一个">
        <Input.TextArea rows={3} />
      </Form.Item>
      <Button type="primary" onClick={save} loading={loading} disabled={!canSync}>
        保存
      </Button>
    </Form>
  )
}
