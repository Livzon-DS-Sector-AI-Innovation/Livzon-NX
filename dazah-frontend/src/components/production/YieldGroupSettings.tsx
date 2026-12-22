'use client'

import { useState } from 'react'
import { App, Button, Flex, Form, Input, Modal, Space, Spin, Switch, Tag, TimePicker, Typography } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { runYieldCommand } from '@/actions/production-yield-cards'
import YieldGroupHelp from './YieldGroupHelp'
import YieldRecords from './YieldRecords'
import { yieldRequestId } from './yieldRequestId'
import { getYieldGroup, saveYieldGroup } from '@/actions/production-yield-group'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'
import type { components } from '@/types/generated/schema'

type View = components['schemas']['YieldGroupView']
type Fields = { auto: boolean; chat: string; clock: Dayjs | null; pushTime: Dayjs | null; appId: string; secret: string }
const beijingTime = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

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
        auto: data.auto_send,
        appId: data.app_id,
        secret: '',
        chat: data.chat_id,
        clock: data.default_time ? dayjs('2000-01-01T' + data.default_time) : null,
        pushTime: data.push_time ? dayjs('2000-01-01T' + data.push_time) : null,
      })
    } catch (err) {
      setError(getActionErrorMessage(err, '加载产量填报群'))
    }
  }

  function check(action: 'check' | 'trial') {
    if (!config?.revision || !config.allowed || saving) return
    const revision = config.revision
    if (appId !== config.app_id || chat?.trim() !== config.chat_id || form.getFieldValue('secret')?.trim()) {
      message.warning('请先保存新的应用和群配置')
      return
    }
    const run = async () => {
      setSaving(true)
      try {
        const text = unwrapServerActionResult(await runYieldCommand(product, {
          action, revision, request_id: yieldRequestId(), batch: '', expected_key: '', reason: '',
        }))
        message.success(text)
        if (action === 'check') setConfig(prev => prev && ({ ...prev, connected: true }))
      } catch (err) {
        message.error(getActionErrorMessage(err, '产量填报'))
        if (action === 'check') setConfig(prev => prev && ({ ...prev, connected: false }))
      } finally {
        setSaving(false)
      }
    }
    if (action === 'check') void run()
    else modal.confirm({
      title: '确认发送测试卡片？',
      content: <>
        <p>将向{config.development ? '测试群' : '正式填报群'}（尾号 {config.chat_id.slice(-4)}）发送 1 张{name}【模拟测试】卡。</p>
        <p>选用近 7 天内最近一批符合条件的未填报批次。群成员可见测试产量、提交人、时间和备注，请只填模拟数据。</p>
        <span>测试卡最长有效 24 小时，不计入产量或日报，原有填报卡仍可使用。</span>
      </>,
      okText: '发送', cancelText: '取消', onOk: run,
    })
  }

  function confirmSave(fields: Fields) {
    if (!config || saving) return
    const chatId = fields.chat?.trim() ?? ''
    const nextAppId = fields.appId?.trim() ?? ''
    const secret = fields.secret?.trim()
    const clock = fields.clock?.format('HH:mm') ?? null
    const pushTime = fields.pushTime?.format('HH:mm') ?? null
    const keepCards = chatId === config.chat_id && nextAppId === config.app_id
    const sameTime = clock === config.default_time
    const affected = keepCards ? (sameTime ? [] : config.default_batches ?? []) : config.active_batches ?? []
    const impact = affected.length ? ' 影响 ' + affected.length + ' 张卡片（' + affected.slice(0, 5).join('、') + (affected.length > 5 ? '等' : '') + '）。' : ''
    if (keepCards && !secret && sameTime && fields.auto === config.auto_send && pushTime === (config.push_time ?? null)) {
      setOpen(false)
      return
    }
    const timing = !fields.auto ? '暂停自动发卡和提醒' : pushTime ? '放罐当天 ' + pushTime + ' 发送' : '按计划放罐时间发送'
    modal.confirm({
      title: chatId ? '确认设置' + name + '产量填报群？' : '确认关闭' + name + '产量推送？',
      content: (!chatId
        ? '停止向原群发送填报卡片，原有卡片将不能提交。'
        : !keepCards
          ? timing + '。请核对目标群尾号 ' + chatId.slice(-4) + '，变更绑定后原群卡片失效。'
          : timing + '。已过推送时间的批次不自动补发。' + (affected.length
            ? '仅计划时刻随默认时刻变化的原卡失效。' : '已发出的正式卡仍可提交。')) + impact,
      okText: '确认保存',
      cancelText: '取消',
      onOk: async () => {
        setSaving(true)
        try {
          unwrapServerActionResult(await saveYieldGroup(product, {
            chat_id: chatId, default_time: clock, push_time: pushTime, revision: config.revision,
            ...(fields.auto !== config.auto_send && { auto_send: fields.auto }),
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
      <YieldRecords product={product} />
      {open && <Modal
        title={<Flex align="center" justify="space-between" style={{ marginInlineEnd: 30 }}>
          <span>{name} · 产量填报群</span>
          <YieldGroupHelp product={product} development={config?.development} />
        </Flex>} open={open} width={500}
        okText="保存" cancelText="取消" onOk={() => form.submit()}
        okButtonProps={{ disabled: !config }} confirmLoading={saving}
        onCancel={() => setOpen(false)} closable={!saving} cancelButtonProps={{ disabled: saving }}
        mask={{ closable: false }} keyboard={!saving}
      >
        {error && <div role="status">{error} <Button onClick={() => void load()}>重试</Button></div>}
        {!error && !config && <Spin size="small" />}
        <Form form={form} layout="vertical" hidden={!config} disabled={saving} onFinish={confirmSave} clearOnDestroy>
          {config && <Space wrap style={{ marginBottom: 12 }}>
            <Tag color={config.connected && config.allowed ? 'success' : 'default'}>
              {config.development ? '开发测试' : '正式环境'} · {!config.chat_id ? '未绑定' : !config.allowed ? '已隔离' : config.connected ? '已连接' : '未连接'}
            </Tag>
            <Button size="small" disabled={!config.allowed || saving} onClick={() => check('check')}>检测连接</Button>
            <Button size="small" disabled={!config.allowed || !config.revision || saving} onClick={() => check('trial')}>发送测试卡片</Button>
          </Space>}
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
          <Form.Item label="飞书群 ID（会话 ID）" name="chat" extra="清空群 ID 会让原卡失效。临时停发请关闭自动推送。"
            rules={[{ transform: (v: string) => v?.trim(), pattern: /^oc_[A-Za-z0-9]+$/, message: '请输入以 oc_ 开头的飞书群 ID' }]}>
            <Input maxLength={128} placeholder="oc_…" allowClear />
          </Form.Item>
          <Form.Item label="自动推送" name="auto" valuePropName="checked"
            extra="关闭后暂停自动发卡和提醒，已发卡仍可提交。">
            <Switch checkedChildren="开启" unCheckedChildren="关闭" />
          </Form.Item>
          <Form.Item label="填报卡推送时间（北京时间）" name="pushTime"
            extra="留空按计划放罐时间发送。指定后在放罐当天定时发送，不改变计划放罐时间。">
            <TimePicker format="HH:mm" needConfirm={false} placeholder="跟随计划放罐时间" allowClear style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item label="默认放罐时刻（北京时间）" name="clock"
            extra={product === 'DR' ? '多拉菌素排产只有日期，需补充计划放罐时刻。' : '排产只有日期时，用此时刻补全。留空则跳过这类批次。'}
            rules={[{ required: product === 'DR' && Boolean(chat?.trim()), message: '请设置默认放罐时刻' }]}>
            <TimePicker format="HH:mm" needConfirm={false} placeholder="选择时刻" style={{ width: '100%' }} />
          </Form.Item>
        </Form>
        {config?.updated_at && (
          <Typography.Text type="secondary">
            最近修改　{config.updated_by_name?.trim() || '姓名未记录'} · {' '}
            <time dateTime={config.updated_at}>{beijingTime.format(new Date(config.updated_at))}</time>（北京时间）
          </Typography.Text>
        )}
      </Modal>}
    </>
  )
}
