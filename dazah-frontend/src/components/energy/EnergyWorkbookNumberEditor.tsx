import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { App, Button, Input, InputNumber, Space, Typography } from 'antd'
import { saveWorkbookNumber } from '@/actions/energy-ledger'
import { formatAmount, resolveLedgerAction, type WorkbookCell } from '@/lib/api/energy-ledger'
import { getUserErrorMessage } from '@/lib/user-error'

export function EnergyWorkbookNumberEditor({ date, dataset, column, cell, onClose, onDirtyChange }: {
  date: string
  dataset: string
  column: number
  cell: WorkbookCell
  onClose: () => void
  onDirtyChange?: (dirty: boolean) => void
}) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  const [initial] = useState(() => ({
    value: cell.value,
    version: typeof cell.provenance?.version === 'number' ? cell.provenance.version : 0,
  }))
  const [value, setValue] = useState(initial.value ?? '')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const dirty = value !== (initial.value ?? '') || Boolean(reason)
  useEffect(() => {
    onDirtyChange?.(dirty || busy)
    if (!dirty && !busy) return
    function unload(event: BeforeUnloadEvent) { event.preventDefault() }
    window.addEventListener('beforeunload', unload)
    return () => {
      onDirtyChange?.(false)
      window.removeEventListener('beforeunload', unload)
    }
  }, [busy, dirty, onDirtyChange])

  function submit() {
    if (pending.current) return
    if (!value.trim() || !Number.isFinite(Number(value))) { setError('请输入有效数值'); return }
    if (value === initial.value) { onClose(); return }
    if (initial.value != null && !reason.trim()) { setError('请填写更正原因'); return }
    const save = async () => {
      try {
        await resolveLedgerAction(saveWorkbookNumber({ dataset, date, column, value, version: initial.version, reason }))
        await client.invalidateQueries({ queryKey: ['energy-ledger'] })
        message.success('数值已保存')
        onClose()
      } catch (cause) {
        setError(getUserErrorMessage(cause instanceof Error ? cause.message : '保存未完成，输入已保留', '保存未完成，输入已保留'))
      } finally { pending.current = false; setBusy(false) }
    }
    pending.current = true
    setBusy(true); setError('')
    if (initial.value == null) { void save(); return }
    modal.confirm({
      title: '确认更正数值',
      content: `${dataset} · ${date} · ${formatAmount(initial.value)} → ${formatAmount(value)}`,
      onOk: save,
      onCancel: () => { pending.current = false; setBusy(false) },
    })
  }

  return <Space orientation="vertical" size={4} onKeyDown={event => {
    event.stopPropagation()
    if (event.key === 'Escape' && !busy) onClose()
    if (event.key === 'Enter') submit()
  }}>
    <InputNumber<string> autoFocus stringMode aria-label="单元格数值" value={value || null} disabled={busy} onChange={next => setValue(next ?? '')} />
    {initial.value != null && <Input aria-label="更正原因" placeholder="更正原因" value={reason} maxLength={1000} disabled={busy} onChange={event => setReason(event.target.value)} />}
    <Space><Button size="small" type="primary" loading={busy} onClick={submit}>保存</Button><Button size="small" disabled={busy} onClick={onClose}>取消</Button></Space>
    {error && <Typography.Text aria-live="assertive" type="danger">{error}</Typography.Text>}
  </Space>
}
