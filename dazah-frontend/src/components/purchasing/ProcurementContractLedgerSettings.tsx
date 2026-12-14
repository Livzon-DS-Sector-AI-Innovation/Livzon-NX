'use client'

import { useEffect, useState } from 'react'
import { App, Button, Card, Input, Space, Table, Tag, Typography } from 'antd'
import { LinkOutlined, ReloadOutlined } from '@ant-design/icons'
import Alert from '@/components/shared/PlatformNotice'
import {
  saveProcurementContractLedger,
  syncProcurementContractLedger,
  testProcurementContractLedger,
} from '@/actions/purchasing'
import { fetchContractLedgerConfig } from '@/lib/api/purchasing'
import type {
  ContractLedgerConfigResponse,
  ContractLedgerSheetInfo,
} from '@/types/purchasing'

const POLL_INTERVAL_MS = 2000

type ProcurementContractLedgerSettingsProps = {
  initialConfig: ContractLedgerConfigResponse | null
  initialLoadFailed?: boolean
}

function formatTime(value: string | null | undefined) {
  if (!value) return '尚未同步'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function ProcurementContractLedgerSettings({
  initialConfig,
  initialLoadFailed = false,
}: ProcurementContractLedgerSettingsProps) {
  const { message } = App.useApp()
  const [config, setConfig] = useState(initialConfig)
  const [sourceUrl, setSourceUrl] = useState(initialConfig?.source_url ?? '')
  const [sheets, setSheets] = useState<ContractLedgerSheetInfo[]>(
    initialConfig?.sheets ?? [],
  )
  const [spreadsheetTitle, setSpreadsheetTitle] = useState(
    initialConfig?.spreadsheet_title ?? '',
  )
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [syncing, setSyncing] = useState(false)

  useEffect(() => {
    if (config?.sync_status !== 'syncing') return
    const timer = setInterval(async () => {
      try {
        const response = await fetchContractLedgerConfig()
        if (response.code !== 200 || !response.data) return
        const next = response.data
        setConfig(next)
        setSheets(next.sheets ?? [])
        setSpreadsheetTitle(next.spreadsheet_title ?? '')
        if (next.sync_status === 'success') {
          message.success(`合同台账已同步 ${next.synced_row_count} 行`)
        } else if (next.sync_status === 'error') {
          message.error(next.sync_error || '合同台账同步失败')
        }
      } catch {
        // 下一轮再试
      }
    }, POLL_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [config?.sync_status, message])

  async function handleTest() {
    const nextUrl = sourceUrl.trim()
    if (!nextUrl) {
      message.warning('请输入飞书电子表格链接')
      return
    }
    setTesting(true)
    try {
      const response = await testProcurementContractLedger(nextUrl)
      if (response.code !== 200 || !response.data) {
        message.error(response.message || '合同台账连接测试失败')
        return
      }
      setSheets(response.data.sheets ?? [])
      setSpreadsheetTitle(response.data.spreadsheet_title ?? '')
      message.success(`已识别 ${response.data.sheets.length} 张子表`)
    } catch {
      message.error('合同台账连接测试失败，请稍后重试')
    } finally {
      setTesting(false)
    }
  }

  async function handleSave() {
    const nextUrl = sourceUrl.trim()
    if (!nextUrl) {
      message.warning('请输入飞书电子表格链接')
      return
    }
    setSaving(true)
    try {
      const response = await saveProcurementContractLedger(nextUrl)
      if (response.code !== 200 || !response.data) {
        message.error(response.message || '合同台账保存失败')
        return
      }
      setConfig(response.data)
      setSheets(response.data.sheets ?? [])
      setSpreadsheetTitle(response.data.spreadsheet_title ?? '')
      message.success('采购合同台账配置已保存')
    } catch {
      message.error('合同台账保存失败，请稍后重试')
    } finally {
      setSaving(false)
    }
  }

  async function handleSync() {
    if (!config) {
      message.warning('请先保存合同台账链接')
      return
    }
    setSyncing(true)
    try {
      const response = await syncProcurementContractLedger()
      if (response.code !== 200 || !response.data) {
        message.error(response.message || '合同台账同步失败')
        return
      }
      setConfig(response.data.config)
      message.info('合同台账同步已启动')
    } catch {
      message.error('合同台账同步启动失败，请稍后重试')
    } finally {
      setSyncing(false)
    }
  }

  return (
    <Card title="合同台账" bordered={false}>
      <Space orientation="vertical" size="large" className="w-full">
        {initialLoadFailed && (
          <Alert
            type="warning"
            showIcon
            message="合同台账配置读取失败"
            description="可以继续粘贴链接并测试；保存前会再次读取全部子表。"
          />
        )}
        <div>
          <Typography.Paragraph className="!mb-3 text-[13px] text-[var(--color-steel)]">
            合同汇总读取本地镜像。同步会把飞书表格全部子表写入镜像，每天 06:10 之后自动更新一次。访问使用仓储模块已保存的飞书应用凭证。
          </Typography.Paragraph>
          <Typography.Text strong>飞书电子表格链接</Typography.Text>
          <Input
            className="mt-2"
            prefix={<LinkOutlined />}
            value={sourceUrl}
            placeholder="粘贴形如 …/sheets/… 的电子表格链接"
            onChange={(event) => setSourceUrl(event.target.value)}
          />
        </div>
        <Space wrap>
          <Button loading={testing} onClick={() => void handleTest()}>
            测试连接
          </Button>
          <Button type="primary" loading={saving} onClick={() => void handleSave()}>
            保存
          </Button>
          <Button
            icon={<ReloadOutlined />}
            loading={syncing || config?.sync_status === 'syncing'}
            disabled={!config}
            onClick={() => void handleSync()}
          >
            {config?.sync_status === 'syncing' ? '正在读取飞书表格' : '同步台账'}
          </Button>
        </Space>
        <div className="text-[13px] text-[var(--color-steel)]">
          {spreadsheetTitle ? `表格：${spreadsheetTitle}。` : '尚未识别表格。'}
          {`最近同步：${formatTime(config?.last_synced_at)}。`}
          {config ? `已同步 ${config.synced_row_count} 行。` : ''}
          {config?.sync_error ? ` ${config.sync_error}` : ''}
        </div>
        <Table<ContractLedgerSheetInfo>
          rowKey="sheet_id"
          size="small"
          pagination={false}
          dataSource={sheets}
          locale={{ emptyText: '测试连接后显示全部子表' }}
          columns={[
            { title: '子表', dataIndex: 'sheet_name' },
            {
              title: '表头',
              dataIndex: 'recognized',
              render: (recognized: boolean) =>
                recognized ? <Tag color="success">已识别</Tag> : <Tag>未识别</Tag>,
            },
            {
              title: '同步行数',
              dataIndex: 'row_count',
              render: (count: number) => (count > 0 ? count : '-'),
            },
          ]}
        />
      </Space>
    </Card>
  )
}
