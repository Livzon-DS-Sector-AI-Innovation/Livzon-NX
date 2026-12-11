'use client'

import { useEffect, useState } from 'react'
import { Button, Input, InputNumber, Progress, Select } from 'antd'
import { saveEnvironmentSettings, startEnvironmentPull, type MonitoringPullProgress } from '@/actions/environment-settings'

const PAGE_KEY = 'environment:settings'

interface Person {
  feishu_open_id: string
  display_name: string
}

interface StationOption {
  mn: string
  name: string
}

export function EnvironmentSettingsForm() {
  const [baseUrl, setBaseUrl] = useState('')
  const [loginName, setLoginName] = useState('')
  const [password, setPassword] = useState('')
  const [appId, setAppId] = useState('')
  const [secret, setSecret] = useState('')
  const [ratio, setRatio] = useState(1.5)
  const [points, setPoints] = useState(3)
  const [stations, setStations] = useState<StationOption[]>([])
  const [people, setPeople] = useState<Person[]>([])
  const [picked, setPicked] = useState<Record<string, string[]>>({})
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)
  const [pull, setPull] = useState<MonitoringPullProgress>({ status: 'idle', done: 0, total: 0, message: '', error: '' })
  const [directoryError, setDirectoryError] = useState('')

  useEffect(() => {
    void fetch('/api/v1/environment/settings', { headers: { 'X-Dazah-Page-Key': PAGE_KEY } })
      .then((response) => response.json())
      .then((body: { data?: { monitoring_base_url?: string; monitoring_login?: string; monitoring_password_masked?: string; app_id?: string; app_secret_masked?: string; anomaly_ratio?: number; trend_points?: number; stations?: StationOption[]; recipients?: Array<{ station_mn: string; feishu_open_id: string }> } }) => {
        const data = body.data
        if (!data) return
        setBaseUrl(data.monitoring_base_url || '')
        setLoginName(data.monitoring_login || '')
        setPassword(data.monitoring_password_masked || '')
        setAppId(data.app_id || '')
        setSecret(data.app_secret_masked || '')
        setStations(data.stations || [])
        setRatio(data.anomaly_ratio || 1.5)
        setPoints(data.trend_points || 3)
        const next: Record<string, string[]> = {}
        for (const item of data.recipients || []) {
          next[item.station_mn] = [...(next[item.station_mn] || []), item.feishu_open_id]
        }
        setPicked(next)
      })
      .catch(() => setMessage('设置加载失败'))
    void fetch('/api/v1/environment/settings/users', { headers: { 'X-Dazah-Page-Key': PAGE_KEY } })
      .then(async (response) => {
        const body: { data?: Person[]; message?: string } = await response.json().catch(() => ({}))
        if (!response.ok) {
          setDirectoryError(body.message || '飞书通讯录读取失败')
          return
        }
        setPeople(body.data || [])
      })
      .catch(() => setDirectoryError('飞书通讯录读取失败'))
    void fetch('/api/v1/environment/settings/pull', { headers: { 'X-Dazah-Page-Key': PAGE_KEY } })
      .then((response) => response.json())
      .then((body: { data?: MonitoringPullProgress }) => {
        if (body.data?.status && body.data.status !== 'idle') setPull(body.data)
      })
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    if (pull.status !== 'running') return
    const timer = setInterval(() => {
      void fetch('/api/v1/environment/settings/pull', { headers: { 'X-Dazah-Page-Key': PAGE_KEY } })
        .then((response) => response.json())
        .then((body: { data?: MonitoringPullProgress }) => {
          if (body.data) setPull(body.data)
        })
        .catch(() => undefined)
    }, 2000)
    return () => clearInterval(timer)
  }, [pull.status])

  async function save() {
    setSaving(true)
    const names = new Map(people.map((person) => [person.feishu_open_id, person.display_name]))
    const recipients = Object.entries(picked).flatMap(([station_mn, openIds]) =>
      openIds.map((feishu_open_id) => ({
        station_mn,
        feishu_open_id,
        display_name: names.get(feishu_open_id) || feishu_open_id,
      })),
    )
    setMessage(await saveEnvironmentSettings({
      app_id: appId,
      app_secret: secret,
      monitoring_base_url: baseUrl,
      monitoring_login: loginName,
      monitoring_password: password,
      anomaly_ratio: ratio,
      trend_points: points,
      recipients,
    }))
    setSaving(false)
  }

  return (
    <section className="max-w-xl">
      <p className="mb-4 text-sm text-[var(--color-slate)]">生产环境在这里填写监测平台和飞书应用。保存后同步、历史补数和通知都读这份配置，不写死在代码里。</p>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        监测平台地址
        <Input value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} className="mt-1" />
      </label>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        监测平台账号
        <Input value={loginName} onChange={(event) => setLoginName(event.target.value)} className="mt-1" />
      </label>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        监测平台密码
        <Input.Password value={password} onChange={(event) => setPassword(event.target.value)} className="mt-1" />
      </label>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        飞书 App ID
        <Input value={appId} onChange={(event) => setAppId(event.target.value)} className="mt-1" />
      </label>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        飞书 App Secret
        <Input.Password value={secret} onChange={(event) => setSecret(event.target.value)} className="mt-1" />
      </label>
      {directoryError ? <p className="mb-3 text-sm text-[var(--color-error)]">{directoryError}</p> : null}
      <div className="mb-3 flex gap-3">
        <label className="text-sm text-[var(--color-slate)]">
          异常倍数
          <InputNumber min={1.1} step={0.1} value={ratio} onChange={(value) => setRatio(Number(value) || 1.5)} className="mt-1 block" />
        </label>
        <label className="text-sm text-[var(--color-slate)]">
          连续上升点数
          <InputNumber min={2} value={points} onChange={(value) => setPoints(Number(value) || 3)} className="mt-1 block" />
        </label>
      </div>
      {stations.map((station) => (
        <label key={station.mn} className="mb-3 block text-sm text-[var(--color-slate)]">
          {station.name}责任人
          <Select
            mode="multiple"
            className="mt-1 w-full"
            placeholder="从飞书通讯录选择，可多选"
            optionFilterProp="label"
            value={picked[station.mn] || []}
            options={people.map((person) => ({ value: person.feishu_open_id, label: person.display_name }))}
            onChange={(value) => setPicked({ ...picked, [station.mn]: value })}
          />
        </label>
      ))}
      <div className="flex gap-2">
        <Button type="primary" loading={saving} onClick={() => void save()}>保存</Button>
        <Button
          loading={pull.status === 'running'}
          onClick={() => {
            setPull({ status: 'running', done: 0, total: 0, message: '正在连接监测平台', error: '' })
            void startEnvironmentPull().then((result) => {
              if (!result.ok) {
                if (result.message.includes('正在拉取')) return
                setPull({ status: 'error', done: 0, total: 0, message: result.message, error: result.message })
                return
              }
              setPull(result.progress)
            })
          }}
        >
          拉取数据
        </Button>
      </div>
      {pull.status !== 'idle' ? (
        <div className="mt-3 rounded-lg border border-[var(--color-hairline)] bg-[var(--color-surface)] p-3">
          <p className="mb-2 text-sm text-[var(--color-ink)]">{pull.error || pull.message}</p>
          <Progress
            percent={pull.total > 0 ? Math.min(100, Math.round((pull.done / pull.total) * 100)) : pull.status === 'success' ? 100 : 0}
            status={pull.status === 'error' ? 'exception' : pull.status === 'success' ? 'success' : 'active'}
          />
        </div>
      ) : null}
      {message ? <p className="mt-3 text-sm text-[var(--color-ink)]">{message}</p> : null}
    </section>
  )
}
