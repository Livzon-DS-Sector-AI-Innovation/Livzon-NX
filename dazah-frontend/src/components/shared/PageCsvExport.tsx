'use client'

import { useState } from 'react'
import { App, Button } from 'antd'
import { DownloadOutlined } from '@ant-design/icons'
import { authorizePageExport } from '@/actions/page-export'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { csvCell } from '@/lib/csv-cell'

type ExportProps = {
  rows: readonly object[]
  fields: Record<string, string>
  name: string
}

/** Export only the selected columns of the already scoped result set. */
export function PageCsvExport({ rows, fields, name }: ExportProps) {
  const { canExport, pageKey } = usePagePermissions()
  const { message } = App.useApp()
  const [busy, setBusy] = useState(false)
  if (!canExport || !pageKey) return null

  const download = async () => {
    setBusy(true)
    try {
      if (!await authorizePageExport(pageKey)) {
        message.error('未获得当前页面导出权限')
        return
      }
      const lines = [
        Object.values(fields).map(csvCell).join(','),
        ...rows.map(row => Object.keys(fields).map(key => {
          const value = (row as Record<string, unknown>)[key]
          return csvCell(typeof value === 'object' ? '' : value)
        }).join(',')),
      ]
      const link = document.createElement('a')
      link.href = URL.createObjectURL(new Blob(['\uFEFF', lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }))
      link.download = `${name}.csv`
      try {
        link.click()
      } finally {
        URL.revokeObjectURL(link.href)
      }
    } catch {
      message.error('导出失败，请刷新页面后重试')
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button icon={<DownloadOutlined />} loading={busy} disabled={!rows.length || !Object.keys(fields).length}
      onClick={() => void download()}>导出当前列表</Button>
  )
}
