'use client'

import { useState } from 'react'
import { AuditOutlined } from '@ant-design/icons'
import { Button, Modal, Space, Table, Tag, Typography } from 'antd'
import Alert from '@/components/shared/PlatformNotice'
import { checkScheduleBatchNumbers } from '@/actions/schedule-batch-number-check'
import type { components } from '@/types/generated/schema'

type Report = components['schemas']['ScheduleBatchNumberReport']
type Finding = components['schemas']['BatchCheckFinding']
const MAX_FILE_BYTES = 1024 * 1024
const beijingTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short', hourCycle: 'h23',
})

export default function ScheduleBatchNumberCheck() {
  const [open, setOpen] = useState(false)
  const [files, setFiles] = useState<File[]>([])
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)

  function selectFiles(selected: File[]) {
    setReport(null)
    if (selected.length > 2 || selected.some((file) => file.size > MAX_FILE_BYTES || !/\.xlsx?$/i.test(file.name))) {
      setFiles([])
      setError('请选择 1 至 2 份 .xlsx 或 .xls 草稿，每份不超过 1 MB。')
      return
    }
    setFiles(selected)
    setError('')
  }

  async function runCheck() {
    setChecking(true)
    setError('')
    setReport(null)
    try {
      const form = new FormData()
      for (const file of files) form.append('draft_files', file)
      const result = await checkScheduleBatchNumbers(form)
      if (result.ok) setReport(result.data)
      else setError(result.message)
    } catch {
      setError('批号查重失败，请稍后重试。')
    } finally {
      setChecking(false)
    }
  }

  function close() {
    setOpen(false)
    setFiles([])
    setError('')
    setReport(null)
  }

  const uncheckedDraft = report?.sources.some(({ kind, batch_count }) => kind === 'draft' && batch_count === 0)
  const comparedArchive = report?.sources.some(({ kind, batch_count }) => kind === 'archive' && batch_count > 0)

  return (
    <>
      <Button icon={<AuditOutlined />} onClick={() => setOpen(true)}>批号查重</Button>
      <Modal
        open={open}
        title="L-苯丙氨酸批号查重"
        width={900}
        destroyOnHidden
        onCancel={close}
        onOk={() => void runCheck()}
        okText="开始查重"
        cancelText="关闭"
        closable={!checking}
        mask={{ closable: !checking }}
        keyboard={!checking}
        cancelButtonProps={{ disabled: checking }}
        okButtonProps={{ disabled: !files.length }}
        confirmLoading={checking}
      >
        <Space orientation="vertical" size="middle" className="w-full">
          <label className="block">
            <Typography.Text strong>排产草稿 Excel</Typography.Text>
            <input
              aria-label="排产草稿 Excel"
              type="file"
              multiple
              accept=".xlsx,.xls"
              disabled={checking}
              className="mt-2 block w-full"
              onChange={(event) => selectFiles(Array.from(event.target.files ?? []))}
            />
          </label>
          <Typography.Text type="secondary">
            选择 1 至 2 份从飞书导出的草稿，每份不超过 1 MB。与最新排产存档比对，草稿仅用于本次检查。
          </Typography.Text>
          {error && <Alert type="error" showIcon title={error} />}
          {report && (
            <>
              <div>
                {report.sources.map((source, index) => (
                  <div key={index}>
                    <Tag>{source.kind === 'archive' ? '最新存档' : '草稿'}</Tag>
                    <Typography.Text>{source.file_name} · {source.sheet_name} · {source.batch_count} 个批号</Typography.Text>
                    {source.archived_at && (
                      <Typography.Text type="secondary"> · 存档于 {beijingTime.format(new Date(source.archived_at))}{source.archived_by && ' · ' + source.archived_by}</Typography.Text>
                    )}
                  </div>
                ))}
              </div>
              {(!comparedArchive || uncheckedDraft || !report.checked_reductions) && (
                <Alert
                  type="warning"
                  showIcon
                  title="部分数据未参与比对"
                  description={
                    [
                      !comparedArchive && '当前存档中没有可比对的移种批号。',
                      uncheckedDraft && '有草稿未识别到移种批号，请核对首个可见工作表是否为 FA 排产表。',
                      !report.checked_reductions && '当前账号没有该产品的历史记录查看权限，减批记录未参与检查。',
                    ].filter(Boolean).join(' ')
                  }
                />
              )}
              <Typography.Text strong>
                已检查 {report.checked_batch_count} 个草稿批号，发现 {report.findings.length} 个待核对批号
              </Typography.Text>
              <Table<Finding>
                size="small"
                rowKey="batch_no"
                dataSource={report.findings}
                pagination={{ pageSize: 8, showSizeChanger: false }}
                locale={{ emptyText: report.checked_batch_count ? '已检查范围内未发现待核对批号' : '请检查草稿后重新查重' }}
                columns={[
                  { title: '批号', dataIndex: 'batch_no', width: 130 },
                  {
                    title: '待核对项',
                    width: 185,
                    render: (_, row) => (
                      <Space orientation="vertical" size={4}>
                        {row.conflicting_placements && <Tag color="orange">移种日期或罐号不同</Tag>}
                        {row.reduction_date && <Tag color="gold">{row.reduction_date} 有减批记录</Tag>}
                      </Space>
                    ),
                  },
                  {
                    title: '排产出处',
                    render: (_, row) => row.occurrences.map((item, index) => {
                      const source = report.sources[item.source_index]
                      return <div key={index}>{source.file_name} · {source.sheet_name} · {item.planned_date}{item.tank_no && ' · ' + item.tank_no}</div>
                    }),
                  },
                ]}
              />
            </>
          )}
        </Space>
      </Modal>
    </>
  )
}
