'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, Input, Select, Tag } from 'antd'
import {
  resolveEnvironmentInspectionLedger,
  saveEnvironmentInspectionLedger,
  syncEnvironmentInspectionLedger,
  testEnvironmentInspectionLedger,
  type InspectionCatalogTable,
  type InspectionRecipient,
  type InspectionSavedTable,
} from '@/actions/environment-inspections'

const PAGE_KEY = 'environment:settings'

interface ConfigState {
  app_token: string
  tables: InspectionSavedTable[]
  recipients?: InspectionRecipient[]
  notify_time?: string
  last_test_status: string
  last_test_error: string
}

function mergePeople(current: InspectionRecipient[], extra: InspectionRecipient[]) {
  const named = new Map(current.map((person) => [person.feishu_open_id, person]))
  for (const person of extra) {
    if (person.feishu_open_id && person.display_name) named.set(person.feishu_open_id, person)
  }
  return [...named.values()]
}

function testTag(status: string) {
  if (status === 'success') return <Tag color="success">绑定正常</Tag>
  if (status === 'failed') return <Tag color="error">绑定失败</Tag>
  return <Tag>未测试</Tag>
}

export function InspectionLedgerSettings() {
  const [link, setLink] = useState('')
  const [appToken, setAppToken] = useState('')
  const [catalog, setCatalog] = useState<InspectionCatalogTable[]>([])
  const [primaryId, setPrimaryId] = useState<string>()
  const [extraIds, setExtraIds] = useState<string[]>([])
  const [status, setStatus] = useState('')
  const [testStatus, setTestStatus] = useState('')
  const [testError, setTestError] = useState('')
  const [resolving, setResolving] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [people, setPeople] = useState<InspectionRecipient[]>([])
  const [picked, setPicked] = useState<Record<string, string[]>>({})
  const [notifyTime, setNotifyTime] = useState('')
  const pickedRef = useRef(picked)
  useEffect(() => {
    pickedRef.current = picked
  }, [picked])

  const searchPeople = useCallback(async (keyword: string) => {
    const query = new URLSearchParams()
    if (keyword.trim()) query.set('keyword', keyword.trim())
    try {
      const response = await fetch(`/api/v1/environment/settings/users?${query}`, {
        headers: { 'X-Dazah-Page-Key': PAGE_KEY },
      })
      const body: { data?: InspectionRecipient[]; message?: string } = await response.json().catch(() => ({}))
      if (!response.ok) {
        setStatus(body.message || '人员搜索失败')
        return
      }
      setPeople((current) => {
        const selected = new Set(Object.values(pickedRef.current).flat())
        const kept = current.filter((person) => selected.has(person.feishu_open_id))
        return mergePeople(kept, body.data || [])
      })
    } catch {
      setStatus('人员搜索失败')
    }
  }, [])

  useEffect(() => {
    void fetch('/api/v1/environment/inspections/config', { headers: { 'X-Dazah-Page-Key': PAGE_KEY } })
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
        const recipients = data.recipients || []
        const next: Record<string, string[]> = {}
        for (const person of recipients) {
          next[person.table_id] = [...(next[person.table_id] || []), person.feishu_open_id]
        }
        setPicked(next)
        setNotifyTime(data.notify_time || '')
        setPeople((current) => mergePeople(current, recipients))
      })
      .catch(() => setStatus('绑定加载失败'))
  }, [])

  useEffect(() => {
    void searchPeople('')
  }, [searchPeople])

  useEffect(() => {
    let timer: number | undefined
    const onInput = (event: Event) => {
      const target = event.target
      if (!(target instanceof HTMLInputElement) || !target.classList.contains('ant-select-input')) return
      if (!target.closest('.inspection-recipient-select')) return
      window.clearTimeout(timer)
      timer = window.setTimeout(() => void searchPeople(target.value), 300)
    }
    document.addEventListener('input', onInput, true)
    return () => {
      document.removeEventListener('input', onInput, true)
      window.clearTimeout(timer)
    }
  }, [searchPeople])

  const options = useMemo(() => {
    const named = new Map(catalog.map((table) => [table.table_id, table.table_name]))
    return [...named.entries()].map(([id, name]) => ({ value: id, label: `${name}（${id}）` }))
  }, [catalog])

  async function resolve() {
    setResolving(true)
    const result = await resolveEnvironmentInspectionLedger(link.trim())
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

  function selectedTables(): InspectionSavedTable[] {
    const names = new Map(catalog.map((table) => [table.table_id, table.table_name]))
    const ordered = [primaryId, ...extraIds.filter((id) => id !== primaryId)].filter((id): id is string => Boolean(id))
    return ordered.map((id) => ({ table_id: id, tab_name: names.get(id) || id }))
  }

  async function save() {
    setSaving(true)
    const names = new Map(people.map((person) => [person.feishu_open_id, person.display_name]))
    const tables = selectedTables()
    const result = await saveEnvironmentInspectionLedger({
      app_token: appToken.trim(),
      tables,
      notify_time: notifyTime,
      recipients: tables.flatMap((table) =>
        (picked[table.table_id] || []).flatMap((id) => {
          const displayName = names.get(id)
          return displayName ? [{ table_id: table.table_id, feishu_open_id: id, display_name: displayName }] : []
        }),
      ),
    })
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
    const result = await syncEnvironmentInspectionLedger()
    setSyncing(false)
    setStatus(result.ok ? result.data.message : result.message)
  }

  async function test() {
    setTesting(true)
    const result = await testEnvironmentInspectionLedger()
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
      <h2 className="mb-3 text-base font-semibold text-[var(--color-ink)]">巡查台账绑定</h2>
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
      <label className="mb-3 block text-sm text-[var(--color-slate)]">
        通知时间
        <Input
          type="time"
          className="mt-1"
          value={notifyTime}
          onChange={(event) => setNotifyTime(event.target.value)}
        />
      </label>
      <p className="mb-3 text-sm text-[var(--color-slate)]">
        到这个时间，每个车间单独发一条，只发给该车间自己的接收人。同一条里同时写超出标准和未巡查。没发出去会在当天稍后补发，已经发出的车间不会再发一遍。没填时间，或者某个车间没选人，就不发。
      </p>
      {selectedTables().map((table) => (
        <label key={table.table_id} className="mb-3 block text-sm text-[var(--color-slate)]">
          {table.tab_name}通知接收人
          <Select
            mode="multiple"
            className="inspection-recipient-select mt-1 w-full"
            showSearch
            placeholder="输入姓名搜索，可多选"
            filterOption={false}
            value={picked[table.table_id] || []}
            options={people.map((person) => ({ value: person.feishu_open_id, label: person.display_name }))}
            onSearch={(value) => void searchPeople(value)}
            onChange={(value) => setPicked({ ...picked, [table.table_id]: value })}
          />
        </label>
      ))}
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
