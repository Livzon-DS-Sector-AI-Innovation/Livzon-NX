import { useState } from 'react'
import { RobotOutlined } from '@ant-design/icons'
import { Button, Form, Input, Modal, Tag, Typography } from 'antd'
import type { Flow } from './reportingConfig'
import css from './reportingApps.module.css'

type Props = {
  trigger?: string
  flow: Flow
  secrets: Record<string, string>
  usage: string[]
  savedIds: string[]
  onChange: (patch: Partial<Flow>, secrets: Record<string, string>) => void
}
type Fields = NonNullable<Flow['apps']>[number] & { secret?: string }

export function ReportingApps(props: Props) {
  const [open, setOpen] = useState(false)
  const { flow, trigger } = props
  const app = flow.apps?.[0]
  return <>
    {trigger ? <Button size="small" type="link" aria-label="配置本流程发送应用" onClick={() => setOpen(true)}
      style={{ padding: 0, height: 'auto', justifySelf: 'start', minWidth: 0, maxWidth: '100%' }}>
      <span className={css.trigger}>{trigger}</span>
    </Button> : <Button icon={<RobotOutlined />} onClick={() => setOpen(true)}>
      <span className={css.trigger}>{app ? <>自建应用<span className={css.appName}> · {app.name}</span></> : '配置自建应用'}</span>
    </Button>}
    {open && <AppDialog {...props} onClose={() => setOpen(false)} />}
  </>
}

function AppDialog({ flow, secrets, usage, savedIds, onChange, onClose }: Props & { onClose: () => void }) {
  const [form] = Form.useForm<Fields>()
  const app = flow.apps?.[0]
  const locked = !!app && savedIds.includes(app.app_id)
  const pending = app ? secrets[app.app_id] : undefined
  const currentId = Form.useWatch('app_id', form) ?? app?.app_id
  const keepSecret = locked || (!!pending && currentId?.trim() === app?.app_id)

  function apply(fields: Fields) {
    const name = fields.name.trim()
    const app_id = locked ? app.app_id : fields.app_id.trim()
    const secret = fields.secret?.trim() || (app_id === app?.app_id ? pending : undefined)
    onChange({ apps: [{ name, app_id }] }, secret ? { [app_id]: secret } : {})
    onClose()
  }

  return <Modal open centered width={520}
      styles={{ body: { maxHeight: '65dvh', overflowY: 'auto', paddingInline: 2 } }}
      title={<div className={css.title}>隐患台账自建应用
        {locked ? <Tag color="success">已绑定</Tag> : app ? <Tag color="processing">待保存</Tag> : <Tag>未配置</Tag>}
      </div>}
      okText="应用到草稿" cancelText="取消" onOk={() => form.submit()} onCancel={onClose}
      footer={(_, { OkBtn, CancelBtn }) => <div className={css.footer}>
        <Typography.Text type="secondary">点击「保存流程」后验证并生效</Typography.Text>
        <div><CancelBtn /><OkBtn /></div>
      </div>}>
      <Form name="reporting-app" form={form} layout="vertical" onFinish={apply}
        initialValues={{ name: app?.name ?? '隐患台账上报', app_id: app?.app_id ?? '', secret: '' }}>
        <Form.Item name="name" label="应用名称" rules={[
          { required: true, whitespace: true, message: '请输入应用名称' },
          { max: 80, message: '应用名称最多 80 个字符' },
        ]}>
          <Input maxLength={80} autoComplete="off" />
        </Form.Item>
        <Form.Item name="app_id" label="App ID" validateFirst
          extra={locked ? '已锁定 App ID，办理中的卡片仍使用此应用。'
            : '请使用台账专属应用。保存流程后将锁定 App ID，密钥可更换。'}
          rules={[
            { required: true, whitespace: true, message: '请输入 App ID' },
            { pattern: /^cli_[A-Za-z0-9_-]{1,96}$/, transform: (value: string) => value.trim(), message: '请输入以 cli_ 开头的有效 App ID' },
          ]}>
          <Input readOnly={locked} placeholder="cli_" autoComplete="off" spellCheck={false} />
        </Form.Item>
        <Form.Item name="secret" label="App Secret" required={!keepSecret} dependencies={['app_id']}
          rules={[{
            async validator(_, value?: string) {
              if (!value && keepSecret) return
              if (!value?.trim()) throw new Error('请输入 App Secret')
              if (value.trim().length > 512) throw new Error('App Secret 最多 512 个字符')
            },
          }]}>
          <Input.Password autoComplete="new-password" visibilityToggle={false}
            placeholder={keepSecret ? (pending ? '草稿已录入，留空保留' : '留空保持原密钥，填写后更换') : '请输入 App Secret'} />
        </Form.Item>
      </Form>
      <strong>发送位置（{usage.length}）</strong>
      {usage.length ? <ul className={css.usage}>
        {usage.map((node, index) => <li key={node + index}>{node}</li>)}
      </ul> : <Typography.Text type="secondary">暂无发送位置</Typography.Text>}
    </Modal>
}
