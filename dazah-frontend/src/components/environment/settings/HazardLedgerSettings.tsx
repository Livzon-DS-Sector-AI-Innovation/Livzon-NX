'use client'

import { useEffect, useMemo, useState } from 'react'
import { Button, Input, Select, Tag } from 'antd'
import {
  resolveEnvironmentHazardLedger,
  saveEnvironmentHazardLedger,
  syncEnvironmentHazardLedger,
  testEnvironmentHazardLedger,
  type HazardCatalogTable,
  type HazardSavedTable,
} from '@/actions/environment-hazards'

const PAGE_KEY = 'environment:settings'

interface ConfigState {
  app_token: string
  tables: HazardSavedTable[]
  last_test_status: string
  last_test_error: string
}

function testTag(status: string) {
  if (status === 'success') return <Tag color="success">绑定正常</Tag>
  if (status === 'failed') return <Tag color="error">绑定失败</Tag>
  return <Tag>未测试</Tag>
}

export function HazardLedgerSettings() {
  const [link, setLink] = useState('')
  const [appToken, setAppToken] = useState('')
  const [catalog, setCatalog] = useState<HazardCatalogTable[]>([])
  const [primaryId, setPrimaryId] = useState<string>()
  const [extraIds, setExtraIds] = useState<string[]>([])
  const [status, setStatus] = useState('')
  const [testStatus, setTestStatus] = useState('')
  const [testError, setTestError] = useState('')
  const [resolving, setResolving] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [syncing, setSyncing] = useState(false)

  useEffect(() => {
    void fetch('/api/v1/environment/hazards/config', { headers: { 'X-Dazah-Page-Key': PAGE_KEY } })
      .then((response) => response.json())
      .then((body: { data?: ConfigState }) => {
        const data = body.data
        if (!data) return
        setAppToken(data.app_token || '')
        setTestStatus(data.last_test_status || '')
        setTestError(data.last_test_error || '')
        const tables = data.tables || []
        setCatalog(tables.map((table) => ({ table_id: table.table_id, table_name: table.tab_name })))
        setPrimaryId(tables[0]?.table_id)
        setExtraIds(tables.slice(1).map((table) => table.table_id))
      })
      .catch(() => setStatus('绑定加载失败'))
  }, [])

  const options = useMemo(() => {
    const named = new Map(catalog.map((table) => [table.table_id, table.table_name]))
    return [...named.entries()].map(([id, name]) => ({ value: id, label: `${name}（${id}）` }))
  }, [catalog])

  async function resolve() {
    setResolving(true)
    const result = await resolveEnvironmentHazardLedger(link.trim())
    setResolving(false)
    if (!result.ok) {
      setStatus(result.message)
      return
    }
    setAppToken(result.data.app_token)
    setCatalog(result.data.tables)
    const ids = new Set(result.data.tables.map((table) => table.table_id))
    const linked = result.data.table_id && ids.has(result.data.table_id) ? result.data.table_id : result.data.tables[0]?.table_id
    setPrimaryId(linked)
    setExtraIds((current) => current.filter((id) => id !== linked && ids.has(id)))
    setStatus(result.data.tables.length ? `已解析 ${result.data.tables.length} 张表` : '链接里没有子表')
  }

  function selectedTables(): HazardSavedTable[] {
    const names = new Map(catalog.map((table) => [table.table_id, table.table_name]))
    const ordered = [primaryId, ...extraIds.filter((id) => id !== primaryId)].filter((id): id is string => Boolean(id))
    return ordered.map((id) => ({ table_id: id, tab_name: names.get(id) || id }))
  }

  async function save() {
    setSaving(true)
    const result = await saveEnvironmentHazardLedger({ app_token: appToken.trim(), tables: selectedTables() })
    setSaving(false)
    if (!result.ok) {
      setStatus(result.message)
      return
    }
    setStatus('已保存')
    setTestStatus(result.data.last_test_status)
    setTestError(result.data.last_test_error)
  }

  async function syncLedger() {
    setSyncing(true)
    const result = await syncEnvironmentHazardLedger()
    setSyncing(false)
    setStatus(result.ok ? result.data.message : result.message)
  }

  async function test() {
    setTesting(true)
    const result = await testEnvironmentHazardLedger()
    setTesting(false)
    if (!result.ok) {
      setStatus(result.message)
      return
    }
    setTestStatus(result.data.success ? 'success' : 'failed')
    setTestError(result.data.success ? '' : result.data.message)
    setStatus(result.data.message)
  }

  return (
    <div className="max-w-3xl">
      <h2 className="mb-3 text-base font-semibold text-[var(--color-ink)]">隐患台账绑定</h2>
      <div className="mb-3 flex gap-2">
        <Input
          value={link}
          placeholder="粘贴多维表格 /base/ 或知识库 /wiki/ 链接"
          onChange={(event) => setLink(event.target.value)}
          onPressEnter={() => void resolve()}
        />
        <Button loading={resolving} onClick={() => void resolve()}>解析</Button>
      </div>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        第一个页签
        <Select
          className="mt-1 w-full"
          placeholder="解析链接后选择主数据表"
          value={options.some((item) => item.value === primaryId) ? primaryId : undefined}
          options={options}
          onChange={(value) => {
            setPrimaryId(value)
            setExtraIds((current) => current.filter((id) => id !== value))
          }}
        />
      </label>
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        其余页签
        <Select
          mode="multiple"
          className="mt-1 w-full"
          placeholder="勾选需要切换查看的其他子表"
          value={extraIds.filter((id) => id !== primaryId)}
          options={options.filter((item) => item.value !== primaryId)}
          onChange={(value) => setExtraIds(value)}
        />
      </label>
      <div className="mb-3 flex items-center gap-2 text-sm text-[var(--color-slate)]">
        {testTag(testStatus)}
        {testError ? <span>{testError}</span> : null}
      </div>
      <div className="flex gap-2">
        <Button type="primary" loading={saving} onClick={() => void save()}>保存</Button>
        <Button loading={testing} onClick={() => void test()}>测试绑定</Button>
        <Button loading={syncing} onClick={() => void syncLedger()}>同步到本地</Button>
      </div>
      {status ? <p className="mt-3 text-sm text-[var(--color-ink)]">{status}</p> : null}
    </div>
  )
}
