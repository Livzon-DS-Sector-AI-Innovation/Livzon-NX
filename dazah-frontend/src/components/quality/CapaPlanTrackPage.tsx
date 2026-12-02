'use client'

import { alignFeishuColumns, feishuColumnLayouts } from './feishuColumnLayout'

import { useCallback, useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { App, Button, Descriptions, Drawer, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Typography, DatePicker } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { SyncOutlined } from '@ant-design/icons'
import dayjs, { Dayjs } from 'dayjs'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  createCapaPlanTrack as createCapaPlanTrackAction,
  deleteCapaPlanTrack as deleteCapaPlanTrackAction,
  syncCapaPlanTrackToFeishu,
  syncCapaPlanTracksFromFeishu,
  updateCapaPlanTrack as updateCapaPlanTrackAction,
} from '@/actions/quality-capa'
import { fetchCapaPlanTracks, fetchQualityPersonDirectory } from '@/lib/api/client/quality'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import { getActionErrorMessage, unwrapServerActionResult } from '@/lib/server-action-result'

import { PersonCell } from './PersonCell'
import { qualityTokens } from './themeTokens'
import { progressMeta, reminderMeta, PROGRESS_OPTIONS, REMINDER_OPTIONS } from './capaPlanTrackLabels'
import { ConfirmFlag } from './ConfirmFlag'
import type { CapaPlanTrackItem, CreateCapaPlanTrackRequest } from '@/types/quality'

type PlanTrackFormValues = {
  capa_code?: string
  plan_content?: string
  due_date?: Dayjs | null
  owner_name?: string | null
  department?: string | null
  progress?: string | null
  reminder_status?: string
}

function getErrorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback
}

export function CapaPlanTrackPage() {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const searchParams = useSearchParams()
  const { canDelete, canSync } = usePagePermissions('quality:capas:capa-plans')
  const [capaCodeFilter, setCapaCodeFilter] = useState(searchParams.get('capa_code') ?? '')
  const [saving, setSaving] = useState(false)
  const [pulling, setPulling] = useState(false)
  const [open, setOpen] = useState(false)
  const [editingRecord, setEditingRecord] = useState<CapaPlanTrackItem | null>(null)
  const [detailRecordId, setDetailRecordId] = useState<string | null>(null)
  const [form] = Form.useForm<PlanTrackFormValues>()
  const selectedDepartment = Form.useWatch('department', form)

  const { data, isLoading: loading, error } = useQuery({
    queryKey: ['quality-capa-plan', 'list', { capa_code: capaCodeFilter }],
    queryFn: async () => {
      const tracks = await fetchCapaPlanTracks({ page: 1, page_size: 50, capa_code: capaCodeFilter || undefined })
      return { items: tracks.items }
    },
  })

  const { data: contacts = [] } = useQuery({
    queryKey: ['quality-person-directory'],
    queryFn: fetchQualityPersonDirectory,
    staleTime: 5 * 60 * 1000,
  })

  const avatarByName = useMemo(() => {
    const map: Record<string, string> = {}
    for (const contact of contacts) {
      if (contact.name && contact.avatar_url) map[contact.name] = contact.avatar_url
    }
    return map
  }, [contacts])

  const contactOptions = contacts.map((contact) => ({
    label: [contact.department, contact.name].filter(Boolean).join(' - '),
    value: contact.name ?? '',
    department: contact.department ?? '',
  }))

  useEffect(() => {
    if (error) {
      message.error(getErrorMessage(error, '加载CAPA计划跟踪失败'))
    }
  }, [error, message])

  const items = data?.items ?? []
  const detailRecord = items.find(record => record.id === detailRecordId)
  const departmentOptions = Array.from(new Set([
    ...contacts.map(item => item.department), ...items.map(item => item.department),
  ].filter((value): value is string => Boolean(value)))).map(value => ({ label: value, value }))

  const renderPersons = useCallback((value: string | null | undefined) => {
    if (!value) return <span style={{ color: qualityTokens.textMuted }}>-</span>
    const names = value
      .split(/[、，,]/)
      .map((name) => name.trim())
      .filter(Boolean)
    if (names.length === 0) return <span style={{ color: qualityTokens.textMuted }}>-</span>
    return (
      <span style={{ display: 'inline-flex', flexDirection: 'column', gap: 2 }}>
        {names.map((name) => (
          <PersonCell key={name} name={name} avatarUrl={avatarByName[name] || null} />
        ))}
      </span>
    )
  }, [avatarByName])

  const columns = useMemo<ColumnsType<CapaPlanTrackItem>>(() => [
    { title: '关联CAPA编号', key: 'linked_capa_code', width: 170, render: (_, record) => <Link href={`/quality/capas/${record.capa_id}`}>{record.linked_capa_code || record.capa_code}</Link> },
    { title: 'CAPA编号', dataIndex: 'capa_code', key: 'capa_code', width: 170 },
    {
      title: '计划内容',
      dataIndex: 'plan_content',
      key: 'plan_content',
      width: 460,
      render: (value: string | null) => (
        <div style={{ whiteSpace: 'pre-line', wordBreak: 'break-word' }}>{value || '-'}</div>
      ),
    },
    {
      title: '责任人',
      dataIndex: 'owner_name',
      key: 'owner_name',
      width: 140,
      render: (value: string | null | undefined) => renderPersons(value),
    },
    { title: '部门', dataIndex: 'department', key: 'department', width: 140, render: (value: string | null) => value || '-' },
    {
      title: '部门负责人',
      dataIndex: 'department_head',
      key: 'department_head',
      width: 140,
      render: (value: string | null | undefined) => renderPersons(value),
    },
    {
      title: '进度',
      dataIndex: 'progress',
      key: 'progress',
      width: 110,
      render: (value: string | null | undefined) => {
        const { label, color } = progressMeta(value)
        return <Tag color={color}>{label}</Tag>
      },
    },
    {
      title: '提醒状态',
      dataIndex: 'reminder_status',
      key: 'reminder_status',
      width: 110,
      render: (value: string | null | undefined) => {
        const { label, color } = reminderMeta(value)
        return <Tag color={color}>{label}</Tag>
      },
    },
    { title: '预计完成时间', dataIndex: 'due_date', key: 'due_date', width: 130, render: (value: string | null) => value || '-' },
  ], [renderPersons])

  const openCreate = useCallback(() => {
    setEditingRecord(null)
    form.resetFields()
    form.setFieldsValue({ reminder_status: 'pending' })
    setOpen(true)
  }, [form])

  const openEdit = useCallback((record: CapaPlanTrackItem) => {
    setEditingRecord(record)
    form.setFieldsValue({
      capa_code: record.capa_code,
      plan_content: record.plan_content,
      due_date: record.due_date ? dayjs(record.due_date) : null,
      owner_name: record.owner_name,
      department: record.department,
      progress: record.progress,
      reminder_status: record.reminder_status,
    })
    setOpen(true)
  }, [form])

  const handleSubmit = useCallback(async () => {
    try {
      const values = await form.validateFields()
      const payload: CreateCapaPlanTrackRequest = {
        capa_code: values.capa_code?.trim() || null,
        plan_content: values.plan_content ?? '',
        due_date: values.due_date ? values.due_date.format('YYYY-MM-DD') : null,
        owner_name: values.owner_name ?? null,
        department: values.department ?? null,
        progress: values.progress ?? null,
        reminder_status: values.reminder_status ?? 'pending',
      }
      setSaving(true)
      const result = editingRecord
        ? await updateCapaPlanTrackAction(editingRecord.id, payload)
        : await createCapaPlanTrackAction(payload)
      const status = result && typeof result === 'object' && 'feishu_sync_status' in result
        ? result.feishu_sync_status
        : undefined
      if (status === 'conflict') {
        message.warning('本地计划已保存，请在详情中核对飞书同步冲突')
      } else if (status === 'failed') {
        message.warning(editingRecord
          ? '计划已保存，但飞书同步失败，请在详情中查看同步状态后重试'
          : '计划已创建，但飞书同步失败，请在详情中查看同步状态后重试')
      } else {
        message.success(editingRecord ? 'CAPA计划跟踪已更新' : 'CAPA计划跟踪已创建')
      }
      setOpen(false)
      queryClient.invalidateQueries({ queryKey: ['quality-capa-plan'] })
    } catch (error: unknown) {
      if (error && typeof error === 'object' && 'errorFields' in error) return
      message.error(getErrorMessage(error, '保存CAPA计划跟踪失败'))
    } finally {
      setSaving(false)
    }
  }, [editingRecord, form, queryClient, message])

  const handleDelete = useCallback(async (recordId: string) => {
    if (!canDelete) return
    try {
      await deleteCapaPlanTrackAction(recordId)
      message.success('本地CAPA计划跟踪已删除')
      queryClient.invalidateQueries({ queryKey: ['quality-capa-plan'] })
    } catch (error: unknown) {
      message.error(getErrorMessage(error, '删除CAPA计划跟踪失败'))
    }
  }, [canDelete, queryClient, message])

  const handlePullFromFeishu = async () => {
    if (!canSync) return
    setPulling(true)
    try {
      const result = unwrapServerActionResult(await syncCapaPlanTracksFromFeishu())
      const counts = [
        `同步 ${result.synced} 条`,
        `失败 ${result.failed} 条`,
        `冲突 ${result.conflicts} 条`,
        `跳过本地已删除 ${result.skipped_deleted} 条`,
        result.skipped_unchanged ? `跳过旧版或重复记录 ${result.skipped_unchanged} 条` : '',
        result.skipped_unversioned ? `跳过无法核对版本的记录 ${result.skipped_unversioned} 条` : '',
      ].filter(Boolean).join('，')
      if (result.failed || result.conflicts || result.skipped_unversioned) {
        message.warning(`拉取完成。${counts}`)
      } else {
        message.success(`拉取完成。${counts}`)
      }
      queryClient.invalidateQueries({ queryKey: ['quality-capa-plan'] })
    } catch (err) {
      message.error(getActionErrorMessage(err, '拉取CAPA计划跟踪'))
    } finally {
      setPulling(false)
    }
  }

  const handlePushToFeishu = async (recordId: string) => {
    if (!canSync) return
    try {
      unwrapServerActionResult(await syncCapaPlanTrackToFeishu(recordId))
      message.success('CAPA计划已回写飞书')
    } catch (error) {
      message.error(getActionErrorMessage(error, '回写CAPA计划跟踪'))
    } finally {
      queryClient.invalidateQueries({ queryKey: ['quality-capa-plan'] })
    }
  }

  return (
    <div>
      <div className="mb-4">
        <p className="mb-2 text-[13px] text-[var(--color-stone)]">质量管理 / CAPA管理 / 计划跟踪</p>
        <Typography.Title level={3} style={{ margin: 0 }}>CAPA计划跟踪</Typography.Title>
      </div>
      <Space style={{ marginBottom: 16 }} wrap>
        <Button type="primary" onClick={openCreate}>新增计划跟踪</Button>
        {canSync && <Button icon={<SyncOutlined />} loading={pulling} onClick={() => void handlePullFromFeishu()}>拉取飞书</Button>}
        <Link href="/quality/capas/ledger"><Button>查看CAPA台账</Button></Link>
      </Space>
      {capaCodeFilter ? (
        <Tag closable onClose={() => setCapaCodeFilter('')} style={{ marginBottom: 16 }}>
          CAPA编号：{capaCodeFilter}
        </Tag>
      ) : null}
      <Table<CapaPlanTrackItem>
        rowKey="id"
        loading={loading}
        columns={[
          ...alignFeishuColumns(columns, feishuColumnLayouts.capaPlan, { due_date: '预计完成时间', department_head_confirmed: '部门负责人确认' }),
          {
            title: '操作',
            key: 'action',
            width: 200,
            render: (_, record) => (
              <Space>
                <Button type="link" onClick={() => setDetailRecordId(record.id)}>详情</Button>
                <Button type="link" onClick={() => openEdit(record)}>编辑</Button>
                {canDelete && (
                  <Popconfirm
                    title="删除本地CAPA计划跟踪？"
                    description={record.feishu_base_record_id ? '关联飞书记录继续保留，后续拉取将跳过该记录。' : undefined}
                    onConfirm={() => handleDelete(record.id)}
                  >
                    <Button type="link" danger>删除</Button>
                  </Popconfirm>
                )}
              </Space>
            ),
          },
        ]}
        dataSource={items}
        pagination={false}
        scroll={{ x: columns.reduce((sum, column) => sum + Number(column.width || 160), 180) }}
      />
      <Drawer
        title="CAPA计划跟踪详情"
        open={Boolean(detailRecord)}
        onClose={() => setDetailRecordId(null)}
        size="large"
        extra={canSync && detailRecord && detailRecord.feishu_sync_status !== 'synced' && (
          <Popconfirm
            title="以本地计划回写飞书？"
            description="本地计划的字段值会写入对应的飞书字段。"
            onConfirm={() => handlePushToFeishu(detailRecord.id)}
          >
            <Button icon={<SyncOutlined />}>回写飞书</Button>
          </Popconfirm>
        )}
      >
        {detailRecord && <Descriptions column={1} bordered items={[
          { key: 'capa_code', label: 'CAPA编号', children: detailRecord.capa_code },
          { key: 'plan_content', label: '计划内容', children: <div style={{ whiteSpace: 'pre-line' }}>{detailRecord.plan_content}</div> },
          { key: 'due_date', label: '预计完成时间', children: detailRecord.due_date || '-' },
          { key: 'owner_name', label: '责任人', children: renderPersons(detailRecord.owner_name) },
          { key: 'owner_confirmed', label: '责任人确认', children: <ConfirmFlag confirmed={detailRecord.owner_confirmed} /> },
          { key: 'department_head', label: '部门负责人', children: renderPersons(detailRecord.department_head) },
          { key: 'department', label: '部门', children: detailRecord.department || '-' },
          { key: 'department_head_confirmed', label: '部门负责人确认', children: <ConfirmFlag confirmed={detailRecord.department_head_confirmed} /> },
          { key: 'progress', label: '进度', children: progressMeta(detailRecord.progress).label },
          { key: 'reminder_status', label: '提醒状态', children: reminderMeta(detailRecord.reminder_status).label },
          { key: 'linked_capa', label: '关联CAPA编号', children: <Link href={`/quality/capas/${detailRecord.capa_id}`}>{detailRecord.linked_capa_code || detailRecord.capa_code}</Link> },
          { key: 'sync', label: '飞书同步状态', children: detailRecord.feishu_sync_status === 'conflict' ? '同步冲突' : detailRecord.feishu_sync_status === 'failed' ? '同步失败' : detailRecord.feishu_sync_status === 'synced' ? '已同步' : '待同步' },
          { key: 'error', label: '同步说明', children: detailRecord.feishu_last_sync_error || '-' },
        ]} />}
      </Drawer>
      <Modal
        title={editingRecord ? '编辑CAPA计划跟踪' : '新增CAPA计划跟踪'}
        open={open}
        onOk={() => void handleSubmit()}
        onCancel={() => setOpen(false)}
        confirmLoading={saving}
        destroyOnHidden
      >
        <Form form={form} layout="vertical">
          <Form.Item name="capa_code" label="CAPA编号">
            <Input placeholder="手写CAPA编号，留空自动生成" allowClear />
          </Form.Item>
          <Form.Item name="plan_content" label="计划内容">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="due_date" label="预计完成时间">
            <DatePicker style={{ width: '100%' }} allowClear placeholder="选择日期" />
          </Form.Item>
          <Form.Item name="owner_name" label="责任人">
            <Select
              showSearch
              allowClear
              placeholder="选择或输入责任人"
              options={contactOptions}
              filterOption={(input, option) =>
                String(option?.label ?? '').toLowerCase().includes(input.toLowerCase())
              }

            />
          </Form.Item>
          <Form.Item name="department" label="部门">
            <Select showSearch allowClear optionFilterProp="label" placeholder="选择部门" options={departmentOptions} />
          </Form.Item>
          <Form.Item label="部门负责人">
            <Input aria-label="部门负责人" readOnly value={(selectedDepartment || '') === (editingRecord?.department || '') ? editingRecord?.department_head || '' : ''} placeholder="由飞书按部门自动生成" />
          </Form.Item>
          <Form.Item name="progress" label="进度">
            <Select allowClear options={PROGRESS_OPTIONS} />
          </Form.Item>
          <Form.Item name="reminder_status" label="提醒状态">
            <Select options={REMINDER_OPTIONS} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
