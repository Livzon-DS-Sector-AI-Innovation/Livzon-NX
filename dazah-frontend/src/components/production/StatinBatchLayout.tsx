import Link from 'next/link'
import { useAuthStore } from '@/stores/auth'
import { hasProductionAnomalyProduct } from './useProductionPermissions'
import type { ReactNode } from 'react'
import { Button, Descriptions, Drawer, Input, Select, Space, Table, Tabs, Typography } from 'antd'
import type { DescriptionsProps, TabsProps } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { uniqueMvValues, type MvFermentationBatch, type MvFermentationMember } from '@/lib/mv-fermentation-detail'
import StatinPlanHistory, { type useStatinPlanHistory } from './StatinPlanHistory'

export type StatinActualFilter = 'actual' | 'planned' | 'all'

export function statinTimeLabel(value?: string | null) {
  return value ? dayjs(value).format('YYYY-MM-DD HH:mm') : '—'
}

export function StatinBatchSearch({ query, onQuery, filter, onFilter, children }: {
  query: string
  onQuery: (value: string) => void
  filter: StatinActualFilter
  onFilter: (value: StatinActualFilter) => void
  children?: ReactNode
}) {
  return <Space wrap style={{ marginBottom: 12 }}>
    <Input aria-label="搜索批号或子批号" placeholder="搜索批号或子批号" allowClear
      value={query} onChange={event => onQuery(event.target.value)} />
    <Select aria-label="实绩状态" value={filter} onChange={onFilter} style={{ width: 135 }} options={[
      { value: 'actual', label: '已有实绩' },
      { value: 'planned', label: '待录实绩' },
      { value: 'all', label: '全部批次' },
    ]} />
    {children}
  </Space>
}

const plannedColumns: ColumnsType<MvFermentationMember> = [
  { title: '批号', dataIndex: 'batch_no', width: 115 },
  { title: '计划发酵罐', dataIndex: 'fermenter', render: value => value ?? '—' },
  { title: '计划移种日期', dataIndex: 'planned_inoculation_date', render: value => value ?? '—' },
  { title: '计划倒罐', key: 'transfer', render: (_, row) => uniqueMvValues([row.planned_transfer_date, row.transfer_tank]) },
  { title: '计划放罐日期', dataIndex: 'planned_discharge_date', render: value => value ?? '—' },
  { title: '计划放罐罐号', dataIndex: 'discharge_tank', render: value => value ?? '—' },
]

const groupColumns = (memberYields?: ReadonlyMap<string, number>): ColumnsType<MvFermentationMember> => [
  ...plannedColumns,
  { title: '实际移种时刻', key: 'inoculated', render: (_, row) => statinTimeLabel(row.actual?.inoculated_at) },
  { title: '实际放罐日期', key: 'dumped', render: (_, row) => row.actual?.dump_date ?? row.actual?.dumped_at?.slice(0, 10) ?? '—' },
  { title: '子批实测罐产（kg）', key: 'yield', render: (_, row) => row.actual?.yield_kg ?? memberYields?.get(row.batch_no) ?? '—' },
]

export function StatinBatchDrawer({ productName, batch, onClose, actualItems, memberYields, history, tabs, onCompare }: {
  productName: string
  batch: MvFermentationBatch | null
  onClose: () => void
  actualItems: DescriptionsProps['items']
  memberYields?: ReadonlyMap<string, number>
  history: ReturnType<typeof useStatinPlanHistory>
  tabs: TabsProps['items']
  onCompare?: (batch: string) => void
}) {
  const user = useAuthStore(s => s.user)
  const product = batch?.batch_no.split('-')[0] ?? ''
  const compound = (batch?.members.length ?? 0) > 1
  return <Drawer title={batch ? `${productName}发酵详情 · ${batch.batch_no}` : `${productName}发酵详情`}
    open={batch != null} onClose={onClose} size="min(1040px, 100vw)" destroyOnHidden>
    {batch && <Space orientation="vertical" size={16} style={{ width: '100%' }}>
      {hasProductionAnomalyProduct(user, product) && <Space wrap>
        <Link href={'/production/anomalies?' + new URLSearchParams({ product, batch: batch.batch_no })}>查看历史记录与异常</Link>
        <Link href={'/production/anomalies?' + new URLSearchParams({ product, batch: batch.batch_no, archive: '1' })}>批次档案</Link>
      </Space>}
      {onCompare && <Button size="small" style={{ alignSelf: 'flex-start' }} onClick={() => onCompare(batch.batch_no)}>加入工艺参数对比</Button>}
      <Descriptions title="发酵实绩" size="small" bordered column={{ xs: 1, sm: 2, xl: 3 }} items={actualItems} />
      <section>
        <Typography.Title level={5} style={{ marginTop: 0 }}>{compound ? '合并批与子批' : '排产记录'}</Typography.Title>
        <Table rowKey="batch_no" size="small" columns={compound ? groupColumns(memberYields) : plannedColumns}
          dataSource={batch.members} pagination={false} scroll={{ x: compound ? 1100 : 760 }} />
      </section>
      <StatinPlanHistory history={history} />
      <Tabs key={batch.batch_no} items={tabs}
        tabBarExtraContent={<Typography.Text type="secondary">— 暂无对应数据</Typography.Text>} />
    </Space>}
  </Drawer>
}
