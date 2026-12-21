'use client'

import { useEffect, useState } from 'react'
import { Button, DatePicker, Input, Modal, Select, Upload } from 'antd'
import type { UploadFile } from 'antd'
import dayjs from 'dayjs'
import { createEnvironmentHazardRecord } from '@/actions/environment-hazards'

const PAGE_KEY = 'environment:hazards'

interface HazardField {
  name: string
  kind: string
  options: string[]
}

interface PersonOption {
  value: string
  label: string
}

function readFields(data: unknown): HazardField[] {
  if (!data || typeof data !== 'object' || !('fields' in data) || !Array.isArray(data.fields)) return []
  return data.fields.flatMap((item) => {
    if (!item || typeof item !== 'object' || !('name' in item) || typeof item.name !== 'string') return []
    const kind = 'kind' in item && typeof item.kind === 'string' ? item.kind : ''
    const rawOptions: unknown[] = 'options' in item && Array.isArray(item.options) ? item.options : []
    const options = rawOptions.filter((option): option is string => typeof option === 'string')
    return [{ name: item.name, kind, options }]
  })
}

function readPeople(data: unknown): PersonOption[] {
  if (!Array.isArray(data)) return []
  return data.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const value = 'feishu_open_id' in item && typeof item.feishu_open_id === 'string' ? item.feishu_open_id : ''
    const label = 'display_name' in item && typeof item.display_name === 'string' ? item.display_name : ''
    if (!value || !label) return []
    return [{ value, label }]
  })
}

async function fileBase64(file: File): Promise<string> {
  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('照片读取失败'))
    reader.readAsDataURL(file)
  })
  const marker = dataUrl.indexOf(',')
  return marker >= 0 ? dataUrl.slice(marker + 1) : dataUrl
}

export function HazardCreateDialog({
  open,
  tableId,
  onClose,
  onCreated,
}: {
  open: boolean
  tableId?: string
  onClose: () => void
  onCreated: () => void
}) {
  const [fields, setFields] = useState<HazardField[]>([])
  const [values, setValues] = useState<Record<string, string>>({})
  const [people, setPeople] = useState<Record<string, string[]>>({})
  const [personOptions, setPersonOptions] = useState<PersonOption[]>([])
  const [files, setFiles] = useState<Record<string, UploadFile[]>>({})
  const [status, setStatus] = useState('')
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open || !tableId) return
    let cancelled = false
    setFields([])
    setValues({})
    setPeople({})
    setFiles({})
    setStatus('')
    setLoading(true)
    void fetch(`/api/v1/environment/hazards/fields?table_id=${encodeURIComponent(tableId)}`, {
      headers: { 'X-Dazah-Page-Key': PAGE_KEY },
    })
      .then(async (response) => {
        const body: unknown = await response.json().catch(() => null)
        if (!response.ok) throw new Error('字段加载失败')
        return body && typeof body === 'object' && 'data' in body ? body.data : null
      })
      .then((data) => {
        if (!cancelled) setFields(readFields(data))
      })
      .catch(() => {
        if (!cancelled) setStatus('没能读到这张表的字段，请稍后重试')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, tableId])

  async function searchPeople(keyword: string) {
    const response = await fetch(
      `/api/v1/environment/hazards/people?keyword=${encodeURIComponent(keyword)}`,
      { headers: { 'X-Dazah-Page-Key': PAGE_KEY } },
    )
    const body: unknown = await response.json().catch(() => null)
    const data = body && typeof body === 'object' && 'data' in body ? body.data : []
    const found = readPeople(data)
    setPersonOptions((current) => {
      const kept = current.filter((item) => Object.values(people).some((ids) => ids.includes(item.value)))
      const seen = new Set(kept.map((item) => item.value))
      return [...kept, ...found.filter((item) => !seen.has(item.value))]
    })
  }

  async function submit() {
    if (!tableId) return
    const content = fields.find((field) => field.name === '隐患内容')
    if (content && !values[content.name]?.trim()) {
      setStatus('请填写隐患内容')
      return
    }
    setSaving(true)
    const encoded: Record<string, Array<{ name: string; content_base64: string }>> = {}
    try {
      for (const [name, list] of Object.entries(files)) {
        const photos = []
        for (const item of list) {
          const file = item.originFileObj
          if (!file) continue
          if (file.size > 2 * 1024 * 1024) {
            setStatus('单张照片不能超过 2MB')
            setSaving(false)
            return
          }
          photos.push({ name: file.name, content_base64: await fileBase64(file) })
        }
        if (photos.length) encoded[name] = photos
      }
    } catch {
      setSaving(false)
      setStatus('照片读取失败')
      return
    }
    const result = await createEnvironmentHazardRecord({
      table_id: tableId,
      values,
      people,
      files: encoded,
    })
    setSaving(false)
    if (!result.ok) {
      setStatus(result.message)
      return
    }
    onCreated()
    onClose()
  }

  return (
    <Modal
      title="新建隐患"
      open={open}
      onCancel={onClose}
      destroyOnHidden
      footer={[
        <Button key="cancel" onClick={onClose}>取消</Button>,
        <Button key="save" type="primary" loading={saving} disabled={loading || fields.length === 0} onClick={() => void submit()}>
          保存到飞书
        </Button>,
      ]}
    >
      {loading ? <p>正在读取字段</p> : null}
      {fields.map((field) => (
        <label key={field.name} className="mb-3 block text-sm text-[var(--color-slate)]">
          {field.name}
          {field.kind === 'auto' ? (
            <Input className="mt-1" disabled placeholder="保存后由这张表自动生成" />
          ) : null}
          {field.kind === 'text' ? (
            <Input.TextArea
              className="mt-1"
              autoSize={{ minRows: field.name.includes('内容') || field.name.includes('措施') ? 3 : 1 }}
              value={values[field.name] || ''}
              onChange={(event) => setValues((current) => ({ ...current, [field.name]: event.target.value }))}
            />
          ) : null}
          {field.kind === 'number' ? (
            <Input
              className="mt-1"
              value={values[field.name] || ''}
              onChange={(event) => setValues((current) => ({ ...current, [field.name]: event.target.value }))}
            />
          ) : null}
          {field.kind === 'select' || field.kind === 'multi' ? (
            <Select
              className="mt-1 w-full"
              mode={field.kind === 'multi' ? 'multiple' : undefined}
              allowClear
              options={field.options.map((option) => ({ value: option, label: option }))}
              value={field.kind === 'multi'
                ? (values[field.name] ? values[field.name].split(',').filter(Boolean) : [])
                : (values[field.name] || undefined)}
              onChange={(next) => {
                const text = Array.isArray(next) ? next.join(',') : (next || '')
                setValues((current) => ({ ...current, [field.name]: text }))
              }}
            />
          ) : null}
          {field.kind === 'date' ? (
            <DatePicker
              className="mt-1 w-full"
              value={values[field.name] ? dayjs(values[field.name]) : null}
              onChange={(next) => setValues((current) => ({
                ...current,
                [field.name]: next ? next.format('YYYY-MM-DD') : '',
              }))}
            />
          ) : null}
          {field.kind === 'person' ? (
            <Select
              className="mt-1 w-full"
              mode="multiple"
              showSearch
              filterOption={false}
              options={personOptions}
              value={people[field.name] || []}
              onSearch={(keyword) => void searchPeople(keyword)}
              onFocus={() => void searchPeople('')}
              onChange={(next) => setPeople((current) => ({ ...current, [field.name]: next }))}
            />
          ) : null}
          {field.kind === 'attachment' ? (
            <Upload
              className="mt-1 block"
              accept="image/jpeg,image/png,image/gif,image/webp"
              fileList={files[field.name] || []}
              beforeUpload={(file) => {
                setFiles((current) => ({
                  ...current,
                  [field.name]: [...(current[field.name] || []), { uid: file.uid, name: file.name, originFileObj: file }],
                }))
                return false
              }}
              onRemove={(file) => {
                setFiles((current) => ({
                  ...current,
                  [field.name]: (current[field.name] || []).filter((item) => item.uid !== file.uid),
                }))
              }}
            >
              <Button>选择照片</Button>
            </Upload>
          ) : null}
        </label>
      ))}
      {status ? <p className="text-sm text-[var(--color-ink)]">{status}</p> : null}
    </Modal>
  )
}
