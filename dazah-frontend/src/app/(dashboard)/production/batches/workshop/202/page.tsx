'use client'

import { Tag } from 'antd'
import WorkshopDataView from '@/components/production/WorkshopDataView'
import { PauseCircleOutlined } from '@ant-design/icons'

export default function Page() {
  return (
    <div className="p-6">
      <Tag icon={<PauseCircleOutlined />}>停产中</Tag>
      <WorkshopDataView workshopName="202车间" pageKey="production:batches:workshop-202" readOnly />
    </div>
  )
}
