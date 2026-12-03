'use client'

/**
 * 作业票台账（只读，数据来自妙搭镜像，每分钟同步）。
 *
 * 作业票的发起/审批/签字全部在飞书妙搭系统完成；本平台只展示镜像数据
 * 并提供 PDF 下载，不做任何写操作。
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Button,
  Card,
  Col,
  DatePicker,
  Input,
  message,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import Link from 'next/link'

import { getWorkPermits, getWorkPermitStats, syncMiaoPermits } from '@/actions/safety'
import {
  PERMITS_NEW_URL,
  WORK_PERMITS_PAGE_KEY,
} from '@/lib/work-permit-api'
import { usePagePermissions } from '@/hooks/usePagePermissions'
import PlatformNotice from '@/components/shared/PlatformNotice'
import {
  PERMIT_STATUS_OPTIONS,
  PERMIT_TYPE_OPTIONS,
  permitStatusLabel,
  permitTypeLabel,
} from './workPermitConstants'

type PermitStep = {
  step_order: number
  step_name: string
  approver_name: string | null
  status: string
  status_label: string | null
  signed_at: string | null
}

type PermitRow = {
  id: string
  permit_no: string
  permit_type: string
  permit_type_label: string | null
  status: string
  status_label: string | null
  applicant_unit: string | null
  work_unit: string | null
  content: string | null
  location: string | null
  planned_start: string | null
  planned_end: string | null
  created_at_miao: string | null
  applicant_name: string | null
  current_step: number | null
  steps: PermitStep[]
}

type ListData = {
  items: PermitRow[]
  total: number
  page: number
  page_size: number
}

type StatsData = {
  total: number
  by_status: Record<string, number>
  by_type: Record<string, number>
}

const STATUS_COLORS: Record<string, string> = {
  draft: 'default',
  signing: 'gold',
  pending: 'blue',
  approved: 'green',
  rejected: 'red',
  completed: 'cyan',
  cancelled: 'default',
}

const PAGE_SIZE = 20

type Filters = {
  permitType: string | null
  status: string | null
  keyword: string | null
  dateRange: [string, string] | null
}

function fmtTime(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '-'
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function WorkPermitListPanel({
  initialList,
  initialStats,
  initialError,
}: {
  initialList: ListData | null
  initialStats: StatsData | null
  initialError: string | null
}) {
  const permissions = usePagePermissions(WORK_PERMITS_PAGE_KEY)
  const [rows, setRows] = useState<PermitRow[]>(initialList?.items ?? [])
  const [total, setTotal] = useState(initialList?.total ?? 0)
  const [stats, setStats] = useState<StatsData | null>(initialStats)
  const [error, setError] = useState<string | null>(initialError)
  const [page, setPage] = useState(1)
  const [permitType, setPermitType] = useState<string | null>(null)
  const [status, setStatus] = useState<string | null>(null)
  const [keyword, setKeyword] = useState('')
  const [dateRange, setDateRange] = useState<[string, string] | null>(null)
  const [loading, setLoading] = useState(false)
  const [syncing, setSyncing] = useState(false)

  const load = useCallback(
    async (targetPage: number, overrides?: Partial<Filters>) => {
      const filters: Filters = {
        permitType,
        status,
        keyword: keyword.trim() || null,
        dateRange,
        ...overrides,
      }
      setLoading(true)
      const [listRes, statsRes] = await Promise.all([
        getWorkPermits({
          pageKey: WORK_PERMITS_PAGE_KEY,
          page: targetPage,
          pageSize: PAGE_SIZE,
          permitType: filters.permitType,
          status: filters.status,
          keyword: filters.keyword,
          createdFrom: filters.dateRange?.[0] ?? null,
          createdTo: filters.dateRange?.[1] ?? null,
        }),
        getWorkPermitStats(WORK_PERMITS_PAGE_KEY),
      ])
      setLoading(false)
      if (listRes.code === 200 && listRes.data) {
        setRows((listRes.data.items ?? []) as unknown as PermitRow[])
        setTotal(listRes.data.total ?? 0)
        setError(null)
      } else {
        setError(listRes.message ?? '作业票列表加载失败')
      }
      if (statsRes.code === 200 && statsRes.data) {
        setStats(statsRes.data as unknown as StatsData)
      }
    },
    [permitType, status, keyword, dateRange]
  )

  useEffect(() => {
    if (!initialList) {
      void load(1)
    }
    // 仅首次挂载兜底加载，之后由筛选/翻页触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSearch = useCallback(() => {
    setPage(1)
    void load(1)
  }, [load])

  const handleSync = useCallback(async () => {
    setSyncing(true)
    const response = await syncMiaoPermits(WORK_PERMITS_PAGE_KEY)
    setSyncing(false)
    if (response.code !== 200) {
      message.error(response.message ?? '同步失败')
      return
    }
    const result = response.data as
      | { status: string; synced: number; removed: number; error?: string | null }
      | null
    if (result?.status === 'skipped') {
      message.warning('妙搭对接未启用或未配置（请到安全飞书设置页配置）')
    } else if (result?.status === 'error') {
      message.error(result.error ?? '同步失败')
    } else {
      message.success(
        `同步完成：写入 ${result?.synced ?? 0} 条，移除 ${result?.removed ?? 0} 条`
      )
    }
    void load(page)
  }, [load, page])

  const columns: ColumnsType<PermitRow> = useMemo(
    () => [
      {
        title: '编号',
        dataIndex: 'permit_no',
        width: 150,
        render: (value: string, row) => (
          <Link href={`/safety/work-permits/${row.id}`}>{value}</Link>
        ),
      },
      {
        title: '票种',
        dataIndex: 'permit_type',
        width: 120,
        render: (value: string, row) => row.permit_type_label ?? permitTypeLabel(value),
      },
      {
        title: '状态',
        dataIndex: 'status',
        width: 100,
        render: (value: string, row) => (
          <Tag color={STATUS_COLORS[value] ?? 'default'}>
            {row.status_label ?? permitStatusLabel(value)}
          </Tag>
        ),
      },
      {
        title: '申请人',
        dataIndex: 'applicant_name',
        width: 100,
        render: (value: string | null) => value || '-',
      },
      {
        title: '申请单位',
        dataIndex: 'applicant_unit',
        width: 130,
        render: (value: string | null) => value || '-',
      },
      {
        title: '作业内容',
        dataIndex: 'content',
        ellipsis: true,
        render: (value: string | null) => value || '-',
      },
      {
        title: '作业地点',
        dataIndex: 'location',
        width: 150,
        ellipsis: true,
        render: (value: string | null) => value || '-',
      },
      {
        title: '创建时间',
        dataIndex: 'created_at_miao',
        width: 160,
        render: (value: string | null) => fmtTime(value),
      },
      {
        title: '操作',
        key: 'actions',
        width: 80,
        render: (_, row) => (
          <Link href={`/safety/work-permits/${row.id}`}>详情</Link>
        ),
      },
    ],
    []
  )

  const cardItems: { key: string; label: string; value: number; status?: string }[] = [
    { key: 'all', label: '全部', value: stats?.total ?? 0 },
    {
      key: 'signing',
      label: '待签字',
      value: stats?.by_status?.signing ?? 0,
      status: 'signing',
    },
    {
      key: 'pending',
      label: '审批中',
      value: stats?.by_status?.pending ?? 0,
      status: 'pending',
    },
    {
      key: 'approved',
      label: '已通过',
      value: stats?.by_status?.approved ?? 0,
      status: 'approved',
    },
    {
      key: 'completed',
      label: '已完工',
      value: stats?.by_status?.completed ?? 0,
      status: 'completed',
    },
    {
      key: 'rejected',
      label: '已驳回',
      value: stats?.by_status?.rejected ?? 0,
      status: 'rejected',
    },
  ]

  return (
    <Space orientation="vertical" size={16} style={{ display: 'flex' }}>
      {!permissions.canAccess && (
        <PlatformNotice
          type="warning"
          message="无权访问作业票台账页面"
          description="请联系管理员授予「作业票台账」页面权限。"
        />
      )}
      {error && (
        <PlatformNotice
          type="error"
          message={error}
          description="请稍后重试或检查后端服务状态。"
        />
      )}

      <Card>
        <Row gutter={16}>
          {cardItems.map((item) => (
            <Col key={item.key} flex="1">
              <div
                style={{ cursor: item.status ? 'pointer' : 'default' }}
                onClick={() => {
                  if (!item.status) return
                  setStatus(item.status)
                  setPage(1)
                  void load(1, { status: item.status })
                }}
              >
                <Statistic title={item.label} value={item.value} />
              </div>
            </Col>
          ))}
        </Row>
      </Card>

      <Card>
        <Space wrap>
          <Select
            allowClear
            style={{ width: 160 }}
            placeholder="票种"
            value={permitType ?? undefined}
            options={PERMIT_TYPE_OPTIONS}
            onChange={(value) => setPermitType((value as string) ?? null)}
          />
          <Select
            allowClear
            style={{ width: 140 }}
            placeholder="状态"
            value={status ?? undefined}
            options={PERMIT_STATUS_OPTIONS}
            onChange={(value) => setStatus((value as string) ?? null)}
          />
          <Input
            allowClear
            style={{ width: 220 }}
            placeholder="编号/内容/地点/申请人"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            onPressEnter={handleSearch}
          />
          <DatePicker.RangePicker
            onChange={(_, dateStrings) => {
              if (!dateStrings[0] || !dateStrings[1]) {
                setDateRange(null)
                return
              }
              setDateRange([dateStrings[0], dateStrings[1]])
            }}
          />
          <Button type="primary" onClick={handleSearch}>
            查询
          </Button>
          <Button
            onClick={() => {
              setPermitType(null)
              setStatus(null)
              setKeyword('')
              setDateRange(null)
              setPage(1)
              void load(1, {
                permitType: null,
                status: null,
                keyword: null,
                dateRange: null,
              })
            }}
          >
            重置
          </Button>
          {permissions.canOperate && (
            <Button loading={syncing} onClick={() => void handleSync()}>
              立即同步
            </Button>
          )}
          <Button type="primary" href={PERMITS_NEW_URL} target="_blank">
            发起作业票
          </Button>
        </Space>
      </Card>

      <Card>
        <Table<PermitRow>
          rowKey="id"
          size="middle"
          loading={loading}
          columns={columns}
          dataSource={rows}
          pagination={{
            current: page,
            pageSize: PAGE_SIZE,
            total,
            showSizeChanger: false,
            onChange: (next) => {
              setPage(next)
              void load(next)
            },
          }}
        />
      </Card>
    </Space>
  )
}