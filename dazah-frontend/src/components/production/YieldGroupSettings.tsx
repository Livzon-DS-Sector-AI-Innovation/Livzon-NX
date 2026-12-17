'use client'

import { useState } from 'react'
import { App, Button, Form, Input, Modal, Spin, TimePicker } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { getYieldGroup, saveYieldGroup } from '@/actions/production-yield-group'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'

type View = components['schemas']['YieldGroupView']
type Fields = { chat: string; clock: Dayjs | null; appId: string; secret: string }

export default function YieldGroupSettings({ product, name }: { product: string; name: string }) {
  const { message, modal } = App.useApp()
  const [open, setOpen] = useState(false)
  const [config, setConfig] = useState<View>()
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm<Fields>()
  const chat = Form.useWatch('chat', form)
  const appId = Form.useWatch('appId', form)?.trim()
  const keepSecret = Boolean(config?.app_ready && config.app_id === appId)

  async function load() {
    setOpen(true)
    setConfig(undefined)
    setError('')
    try {
      const data = unwrapServerActionResult(await getYieldGroup(product))
      setConfig(data)
      form.setFieldsValue({
        appId: data.app_id,
        secret: '',
        chat: data.chat_id,
        clock: data.default_time ? dayjs('2000-01-01T' + data.default_time) : null,
      })
    } catch (err) {
      setError(getActionErrorMessage(err, '加载产量填报群'))
    }
  }

  function confirmSave(fields: Fields) {
    if (!config || saving) return
    const chatId = fields.chat?.trim() ?? ''
    const nextAppId = fields.appId?.trim() ?? ''
    const secret = fields.secret?.trim()
    const clock = fields.clock?.format('HH:mm') ?? null
    if (chatId === config.chat_id && clock === config.default_time && nextAppId === config.app_id && !secret) {
      setOpen(false)
      return
    }
    modal.confirm({
      title: chatId ? '确认设置' + name + '产量填报群？' : '确认关闭' + name + '产量推送？',
      content: chatId
        ? '群 ' + chatId + ' 的成员将看到批号和计划放罐时间。保存后旧卡片失效。'
        : '停止向原群发送填报卡片，原有卡片将不能提交。',
      okText: '确认保存',
      cancelText: '取消',
      onOk: async () => {
        setSaving(true)
        try {
          unwrapServerActionResult(await saveYieldGroup(product, {
            chat_id: chatId, default_time: clock, revision: config.revision,
            app_id: nextAppId, ...(secret && { app_secret: secret }),
          }))
          message.success(chatId ? '产量填报群已保存' : '产量推送已关闭')
          setOpen(false)
        } catch (err) {
          message.error(getActionErrorMessage(err, '保存产量填报群'))
        } finally {
          setSaving(false)
        }
      },
    })
  }

  return (
    <>
      <Button size="small" onClick={() => void load()}>产量填报群</Button>
      {open && <Modal
        title={name + ' · 产量填报群'} open={open} width={440}
        okText="保存" cancelText="取消" onOk={() => form.submit()}
        okButtonProps={{ disabled: !config }} confirmLoading={saving}
        onCancel={() => setOpen(false)} closable={!saving} cancelButtonProps={{ disabled: saving }}
        mask={{ closable: false }} keyboard={!saving}
      >
        {error && <div role="status">{error} <Button onClick={() => void load()}>重试</Button></div>}
        {!error && !config && <Spin size="small" />}
        <Form form={form} layout="vertical" hidden={!config} disabled={saving} onFinish={confirmSave} clearOnDestroy>
          <Form.Item label="产量填报应用 App ID" name="appId"
            rules={[
              { required: Boolean(chat?.trim()), whitespace: true, message: '请输入产量填报应用 App ID' },
              { transform: (v: string) => v?.trim(), pattern: /^(cli_[a-zA-Z0-9]+)?$/, message: '请输入以 cli_ 开头的 App ID' },
            ]}>
            <Input maxLength={128} placeholder="cli_…" autoComplete="off" />
          </Form.Item>
          <Form.Item label="App Secret" name="secret"
            rules={[{ required: Boolean(appId && !keepSecret), whitespace: true, message: '请输入新应用的 App Secret' }]}>
            <Input.Password maxLength={256} autoComplete="new-password" placeholder={keepSecret ? '已配置，留空保持不变' : '请输入产量填报应用的 App Secret'} />
          </Form.Item>
          <Form.Item label="飞书群 ID" name="chat" extra="按计划放罐时间发送，留空关闭推送。"
            rules={[{ transform: (v: string) => v?.trim(), pattern: /^oc_[A-Za-z0-9]+$/, message: '请输入以 oc_ 开头的飞书群 ID' }]}>
            <Input maxLength={128} placeholder="oc_…" allowClear />
          </Form.Item>
          <Form.Item label="默认放罐时刻（北京时间）" name="clock"
            extra={product === 'DR' ? '多拉菌素按放罐日期和此时刻计算。' : '仅在排产未指定时刻时使用，留空则跳过该批次。'}
            rules={[{ required: product === 'DR' && Boolean(chat?.trim()), message: '请设置默认放罐时刻' }]}>
            <TimePicker format="HH:mm" needConfirm={false} placeholder="选择时刻" style={{ width: '100%' }} />
          </Form.Item>
        </Form>
      </Modal>}
    </>
  )
}
