'use client'

import { useEffect, useState } from 'react'
import { App, Button, Flex, Select, Tag, Typography } from 'antd'
import { SafetyCertificateOutlined } from '@ant-design/icons'
import type { LLMConfig } from '@/actions/settings'
import { getProductionModel, setProductionModel } from '@/actions/settings-production-model'
import type { components } from '@/types/generated/schema'

type Binding = components['schemas']['ProductionModelBinding']

export default function ProductionModelSetting({ configs, refresh }: {
  configs: LLMConfig[]
  refresh: () => void
}) {
  const { message } = App.useApp()
  const [binding, setBinding] = useState<Binding>()
  const [selected, setSelected] = useState<string>()
  const [failed, setFailed] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    void getProductionModel().then(result => {
      if (cancelled) return
      if (!result.ok) { setFailed(true); return }
      setBinding(result.data)
      setSelected(result.data.config_id ?? undefined)
    }).catch(() => { if (!cancelled) setFailed(true) })
    return () => { cancelled = true }
  }, [])

  const eligible = configs.filter(config => binding?.eligible_ids.includes(config.id))
  const choice = eligible.find(item => item.id === selected)
  const unchanged = binding?.status !== 'blocked' && (binding?.config_id ?? undefined) === selected
  async function save() {
    if (!binding || saving || unchanged || (selected && !choice)) return
    setSaving(true)
    try {
      const result = await setProductionModel(choice
        ? { config_id: choice.id, updated_at: choice.updated_at }
        : { config_id: null })
      if (!result.ok) { message.error(result.message); refresh(); return }
      setBinding(result.data)
      setSelected(result.data.config_id ?? undefined)
      message.success(choice ? '已保存生产智能分析模型' : '已解除绑定，保留本地统计和核查记录')
    } catch {
      message.error('保存结果暂未确认，请刷新核对。')
      refresh()
    } finally { setSaving(false) }
  }

  return <section aria-label="业务模块模型配置" style={{ marginTop: 24, paddingTop: 20, borderTop: '1px solid var(--color-border)' }}>
    <Typography.Title level={5} style={{ margin: '0 0 16px' }}>业务模块模型配置</Typography.Title>
    <Flex align="center" justify="space-between" gap={16} wrap>
      <Flex vertical gap={6}>
        <Flex align="center" gap={8} wrap>
          <Typography.Text strong>生产管理 · 智能分析</Typography.Text>
          {binding && <Tag color={binding.status === 'bound' ? 'green' : binding.status === 'blocked' ? 'orange' : 'default'}>
            {binding.status === 'bound' ? '已绑定' : binding.status === 'blocked' ? '连接已失效，请重新选择' : '未绑定'}
          </Tag>}
        </Flex>
        <Typography.Text type="secondary">103 车间 · L-苯丙氨酸 · 独立于全局模型</Typography.Text>
      </Flex>
      {failed ? <Button onClick={refresh}>重新加载生产模型</Button> :
        <Flex align="center" wrap gap={10}>
          <Select aria-label="生产智能分析模型" style={{ width: 300, maxWidth: '100%' }}
            placeholder="仅本地统计和人工核查" allowClear
            value={selected} onChange={setSelected} loading={!binding}
            disabled={!binding || saving || !eligible.length}
            options={eligible.map(item => ({ value: item.id, label: item.config_name + ' · ' + item.model_name }))} />
          <Button type="primary" disabled={!binding || unchanged || Boolean(selected && !choice)}
            loading={saving} onClick={() => void save()}>{!selected && binding && binding.status !== 'unbound' ? '解除绑定' : '保存绑定'}</Button>
        </Flex>}
    </Flex>
    <Typography.Paragraph type="secondary" style={{ margin: '14px 0 0' }}>
      <SafetyCertificateOutlined /> {failed ? '暂时无法读取绑定状态。' : binding && !eligible.length ?
        '暂时没有可绑定的内部模型。请核对上方连接的模型名称和接口地址是否与服务器批准的配置一致。' :
        '仅可选择已批准的内部模型。'}
      分析和追问会将当前事项的批号、罐号、日期和产量原值发送给内部模型。未绑定或连接失效时仍可查看统计、填写核查结果，不会切换到全局模型。
    </Typography.Paragraph>
  </section>
}
